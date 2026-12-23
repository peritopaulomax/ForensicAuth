# 17 — Painel Hexadecimal Forense

- **Status:** Revisada após decisões do perito (22/12/2026). Implementação no branch `spec-17-painel-hexadecimal`.
- **Tipo:** plano de ação + especificação
- **Base analisada:** branch `spec-16-correcao-parsers-conteineres` no commit `982d29f`, que já contém os parsers da spec 16. A base antiga `e8b175c` fica só como histórico do rascunho.
- **Audiência:** desenvolvedores, agentes de código, revisores forenses
- **Relacionados:** `16-correcao-parsers-conteineres.md`, `03-module-core.md`, `04-module-custody.md`, `05-module-jobs.md`, `09-module-pdf.md`, `14-module-derivation-lineage.md`
- **Regra de ouro:** todo byte do arquivo tem uma situação declarada. O que o sistema não entende aparece como **não identificado**, nunca some.
- **Publicação:** nada é publicado, mesclado ou implantado sem confirmação do perito.

Onde esta revisão e o rascunho divergirem, vale esta revisão.

---

## 0. Decisões fechadas

| Tema | Decisão |
|---|---|
| Tamanho | A versão 1 aceita até **5 GB**. Upload, nginx, `BigInteger`, tempo limite, disco, VCP e miniaturas entram no início. |
| Escopo | Escopo completo do rascunho, entregue em etapas utilizáveis. Sem prova de conceito isolada e sem parada para aprovação da tela. |
| Templates | Entram na versão 1, depois que o contrato de estrutura estiver estável. |
| Linguagem | Subconjunto fechado de `.ksy`. Recurso fora da lista gera erro claro. |
| Aprovação de template | O autor testa e usa o próprio template, marcado **não aprovado**. Envia ao administrador, que aprova ou devolve com motivo. Aprovado, fica disponível aos outros peritos. Registrar autor, aprovador, data, versão e hash. Alterar template aprovado cria versão nova, com nova aprovação. |
| Upload novo | HEIC, TS, JP2, ZIP, XML e JSON. ZIP, XML e JSON são tipo `documento`. Leitor de cada formato na versão 1. |
| Licença | AGPL-3.0. `LICENSE` com o texto oficial. `vendor/` e modelos conservam a licença original, listados em `THIRD_PARTY.md`. |
| Spec 16 | O painel lê o contrato da spec 16: cobertura, regiões e `findings_v2`. As pendências 12.4 e TU-PAR-012 não bloqueiam o desenvolvimento. Nenhum leitor pode ser declarado validado em campo enquanto essas pendências existirem. |

Itens da revisão aceitos: base atual da spec 16; mapa das seis situações; índice por evidência, SHA-256 e versão do leitor; contratos que faltavam, propostos na seção 21.

---

## 1. Responsabilidade única

Permitir que o perito examine os bytes de uma evidência, veja a estrutura do formato projetada sobre eles, localize padrões e anomalias e exporte a demonstração com rastreabilidade. **Não edita a evidência, não emite laudo e não declara fraude.**

## 2. Visão

Os parsers atuais entregam a **conclusão**. O painel entrega a **demonstração**: em que byte está, como foi lido e o que há em volta.

1. **O que é este byte?**
2. **O arquivo está todo explicado?**
3. **Há algo fora do lugar?**
4. **Algo se repete ou muda de natureza?**
5. **Em que difere de um arquivo de origem conhecida?**

### 2.1 O que já existe e será aproveitado

| Existente | Uso no painel |
|---|---|
| `pdf-inspector/hex` | Mantido por compatibilidade. O painel usa bytes crus. |
| Inspetor de PDF | Fonte complementar da estrutura de PDF. O leitor do painel percorre o arquivo. |
| `jpeg_structure_dump.py` | Referência de marcadores JPEG. |
| `isom_parser.py` | Base da árvore MP4/MOV. |
| Parsers MP3 e Opus da spec 16 | Fonte de páginas, quadros, cobertura e `findings_v2`. |
| Jobs, ACL, custódia, derivados | Usados como estão. |

### 2.2 Mapa da spec 16 para as seis situações

| Spec 16 | Situação do painel |
|---|---|
| `recognized` em cabeçalho, tabela ou metadado | `field` |
| `recognized` em carga comprimida ou mídia | `opaque` |
| região de preenchimento previsto | `padding` |
| bytes de dado que nenhuma estrutura referencia | `unreferenced` |
| `unrecognized` | `unknown` |
| estrutura lida com valor impossível, tamanho estourado ou verificação interna falsa | `invalid` |

A tradução é feita pelo leitor do painel. Se o parser da spec 16 e o leitor divergirem no mesmo intervalo, o achado é `GEN_READER_DISAGREE` e a situação exibida é a mais restritiva, nesta ordem: `invalid`, `unknown`, `unreferenced`, `padding`, `opaque`, `field`.

---

## 3. Princípios

1. **Somente leitura.**
2. **Cobertura total.**
3. **Fato, interpretação e hipótese** com rótulo próprio.
4. **Medida não é veredito.**
5. **Reprodutível:** hash, versão do leitor, hash do template e parâmetros.
6. **Offline.**
7. **Hostil por padrão.**

---

## 4. A tela

A tela tem estrutura, hexadecimal virtual, minimapa, inspetor e painel inferior (achados, entropia, histograma, padrões, comparação, marcações, log).

### 4.1 Entrada e navegação

- Card **Painel hexadecimal** nos grupos de estrutura de imagem, áudio, vídeo e PDF, e no grupo de documento.
- Rota `/cases/{caseId}/analysis/hex_inspector?evidence={id}`.
- Toda técnica que mostra offset oferece **Ver no hexadecimal**, que abre a mesma rota no offset citado. Vale para parser Opus, parser MP3, ISO BMFF, comparação JPEG e inspetor de PDF.
- `documento` ganha aba de análise própria. Sem isso, ZIP, XML e JSON ficariam enviáveis e sem tela.

### 4.2 Sincronismo

Uma seleção governa árvore, hexadecimal, minimapa e achados. Byte aninhado mostra o caminho completo.

### 4.3 Cores

Cor por tipo de estrutura. Não identificado: cinza hachurado e texto. Achado: contorno e texto. A cor não é o único sinal.

### 4.4 Teclado

`Ctrl+G` ir para offset · `Ctrl+F` buscar · `F3`/`Shift+F3` · `Alt+←/→` · `Shift+setas` · `B` marcar · `N` próximo campo · `U` próximo não identificado.

"Ir para" aceita decimal, hexadecimal, percentual, `+N`, `-N`, `fim-N` e nome de campo.

---

## 5. Funcionalidades

Tudo abaixo é versão 1, salvo o que estiver marcado **[2]**.

### 5.1 Visualização de bytes

Rolagem virtual em arquivo de 5 GB. ASCII, Latin-1, Windows-1252, UTF-8 e UTF-16. Destaque por classe. Largura 8, 16, 24, 32 ou N. Cópia com referência: arquivo, SHA-256, offset e tamanho.

### 5.2 Inspetor de valores

Inteiros 8/16/24/32/64, float, ponto fixo, syncsafe, Exp-Golomb, LEB128, datas, FourCC, GUID e bits, nas duas ordens.

**Varredura de datas:** teto de 1.048.576 candidatos examinados ou 64 MB por pedido, o que ocorrer primeiro. O resultado declara o teto e se foi parcial. Cada item é candidato.

### 5.3 Busca

- Bytes com curinga, inclusive no limite de bloco de leitura.
- Texto em várias codificações.
- Número por valor, tipo e ordem.
- Expressão regular no subconjunto da seção 21.3.
- Busca estrutural na gramática da seção 21.2.
- Escopo: arquivo, seleção, só não identificados ou um tipo de estrutura.
- **Listar todas:** teto de 10.000 ocorrências. Acima disso, devolve 10.000, o total se já contado, e a marca de parcial.
- Assinaturas embutidas com validação mínima de cabeçalho.
- Tempo limite de busca sob demanda: 5 s. Busca maior vira job.

### 5.4 Cobertura

Cada byte tem **uma** situação: `field`, `opaque`, `padding`, `unreferenced`, `unknown`, `invalid`. A soma é o tamanho do arquivo. Sobreposição vira `GEN_OVERLAP`.

### 5.5 Histograma

256 valores, classes, qui-quadrado contra uniforme, mapa de pares e distância de Jensen-Shannon. Seleção até 64 MB sob demanda; acima disso, job.

### 5.6 Entropia

Shannon por bloco. O gráfico mostra a referência de dado aleatório da tabela do rascunho (256 → 7,17; 1024 → 7,81; 4096 → 7,95; 65536 → 8,00). Comparação com região do mesmo tipo.

### 5.7 Padrões

Sequências constantes, periodicidade, blocos idênticos com confirmação byte a byte, sequências frequentes e repetição estrutural. Quase repetição e autossimilaridade ficam na versão 2.

Repetição estrutural descarta silêncio e exige sequência mínima. Mostra bytes e tempo. Recodificação elimina o vestígio; ausência não exclui cópia.

### 5.8 Achados

Contrato `findings_v2`. Códigos gerais: `GEN_TRAILING`, `GEN_UNKNOWN`, `GEN_UNREFERENCED`, `GEN_OVERLAP`, `GEN_SIZE`, `GEN_CHECKSUM`, `GEN_EXT_MISMATCH`, `GEN_EMBEDDED`, `GEN_PADDING_DATA`, `GEN_READER_DISAGREE`.

Classificação do perito: relevante, explicado, irrelevante, com justificativa. O achado original permanece.

### 5.9 Comparação

Byte a byte, alinhada, estrutural e trechos em comum. Até 1 questionado × 10 padrões. A tela avisa quando faltam aparelho, aplicativo, versão e configuração.

Cota: a comparação lê os arquivos por blocos e aborta com resultado parcial se o índice e os temporários passarem da cota da seção 21.6.

### 5.10 Marcações

Trecho com título, observação, cor, natureza e autor. Editar cria versão. Excluir marca `deleted_at`. JSON de importação e exportação. Só entra na custódia ao salvar derivado.

Concorrência: seção 21.5.

### 5.11 Templates

Seção 9.

### 5.12 Recursos próprios da versão 1

Quadro de prova (PNG e texto, com cortes indicados). Byte ↔ tempo, com precisão do pacote declarada.

Versão 2, fora desta entrega: divergência entre leitores como produto acabado (o código `GEN_READER_DISAGREE` já existe), perfil de origem, roteiro guiado, byte ↔ imagem, quase repetição, autossimilaridade.

---

## 6. Arquitetura

```text
Navegador
  → API /api/v1/hex-inspector  (ACL, bytes sob demanda)
  → Job hex_inspector          (estrutura, cobertura, estatística, padrões)
  → Índice SQLite em RESULTS_DIR, chave evidência + SHA-256 + versão do leitor
  → Banco: marcações, classificações, templates
```

O job dispara a construção. Reabrir a mesma evidência, com o mesmo hash e a mesma versão do leitor, reutiliza o índice. Índice é cache. Marcação não mora só nele.

### 6.1 Híbrido

| Operação | Onde |
|---|---|
| Bytes e inspetor de valores | Imediato |
| Estrutura, cobertura, estatística geral | Job |
| Histograma de seleção até 64 MB | Sob demanda |
| Seleção maior, padrões, comparação | Job |

### 6.2 Arquivos

| Caminho | Papel |
|---|---|
| `src/backend/forensics/binary_map/` | Contrato, cobertura, índice, identificação, leitores |
| `src/backend/core/plugins/hex_inspector_plugin.py` | Adaptador |
| `src/backend/api/v1/endpoints/hex_inspector.py` | API |
| `src/backend/services/hex_annotation_service.py`, `hex_template_service.py` | Persistência |
| `src/frontend/src/pages/HexInspectorAnalysis.tsx` | Tela |
| `src/frontend/src/components/hex/` | Componentes |

### 6.3 Rolagem em 5 GB

Rolagem virtual. Offsets até 2^53 cabem no `Number` do JavaScript. 5 GB está abaixo disso.

### 6.4 Infraestrutura de 5 GB

| Ponto | Mudança |
|---|---|
| Upload | `MAX_EVIDENCE_BYTES` configurável, padrão 5 GiB. Cópia em fluxo. |
| Disco | Recusar se o espaço livre for menor que o arquivo mais 64 MiB de margem. |
| nginx | `client_max_body_size 5120m`. Tempos de proxy de upload, leitura e envio em 3600 s. |
| `file_size` | `BigInteger`. Alembic e ajuste idempotente em banco já existente. |
| Celery CPU | Limite da tarefa de análise passa a 3600 s / 3300 s, porque o mesmo worker atende o painel e parsers de arquivo grande. |
| Envio | Requisição única. Retomada em partes fica registrada como pendência operacional, sem bloquear a versão 1, desde que o envio único de 5 GB seja medido. |
| VCP | `ZipFile.write` em fluxo. Exportar caso com evidência de 5 GB exige disco livre para o pacote. |
| Miniaturas | Não carregar o arquivo inteiro em memória. Vídeo: ffmpeg com tempo limite maior em arquivo grande. Falha de miniatura não apaga a evidência. |
| Backup | Fora do código. Operação precisa de espaço para uploads e resultados. |

---

## 7. Modelo de dados

### 7.1 Nó

O nó tem `id`, `parent_id`, `name`, `label`, `type`, `ranges` como lista de `[offset, length]`, `bits`, `value`, `display`, `status`, `nature`, `spec_ref`, `view` e `children_count`.

`view` diferente de `file` abre aba de conteúdo transformado. Offset transformado nunca é mostrado como offset do arquivo.

Séries regulares (quadros MP3, pacotes TS) ficam compactadas: início, passo, quantidade. A árvore pagina de 500 em 500.

### 7.2 Índice

Caminho: `RESULTS_DIR/hex-index/{evidence_id}/{sha256}/{reader_id}-{reader_version}.sqlite`.

Tabelas: nós, intervalos, achados, estatística, séries compactas.

O hash canônico do resultado é calculado sobre linhas ordenadas, não sobre o arquivo SQLite.

Se `RESULTS_DIR` for limpo, o índice é reconstruído. Marcações permanecem.

### 7.3 Banco

```text
hex_annotation
- id, evidence_id, evidence_sha256, ranges, view, title, note, color
- nature: fact | interpretation | hypothesis
- version, previous_id, created_by, created_at, deleted_at
- revision: inteiro incrementado a cada edição do mesmo fio

hex_finding_review
- id, evidence_id, finding_key, decision, justification, created_by, created_at

hex_template
- id, name, version, source, sha256, license
- status: draft | submitted | approved | returned | retired
- author_id, submitted_at
- reviewed_by, reviewed_at, review_note
- previous_id
```

`finding_key` = código + intervalos + versão do leitor.

Template `draft` ou `returned`: só o autor e o administrador. `submitted`: administrador revisa; o autor continua usando com a marca não aprovado. `approved`: todos os peritos com acesso ao caso. `retired`: não entra em análise nova.

---

## 8. API

Prefixo `/api/v1/hex-inspector`. Toda rota de evidência usa `get_accessible_evidence`. Sem acesso: 404 "Evidência não encontrada".

| Método e rota | Função |
|---|---|
| `GET /{evidence_id}/info` | Tamanho, hash, formato, situação do índice |
| `GET /{evidence_id}/bytes?offset=&length=` | Bytes crus, máximo 1 MB |
| `GET /{evidence_id}/nodes?parent=&cursor=&limit=` | Filhos, máximo 500 |
| `GET /{evidence_id}/nodes/at?offset=` | Caminho do byte |
| `GET /{evidence_id}/overlay?offset=&length=` | Campos do trecho visível |
| `GET /{evidence_id}/coverage` | Resumo e regiões |
| `GET /{evidence_id}/findings` | Achados |
| `GET /{evidence_id}/stats?offset=&length=&block=` | Histograma, entropia, classes |
| `POST /{evidence_id}/search` | Busca |
| `POST /{evidence_id}/dates` | Varredura de datas, com teto |
| `POST /{evidence_id}/patterns` | Job de padrões |
| `POST /{evidence_id}/compare` | Job de comparação, até 10 padrões |
| `GET /{evidence_id}/time?seconds=` ou `?offset=` | Byte ↔ tempo |
| `GET/POST/PATCH/DELETE /{evidence_id}/annotations` | Marcações |
| `POST /{evidence_id}/findings/{key}/review` | Classificação |
| `POST /{evidence_id}/export` | Salva quadro, trecho, conteúdo, gráfico ou tabela nos derivados |
| `GET/POST /templates` | Listar e criar |
| `POST /templates/{id}/submit` | Autor envia ao administrador |
| `POST /templates/{id}/approve` | Administrador aprova |
| `POST /templates/{id}/return` | Administrador devolve com motivo |
| `DELETE /templates/{id}` | Autor exclui o não aprovado; administrador retira de uso o aprovado (`retired`) |
| `POST /templates/{id}/validate` | Validação de sintaxe e limites |

Integridade: se tamanho ou data de modificação mudarem depois da verificação, 409.

| Situação | HTTP |
|---|---|
| Sem acesso | 404 |
| Offset fora | 416 |
| Trecho acima do limite | 422 |
| Arquivo alterado | 409 |
| Índice ausente | 202 |
| Template inválido | 422 com linha e motivo |
| Limite de execução | resultado parcial no job |
| Caso fechado em gravação | 409 |
| Edição de marcação com revisão velha | 409 |

---

## 9. Templates

### 9.1 Linguagem

Subconjunto declarativo de Kaitai Struct. Interpretador próprio. Sem `eval`, sem rede, sem arquivo externo.

### 9.2 Subconjunto fechado

Aceito:

- `meta`: `id`, `title`, `license`, `endian`, `encoding`, `-fa-version`
- `seq`, `types`, `enums`, `doc`
- campos: `id`, `type`, `size`, `size-eos`, `pos`, `if`, `repeat` (`eos`, `expr`, `until`), `repeat-expr`, `repeat-until`, `contents`, `valid`, `terminator`, `encoding`, `enum`, `doc`
- tipos: `u1`, `u2`, `u4`, `u8`, `s1`, `s2`, `s4`, `s8`, `u2le`, `u2be`, `u4le`, `u4be`, `u8le`, `u8be`, `s2le`, `s2be`, `s4le`, `s4be`, `s8le`, `s8be`, `f4`, `f8`, `b1`…`b64` em `bits`, `str`, `strz`
- `instances` somente com `pos` e `size` ou `size-eos`
- `switch-on` com casos literais e `_`
- expressões: inteiros, nomes, `_parent`, `_root`, `_io.size`, `_index`, `+ - * / %`, comparações, `and or not`, parênteses, acesso a campo já lido
- extensões `-fa-label`, `-fa-display`, `-fa-spec-ref`, `-fa-status`, `-fa-check`

Qualquer outra chave, inclusive `process`, `io`, chamada de função, `import` ou expressão com atributo fora da lista, gera erro com caminho YAML e o recurso recusado. A leitura não começa.

### 9.3 Editor

Texto, erro por linha, prévia nos primeiros megabytes, exemplo inicial comentado, importar e exportar `.ksy`.

### 9.4 Ciclo

1. Autor grava `draft`.
2. Autor testa e usa, com faixa **não aprovado** em toda saída.
3. Autor envia: `submitted`.
4. Administrador aprova ou devolve com motivo.
5. Aprovado: autor, aprovador, data, versão e SHA-256 do texto ficam gravados.
6. Qualquer mudança no texto de um aprovado cria versão nova em `draft`. A versão aprovada anterior permanece até a nova ser aprovada.

A proposta antiga de "outro perito, três amostras e uma malformada" foi substituída por esta decisão.

### 9.5 Segurança

Validação antes de executar. Limites: 60 s, 1 GB, 5 milhões de nós, profundidade 64. Ao atingir limite, resultado parcial. Template hostil não pode derrubar o worker: a execução ocorre em processo separado.

TU-HEX-015 (comparar com o compilador oficial do Kaitai) só roda se o compilador estiver instalado no ambiente de desenvolvimento. Sem o compilador, o teste fica pendente e não se declara equivalência.

---

## 10. Formatos

Leitores da versão 1: Ogg/Opus, MP3, MP4/MOV/M4A, AVC, HEVC, JPEG+Exif+XMP, HEIC, PDF, PNG, TIFF, AAC, MPEG-TS, JPEG 2000, JBIG2 (estrutura, sem decodificar), BMP, ZIP, XML, JSON.

Arquivo não reconhecido continua utilizável: bytes, busca, estatística e padrões.

### 10.1 Exigência por leitor

Norma por campo; cobertura de 100% nas amostras; 3 amostras legítimas de origens distintas, 1 truncada, 1 com dados anexados e 1 malformada; comparação com outra ferramenta; mutações aleatórias.

Sem esse conjunto, o leitor pode existir e ser testado com arquivos gerados, mas **não** é declarado pronto pela seção 10.1. Spec 16, seção 12.4, continua pendente para MP3, Opus, ISO BMFF e JPEG.

JBIG2 não é decodificado. XML não resolve entidade externa nem DTD. Descompressão tem teto de tamanho e de proporção.

---

## 11. Regras de negócio

- **RN-HEX-01:** o painel não altera a evidência.
- **RN-HEX-02:** todo byte tem exatamente uma situação; a soma é o tamanho.
- **RN-HEX-03:** análise incompleta aparece na tela, no JSON e no relatório.
- **RN-HEX-04:** achado traz natureza, posição e causas legítimas quando houver.
- **RN-HEX-05:** achado automático não usa "adulterado", "falso" ou "fraude".
- **RN-HEX-06:** entropia mostra bloco e referência aleatória.
- **RN-HEX-07:** bloco repetido só aparece após confirmação byte a byte.
- **RN-HEX-08:** repetição estrutural exclui silêncio e informa o filtro.
- **RN-HEX-09:** conteúdo transformado tem faixa visível e não usa offset do arquivo.
- **RN-HEX-10:** resultado registra SHA-256, versão do leitor, hash do template e parâmetros.
- **RN-HEX-11:** explorar não gera elo. Salvar derivado gera `derivative_saved`.
- **RN-HEX-12:** template não aprovado marca toda saída.
- **RN-HEX-13:** marcação e classificação são versionadas e atribuídas.
- **RN-HEX-14:** nenhuma rota devolve dados sem conferir o caso.
- **RN-HEX-15:** caso fechado permite leitura e bloqueia gravação.
- **RN-HEX-16:** nenhuma função depende da internet.
- **RN-HEX-17:** upload recusa arquivo acima do limite configurado e recusa se o disco não tiver margem.
- **RN-HEX-18:** dois peritos não sobrescrevem a mesma marcação em silêncio.

---

## 12. Metas de desempenho

Metas a medir, não resultados.

| Operação | Meta |
|---|---|
| Abrir os primeiros bytes de 5 GB | ≤ 2 s |
| Ir a qualquer offset | ≤ 300 ms em rede local |
| Selecionar campo | ≤ 200 ms |
| Estatística de 5 GB | ≤ 3 min |
| Estrutura de MP4 de 5 GB | ≤ 2 min |
| Blocos idênticos em 5 GB | ≤ 10 min |
| Memória do servidor por job | ≤ 2 GB |
| Memória do navegador | ≤ 500 MB |

A entrega registra o valor medido, mesmo quando a meta não for atingida.

---

## 13. Segurança

Leitores e templates com limites. XML sem entidade externa. JBIG2 sem decodificação. Texto da evidência nunca é HTML. Log guarda offset e tamanho, não os bytes.

---

## 14. Licenças

O projeto é AGPL-3.0 porque PyMuPDF é AGPL-3.0 ou comercial. Texto em `LICENSE`. Terceiros em `THIRD_PARTY.md`. Não copiar código nem templates do ImHex. Não publicar sem confirmação.

---

## 15. Testes

- **TU-HEX-001** soma da cobertura.
- **TU-HEX-002** SHA-256 igual antes e depois.
- **TU-HEX-003** campo corresponde aos bytes do gabarito.
- **TU-HEX-004** pacote Ogg em duas páginas destaca os dois trechos.
- **TU-HEX-005** bits do TOC Opus e do NAL HEVC.
- **TU-HEX-006** entropia constante = 0; aleatório dentro da tabela, com tolerância declarada.
- **TU-HEX-007** período 37.
- **TU-HEX-008** bloco copiado sem alinhamento, limites exatos.
- **TU-HEX-009** pacotes Opus duplicados; silêncio não gera achado.
- **TU-HEX-010** 1 byte inserido gera uma diferença alinhada.
- **TU-HEX-011** MP4 com amostra fora da tabela gera `GEN_UNREFERENCED`.
- **TU-HEX-012** curinga no limite de bloco.
- **TU-HEX-013** template hostil é interrompido.
- **TU-HEX-014** `.ksy` fora do subconjunto gera erro claro.
- **TU-HEX-015** interpretador × compilador oficial, se o compilador existir.
- **TU-HEX-016** regex fora da regra da seção 21.3 é recusada.
- **TU-HEX-017** busca estrutural fora da gramática é recusada.
- **TU-HEX-018** upload acima do limite e disco sem margem são recusados.
- **TI-HEX-001** dois peritos, casos distintos, nenhuma rota vaza.
- **TI-HEX-002** explorar não cria elo; salvar derivado cria.
- **TI-HEX-003** arquivo trocado no disco → 409.
- **TI-HEX-004** índice apagado é reconstruído; marcações permanecem.
- **TI-HEX-005** arquivo de 5 GB: abrir, ir ao fim, buscar. O envio pela API é medido se o ambiente de teste comportar o arquivo; senão a pendência fica explícita.
- **TI-HEX-006** edição concorrente de marcação → 409 na revisão velha.
- **E2E-HEX-001** abrir Opus, clicar em pre-skip, ver bytes, gerar quadro.
- **E2E-HEX-002** "Ver no hexadecimal" a partir do parser.

Avaliação com peritos não é executada por esta implementação.

---

## 16. Plano de execução

Sem prova de conceito e sem gate de aprovação da tela.

| Etapa | Entrega |
|---|---|
| 1 | Spec revisada, LICENSE, THIRD_PARTY, README |
| 2 | Infraestrutura de 5 GB |
| 3 | Contrato, índice, leitores, cobertura |
| 4 | API, plugin, tela, navegação |
| 5 | Estatística, padrões, busca, comparação |
| 6 | Templates e ciclo de aprovação |
| 7 | Marcações, classificação, quadro de prova, byte ↔ tempo |
| 8 | Medição de 5 GB e documento de entrega |

Cada etapa só avança com os testes da etapa passando. Trabalho não testado não é declarado concluído.

---

## 17. Critérios de aceite da versão 1

1. Leitores da seção 10 existem e a cobertura soma o tamanho nas amostras testadas.
2. A seção 10.1 só é marcada atendida no leitor que tiver o conjunto completo.
3. RN-HEX-01 a 18 testadas no que o ambiente permitir; o que não foi testado fica pendente.
4. Caminho de 5 GB medido: leitura, deslocamento e, se executado, envio.
5. Autor usa template não aprovado; administrador aprova ou devolve.
6. Quadro de prova contém hash, offset, template e versão.
7. Achado automático sem linguagem de fraude.
8. Funciona sem internet.

---

## 18. Riscos

| Risco | Classe | Mitigação |
|---|---|---|
| Leitor aponta byte errado | Alto | Gabarito e confronto com a spec 16 |
| Painel e parser discordam | Alto | Mapa da seção 2.2 e `GEN_READER_DISAGREE` |
| 5 GB esgota disco ou tempo | Alto | Margem de disco, tempo limite e medição |
| Template hostil | Alto | Subconjunto, limites, processo separado |
| Índice encher o disco | Médio | Cota da seção 21.6 |
| Excesso de achados | Médio | Severidade e causas legítimas; amostra real ainda ausente |

---

## 19. Decisões que continuam com o perito

1. Fornecer amostras não sigilosas por formato.
2. Autorizar publicação.
3. Retomada de upload em partes, se a medição do envio único não for aceitável na operação.

---

## 20. Referências

RFC 3533, 6716, 7845, 8259 · ISO/IEC 14496-10 · ISO/IEC 23008-2 · ISO/IEC 14496-12 · ISO/IEC 23008-12 · ITU-T T.81, T.800, T.88 · ISO/IEC 13818-1 · ISO 32000 · ISO 16684-1 · PNG, XML · TIFF 6.0 · Exif · PKWARE APPNOTE · Kaitai Struct

---

## 21. Contratos que faltavam

### 21.1 Navegação

Definida na seção 4.1. O link **Ver no hexadecimal** leva `evidence`, `offset` e, se houver, `length`.

### 21.2 Busca estrutural

Gramática, um predicado por consulta:

```text
consulta   := caminho comparador valor
caminho    := nome ( "." nome | "[" inteiro "]" )*
comparador := "=" | "!=" | "<" | "<=" | ">" | ">="
valor      := inteiro | hexadecimal | texto entre aspas
nome       := [A-Za-z_][A-Za-z0-9_]*
```

Limites: caminho com no máximo 16 segmentos; texto com no máximo 200 caracteres; no máximo 10.000 nós visitados por consulta sob demanda; acima disso, job ou resultado parcial. Campo inexistente devolve lista vazia e a mensagem "campo não encontrado", sem varrer o arquivo como texto.

### 21.3 Expressão regular

Motor: `re` da biblioteca padrão, aplicado bloco a bloco com sobreposição do tamanho do padrão.

Um padrão é aceito só se:

- tiver no máximo 200 caracteres;
- não contiver grupo;
- não contiver retrovisor (`\1` …);
- quantificadores forem apenas `?`, `*`, `+`, `{n}`, `{n,m}` com `m - n` ≤ 32 e `m` ≤ 256;
- não houver quantificador aplicado a outro quantificador.

Padrão fora da regra: HTTP 422, "expressão regular fora do subconjunto seguro". A regra é testável sem medir tempo.

### 21.4 Tetos de data e de listagem

- Varredura de datas: 64 MB ou 1.048.576 posições por pedido.
- Listar todas: 10.000 ocorrências.
- Os dois declaram `partial: true` quando o teto corta o resultado.

### 21.5 Marcações simultâneas

Cada fio de marcação tem `revision`. `PATCH` e `DELETE` enviam a revisão lida. Se a revisão gravada for outra, a API responde 409 e devolve a versão atual. Os dois autores permanecem no histórico. Não há bloqueio de arquivo inteiro.

### 21.6 Cota de disco

- Índice de uma evidência: no máximo 512 MB. Ao atingir, a construção para e o resultado fica parcial, com `GEN` de cobertura incompleta.
- Comparação: temporários no máximo 1 GB além dos arquivos originais. Os originais não são copiados.
- Soma dos índices em `RESULTS_DIR/hex-index`: no máximo 20 GB. Acima disso, o índice menos recentemente usado é apagado. Marcação não é apagada.

### 21.7 Comparação de até 10 padrões

`POST /compare` recebe `reference_ids` com 1 a 10 UUIDs. Cada referência precisa ser evidência acessível ao mesmo usuário. Onze ou mais: 422. A comparação alinhada usa blocos e não carrega 5 GB em memória.
