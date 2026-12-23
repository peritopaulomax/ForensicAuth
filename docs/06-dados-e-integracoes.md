# 06 — Dados e integrações

## Visão dos stores

| Store | Conteúdo | Path / serviço |
|-------|----------|----------------|
| PostgreSQL | Metadados, jobs, custódia, shares, closures | Compose `db` / `DATABASE_URL` |
| Filesystem | Binários forenses | `data/uploads`, `results`, `derivatives`, `peritus_cases` |
| Redis `/0` | Broker + result backend Celery + lock GPU | efêmero; não é o cache LR |
| models/ | Pesos | montado no container |
| reference_data/ | Populações LR / typicality (calibração) | montado no container |

> Calibração **não** vive em YAMLs de protocolo sob `config/`. Ativos publicados ficam em `reference_data/`.

## Modelo mental de entidades

```mermaid
erDiagram
  User ||--o{ Case : cria
  Case ||--o{ Evidence : contem
  Evidence ||--o{ AnalysisJob : gera
  Case ||--o{ CustodyRecord : cadeia
  Case ||--o{ CaseShare : compartilha
  Case ||--o{ CaseClosure : fecha
```

## Ciclo de vida dos arquivos

```text
Upload  → data/uploads + Evidence + custody evidence_upload
Job     → data/results/{case}/{evidence}/{job}/
Promote → data/derivatives + Evidence + custody derivative_saved
Peritus → ZIP legado → data/peritus_cases/{case_id}/ (workspace + binding)
VCP     → pacote .vcp.zip nativo (export/import entre instâncias ForensicAuth)
```

Soft-delete de caso/evidência **não** apaga a cadeia de custódia.

### Restaurar caso excluído

Reimportar o VCP de um caso que foi excluído nesta instância é recusado (409)
com o aviso "Este caso já existe aqui e foi excluído em DD/MM/AAAA por Fulano.
Você pode restaurar o caso usando este mesmo pacote." Nada é apagado para
abrir espaço ao pacote.

`POST /cases/{id}/restore` (multipart, mesmo `.vcp.zip`; admin ou perito que
criou o caso) desfaz a exclusão:

1. exige cadeia local válida e o elo `case_deleted`;
2. usa o pacote só como fonte de arquivos: cada um precisa bater com o SHA-256
   da evidência e do snapshot assinado em `case_deleted`;
3. tira a marca de excluído do caso e das evidências que estavam ativas,
   devolve o protocolo original e o status anterior à exclusão;
4. acrescenta o elo `case_restored` (quem, quando, hash do `case_deleted`,
   `package_sha256`, arquivos devolvidos).

Evidências com `evidence_deleted` próprio continuam excluídas. Resultados de
análise apagados na exclusão não voltam (jobs ficam `purged`). Casos Peritus
não são restauráveis por VCP. Falha em qualquer arquivo não altera nada.

### Exclusão e derivados

Excluir uma evidência remove o arquivo do disco, marca `deleted_at`/`deleted_by` e grava `evidence_deleted`. **Derivados dela não caem por padrão** — são artefatos já custodiados, com proveniência autossuficiente no elo `derivative_saved`.

A cascata existe, mas é **opt-in** e restrita a derivados cujos insumos ativos estejam **todos** no escopo da exclusão (fecho transitivo em cadeias de derivação). Derivados que também dependem de insumo preservado permanecem e ganham a marca **"insumo excluído"** na aba Derivados.

| Endpoint | Uso |
|----------|-----|
| `POST /cases/{id}/evidences/deletion-preview` | Impacto antes de confirmar (dependentes, pacotes, retidos) |
| `POST /cases/{id}/evidences/delete` | Lote com `include_dependent_derivatives`; resultado por item |
| `DELETE /evidences/{id}` | Exclusão unitária (compatibilidade, sem cascata) |

O lote faz commit por item: falha isolada não desfaz elos já gravados e retorna em `failed` o que não saiu. `deletion_reason` (`user_request` ou `parent_deleted`) e `dependent_derivatives_deleted` ficam em `details` do elo.

### Rótulos de questionados

Evidências do caso (questionados) podem ser agrupadas por `extra_metadata.questioned_group_label` (campo distinto de `reference_group_label` das referências). No upload, o Form `group_label` é obrigatório; evidências antigas sem o campo aparecem como **"Sem rotulo"**. Alterações posteriores usam `PATCH /evidences/{id}/group-label` ou bulk `POST /cases/{id}/evidences/group-label` e geram elo `evidence_group_label_changed`.

### Rótulo da evidência

Cada questionado ou referência também pode ter um rótulo curto próprio em `extra_metadata.evidence_label` (ex.: `Q1`, `R1`, `PDF1`). O nome original do arquivo permanece em `original_filename`; o arquivo em disco continua `{uuid}{ext}`. No upload, o Form opcional `evidence_label` define o valor; se omitido, o sistema atribui `Qn` a questionados e `Rn` a referências. O rótulo é único no caso (inclui evidências excluídas, para não reutilizar o identificador). Alterações usam `PATCH /evidences/{id}/evidence-label`; evidências antigas sem o campo podem receber numeração automática com `POST /cases/{id}/evidences/assign-evidence-labels`. Ambos geram elo `evidence_label_changed`. Derivados não recebem esse rótulo neste recorte.

Na submissão do job, o backend congela a citação em `parameters.evidence_citation` (rótulo, ou o nome original se ainda não houver rótulo) e, nas comparações, grava `*_labels` com essa citação e `*_filenames` com o nome original. Gráficos de LR, overlays de áudio/LTAS e matrizes JPEG/PDF/vídeo usam a citação nos eixos e legendas; a legenda das matrizes continua apontando para o arquivo. Legend as de população ou técnica (H0/H1, real/sintética, convergente/divergente) não mudam. Sem rótulo, a citação cai no `original_filename`.

**Peritus ≠ VCP.** São canais distintos (`peritus_bridge_service` vs `case_transfer_service`). O diretório `data/peritus_cases/` é o workspace do bridge legado do Peritus (cópia/extração do ZIP), não o destino do VCP.

## Migrações

- Alembic: `alembic/` + `alembic.ini`  
- Revisions versionadas: schema inicial (`20260625`), refresh tokens
  (`20260728`), remoção de `reports` (`20260730`), `file_size` BIGINT e painel
  hexadecimal (`20261222_*`) e custódia somente inserção (`20261223_custody_guard`).
- Além do Alembic, `app/main.py` executa `ensure_*` de
  `app/db_migrations.py` em todo startup. Essa dupla responsabilidade é dívida
  arquitetural: valide a ordem e o schema após upgrades.

### Imutabilidade da custódia

`custody_records` é somente inserção **no próprio banco**. Os gatilhos ficam em
`app/custody_guards.py` e são instalados pela revisão Alembic
`20261223_custody_guard` e, de forma idempotente, por
`ensure_custody_immutability_guards` em todo startup. Se a barreira não ficar
ativa, a API não sobe.

| Banco | Gatilhos | Efeito |
|-------|----------|--------|
| PostgreSQL | `trg_custody_no_update_delete`, `trg_custody_no_truncate` | `UPDATE`, `DELETE` e `TRUNCATE` levantam exceção |
| SQLite | `trg_custody_no_update`, `trg_custody_no_delete` | `UPDATE` e `DELETE` abortam com erro (o antigo `trg_custody_immutable` ignorava em silêncio e é removido) |

O startup **nunca reescreve elos**. A antiga reconciliação, que reconstruía e
reassinava cadeias inconsistentes, foi removida: ela apagava a prova de
adulteração. Cadeia inconsistente fica inválida na verificação. O selo só é
criado no startup para casos sem selo cuja cadeia verifica, e cada criação vai
para o log.

Limite: o dono da tabela pode desativar gatilhos. Enquanto a aplicação usar a
mesma role dona do schema, quem tem a credencial do banco continua sendo
fronteira de confiança. Separar a role de migração da role de execução (sem
DDL) é a próxima etapa.

Auditoria somente leitura das cadeias: `python tools/audit_custody_chains.py`
(a partir de `src/backend`). Rode antes e depois de cada atualização.

## Integrações de produto

| Integração | Direção | Docs |
|------------|---------|------|
| **VCP** | export/import `.vcp.zip` entre instâncias VA | [`public/PACOTE-VERIFICATION-CASE-PACKAGE.md`](public/PACOTE-VERIFICATION-CASE-PACKAGE.md), spec 12 |
| **Peritus** | import/export ZIP+XML legado → `data/peritus_cases/` | `peritus_bridge_service` (+ `peritus_*`); guia contribuidor |
| **PRNU fingerprints** | API dedicada | endpoints `prnu` |
| **ICP-Brasil** no fechamento | planejado | stub HTTP 501 hoje |
| **Worker GPU remoto** | LAN + Redis/FS | [`deploy/WORKER-REMOTE.md`](deploy/WORKER-REMOTE.md) |

## Lineage de derivados

Spec [`specs/modules/14-module-derivation-lineage.md`](specs/modules/14-module-derivation-lineage.md).

## Segredos e sensibilidade

Evidências = material sensível. Um backup recuperável inclui, no mesmo ponto
lógico:

1. dump PostgreSQL (ou arquivo SQLite);
2. `data/uploads/` e `data/derivatives/` — `results/` pode ser regenerável;
3. chaves Ed25519, `.env` e manifesto de versões;
4. hashes/versionamento de `models/`, `vendor/` e `reference_data/`.

Após restaurar, execute `verify-case-forensic` antes de liberar o sistema.
Procedimento detalhado: [`deploy/INSTALACAO-PROD-WORKERS.md`](deploy/INSTALACAO-PROD-WORKERS.md).

## Como verificar

```bash
ls data/uploads data/results data/derivatives reference_data
```

## Atenção

- Apagar só o banco deixa órfãos no disco (e vice-versa).  
- Exclusão remove o binário: sem backup não há recuperação, mesmo com o registro na cadeia preservado.  
- Worker remoto sem NFS/mesmo path quebra jobs.  
- `reference_data` incompleto → LR calibrado falha ou degrada.  
- Não confundir VCP com pacote Peritus: pacotes e endpoints não são intercambiáveis.

## Próximo

[07 — Operação e setup](07-operacao-e-setup.md)
