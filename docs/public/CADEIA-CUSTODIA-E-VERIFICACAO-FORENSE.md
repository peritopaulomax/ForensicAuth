# Cadeia de custódia, assinaturas e verificação forense

Documento técnico para peritos, e administradores que precisam entender **como o ForensicAuth garante rastreabilidade**, **o que cada verificação faz** e **como ataques ou adulterações são detectados**.

---

## 1. Objetivo da cadeia de custódia no ForensicAuth

A cadeia de custódia responde a três perguntas forenses:

1. **O que aconteceu?** — upload, derivado salvo, compartilhamento, fechamento, exclusão, importação VCP, etc.
2. **Quem fez?** — usuário autenticado (`user_id`)honestas no momento do evento.
3. **Com que integridade?** — hashes SHA-256 dos bytes envolvidos + encadeamento criptográfico + assinatura Ed25519 da instalação.

Registros são **somente inserção** (append-only). A aplicação não reescreve elos antigos em operação normal.

> **Nota:** o produto **não** gera laudo PDF oficial unificado; portanto não há elo `report_generated` no fluxo atual.

---

## 2. O que entra (e o que não entra) na cadeia

| Ação do usuário | Registra na cadeia? | Tipo típico |
|-----------------|---------------------|-------------|
| Upload de evidência original | Sim | `evidence_upload` |
| Exclusão de evidência (soft-delete) | Sim | `evidence_deleted` |
| Exclusão de derivado em cascata | Sim | `evidence_deleted` com `deletion_reason: parent_deleted` |
| Exclusão de caso | Sim | `case_deleted` |
| Restauração de caso excluído | Sim | `case_restored` |
| Executar análise para preview | **Não** | — |
| Salvar derivado ao caso | Sim | `derivative_saved` |
| Compartilhar / revogar caso | Sim | `case_shared` / `case_unshared` |
| Fechar / reabrir caso | Sim | `case_closed` / `case_reopened` |
| Exportar / importar VCP | Sim | `case_exported` / `case_imported` |

**Por quê:** tentativas de parâmetros (ELA, PRNU, etc.) são exploratórias. Só o ato **deliberado** de incorporar um resultado ao caso gera prova de custódia.

---

## 3. Anatomia de um registro (`custody_records`)

Cada elo contém:

| Campo | Função |
|-------|--------|
| `id` | UUID único do registro |
| `record_type` | Classificação do evento |
| `case_id` | Caso ao qual pertence |
| `evidence_id` / `job_id` | Referências opcionais |
| `user_id` | Autor da ação |
| `sha256_input` | Hash de entrada (ex.: arquivo original) |
| `sha256_output` | Hash de saída (ex.: derivado) |
| `sha256_params` | Hash canônico de parâmetros/algoritmo |
| `details` | JSON (proveniência, metadados, snapshot de exclusão, etc.) |
| `chain_sequence` | Posição 1…N no caso |
| `previous_record_hash` | Hash do elo anterior (null no genesis) |
| `record_hash` | SHA-256 do payload canônico deste elo |
| `system_signature` | Assinatura Ed25519 sobre `record_hash` |
| `signing_key_id` | Identificador da chave da instalação |
| `timestamp` | Momento UTC do registro |

---

## 4. Cálculo do `record_hash` (encadeamento SHA-256)

O hash de cada registro é **determinístico**. O serviço monta um objeto JSON com campos fixos (ordenados), serializa de forma canônica e aplica SHA-256:

```
payload = {
  record_type, case_id, evidence_id, job_id, user_id,
  sha256_input, sha256_output, sha256_params,
  details (JSON normalizado),
  previous_record_hash,
  chain_sequence,
  timestamp (ISO)
}
record_hash = SHA256(JSON_canônico(payload))
```

O **primeiro** registro do caso (genesis) tem `previous_record_hash = null`. Cada elo seguinte aponta para o `record_hash` do anterior.

### Propriedade de detecção

Se um atacante alterar no banco:

- o texto de `details`,
- um `sha256_*`,
- a ordem (`chain_sequence`),
- ou o link `previous_record_hash`,

então o `record_hash` recalculado **não coincide** com o armazenado → falha em **Verificar cadeia**.

Alterar um elo **no meio** também invalida todos os elos posteriores (que referenciam hash errado).

---

## 5. Assinatura Ed25519 (`system_signature`)

Após calcular `record_hash`, a instalação assina esse digest com **Ed25519** (chave privada em `CUSTODY_SIGNING_PRIVATE_KEY`).

| Aspecto | Detalhe |
|---------|---------|
| O que é assinado | Apenas o `record_hash` (64 hex), não o JSON inteiro |
| O que prova | Que **esta instalação** reconheceu aquele digest naquele momento |
| Chave pública | Exportada em VCP (`crypto/public_key.pem`) para verificação offline |
| Registros antigos | Podem existir sem assinatura (migração); verificação forense emite aviso |

**Ataque:** modificar `record_hash` sem refazer assinatura → assinatura inválida na **Verificação forense**.

**Ataque:** refazer assinatura com outra chave → só funciona se o atacante controlar a chave privada da instalação (comprometimento de segredo).

---

## 6. Verificar cadeia vs Verificação forense

### 6.1 Verificar cadeia (`verify_chain`)

Escopo: **integridade lógica do diário digital** no banco.

Verifica:

1. Estrutura — genesis único, sem registros órfãos.
2. Sequência — `chain_sequence` contínua de 1 até N.
3. Encadeamento — cada `previous_record_hash` = `record_hash` do elo anterior.
4. Digest — `record_hash` recalculado = valor armazenado.

**Não verifica:** existência de arquivos no disco, assinaturas Ed25519, manifestos de fechamento.

Uso: checagem rápida após operação ou suspeita de tampering no log.

### 6.2 Verificação forense (`verify_case_forensic_integrity`)

Escopo: **auditoria ampliada do caso**. Só retorna `valid: true` se **tudo** abaixo passar:

| Bloco | Verificação |
|-------|-------------|
| Cadeia | Resultado de `verify_chain` |
| Assinaturas | Ed25519 de cada registro com `system_signature` |
| Arquivos | Evidências ativas: arquivo existe; SHA-256 no disco = SHA na base; coerência com evento de upload |
| Proveniência | Metadados de derivados vs registros `derivative_saved` |
| Fechamentos | Manifesto recomposto = `manifest_sha256`; assinaturas primárias e adicionais |

Uso: relatório de verificação, auditoria externa, decisão de confiar no caso antes de exportar VCP.

Na interface web, ao abrir um caso (`/cases/:id`), a **verificação forense completa** é disparada automaticamente em segundo plano (após o carregamento do caso, via `requestIdleCallback`); o banner no topo exibe o status sem bloquear a UI. Casos **ainda sem eventos de custódia** (recém-criados, sem evidências) passam como íntegros — a ausência de cadeia/selo é o estado inicial esperado, não corrupção. Casos com milhares de evidências usam **paginação na lista** (80 itens por página) para evitar travamento do navegador; no servidor, os hashes dos arquivos são calculados em **paralelo** (`FORENSIC_FILE_HASH_WORKERS`, padrão 8).

### 6.3 Verificar registro (unitário)

Valida um único elo: hash + assinatura daquele registro.

---

## 6.4 Exclusão de evidências e derivados

A exclusão é **soft-delete auditado**: o arquivo sai do disco, a linha permanece no banco marcada (`deleted_at` / `deleted_by`) e um elo `evidence_deleted` entra na cadeia com autor, SHA-256 e caminho original.

**Derivados não caem automaticamente.** Um derivado promovido já é artefato custodiado (`derivative_saved`), com proveniência autossuficiente no próprio elo. Excluir o insumo não invalida esse registro nem apaga o derivado.

Antes de confirmar, a interface consulta o impacto (`POST /cases/{id}/evidences/deletion-preview`) e apresenta:

| Situação | Comportamento |
|----------|---------------|
| Derivado cujos insumos ativos estão **todos** no escopo da exclusão | Elegível a cascata (`exclusive: true`) — opt-in explícito do perito |
| Derivado que também deriva de insumo preservado | **Mantido**, com os insumos retidos listados no aviso |
| Cadeia de derivação (derivado de derivado) | O fecho transitivo entra na cascata quando cada elo é exclusivo |

Campos de auditoria em `details` do elo `evidence_deleted`:

| Campo | Significado |
|-------|-------------|
| `deletion_reason` | `user_request` (ato direto) ou `parent_deleted` (removido em cascata) |
| `parent_evidence_ids` | Em cascata: insumos que motivaram a remoção |
| `dependent_derivatives_deleted` | No elo do alvo: derivados que caíram com ele |

A **verificação forense continua válida** após exclusão: os blocos de arquivos e proveniência auditam apenas evidências ativas, então um arquivo legitimamente excluído não gera `files.missing`. Apagar o arquivo **por fora** do sistema (sem soft-delete) continua sendo detectado.

Derivados cujo insumo foi excluído aparecem na aba Derivados marcados como **"insumo excluído"** — sinalização, não erro de integridade.

## 6.5 Restauração de caso excluído

Excluir um caso apaga os arquivos, mas mantém linhas e cadeia. Restaurar desfaz a exclusão no mesmo lugar, com a cadeia antiga inteira:

1. O administrador (ou o perito que criou o caso) envia o pacote VCP do caso.
2. O sistema exige que a cadeia local verifique e usa o pacote **só como fonte dos arquivos**: cada SHA-256 precisa bater com o da evidência e com o snapshot assinado no elo `case_deleted`.
3. Caso e evidências que estavam ativas voltam; protocolo e status anteriores são recuperados.
4. Entra o elo `case_restored` com autor, data, hash do `case_deleted` e `package_sha256`.

A cadeia fica: `evidence_upload → … → case_deleted → case_restored`. Nenhum elo anterior é alterado. Evidências excluídas antes do caso continuam excluídas. Resultados de análise apagados na exclusão não voltam.

---

## 7. Proveniência de derivados (v1)

Ao salvar um derivado, o sistema registra em `details` e em `evidence.extra_metadata`:

- **Insumos** (`parent_inputs`): evidence_id, sha256, papel (questioned, reference, etc.).
- **Operação** (`operation`): técnica, parâmetros, job de origem.
- **Saída** (`output`): sha256 e nome do arquivo derivado.

A verificação forense compara proveniência na evidência vs registro de custódia. Divergência indica adulteração de metadados **após** o salvamento.

---

## 8. Fechamento de caso e manifesto

Ao fechar um caso:

1. Gera-se um **manifesto JSON** (snapshot do estado forense acordado).
2. Calcula-se `manifest_sha256`.
3. Assina-se o manifesto (Ed25519).
4. Registra-se na cadeia (`case_closed`, `case_closure_signed`).

Reabertura gera novo elo auditado. Manifestos antigos permanecem verificáveis.

---

## 9. Cenários de ataque e como o sistema responde

| Cenário | Detecção |
|---------|----------|
| Editar ou apagar registro no banco | Gatilho nega `UPDATE`/`DELETE`; se a barreira for desativada, `verify_chain` → `record_hash_mismatch`, `previous_record_hash_mismatch`, `chain_sequence_gap` ou `unlinked_custody_records` |
| Apagar o último elo | Selo de fechamento → `custody_seal_invalid:last_record_hash_mismatch` |
| Adulterar e reiniciar a API | Startup não reconstrói nem reassina; a cadeia continua inválida e nenhum selo novo é criado para ela |
| Trocar bytes de evidência no disco | Verificação forense → `files.hash_mismatch` |
| Apagar arquivo mantendo metadado | Verificação forense → `files.missing` |
| Falsificar derivado sem proveniência coerente | `provenance.issues` |
| Adicionar registro falso sem chave privada | Hash/sequência quebram; assinatura ausente ou inválida |
| Importar VCP adulterado | Validação VCP falha (hashes, cadeia, assinaturas) antes de gravar |
| Reimportar caso sem autorização | Conflito de protocolo/ID; caso excluído aqui só volta por restauração (`case_restored`), nunca por substituição |

### Limitações

- **Comprometimento root + chave Ed25519:** atacante com DB, disco e chave privada pode fabricar elos **aparentemente** válidos. Mitigação: HSM, segregação de duties, backup WORM, auditoria externa.
- **Dono da tabela:** gatilhos podem ser desativados por quem é dono do schema. Enquanto a aplicação usar essa mesma credencial, quem a detém continua sendo fronteira de confiança. Mitigação: role de execução sem DDL, backup e auditoria periódica (`tools/audit_custody_chains.py`).
- **Startup sela casos sem selo** quando a cadeia verifica (casos anteriores ao selo). Apagar o selo de um caso íntegro faz o startup selá-lo de novo; o evento vai para o log.
- **Preview não custodiado:** artefatos em `results/` não são prova até o usuário salvar derivado.

---

## 10. Imutabilidade técnica

- **PostgreSQL:** gatilhos `trg_custody_no_update_delete` e `trg_custody_no_truncate` levantam exceção em `UPDATE`, `DELETE` e `TRUNCATE` (revisão Alembic `20261223_custody_guard`).
- **SQLite:** gatilhos `trg_custody_no_update` e `trg_custody_no_delete` abortam com erro.
- **Sem exceções na aplicação:** importação só insere; nada reescreve, reassina ou apaga elos. A API não sobe se a barreira não estiver ativa.

---

## 11. Exportação VCP e custódia

O **Verification Case Package (VCP)** transporta a cadeia **com hashes e assinaturas originais** (sem re-assinar). A instância destino valida com a chave pública exportada e grava um novo elo `case_imported`. Se o caso foi excluído na própria instância destino, a importação é recusada e o caminho é restaurar (seção 6.5).

Ver: [PACOTE-VERIFICATION-CASE-PACKAGE.md](PACOTE-VERIFICATION-CASE-PACKAGE.md).

---

## 12. APIs relacionadas

| Endpoint | Função |
|----------|--------|
| `GET /api/v1/audit/verify-case/{case_id}` | Verificar cadeia |
| `GET /api/v1/audit/verify-case-forensic/{case_id}` | Verificação forense (JSON) |
| `GET /api/v1/audit/verify-case-forensic/{case_id}/report` | Relatório HTML/JSON |
| `GET /api/v1/audit/verify/{record_id}` | Verificar um registro |
| `GET /api/v1/audit/signing-keys` | Chave pública para verificação offline |
| `POST /api/v1/cases/{case_id}/evidences/deletion-preview` | Impacto da exclusão (dependentes) |
| `POST /api/v1/cases/{case_id}/evidences/delete` | Exclusão em lote com cascata opcional |

---

## 13. Resumo

- **Cadeia** = diário encadeado por hash; detecta adulteração do log.
- **Assinatura** = carimbo criptográfico da instalação sobre cada digest.
- **Verificação forense** = cadeia + assinaturas + arquivos reais + proveniência + fechamentos.
- **Exclusão** = soft-delete auditado; derivados só caem por opt-in e apenas quando exclusivos.
- **Confiança operacional** = chave Ed25519 persistente, backup, TLS, controle de acesso e política de imutabilidade no banco.
