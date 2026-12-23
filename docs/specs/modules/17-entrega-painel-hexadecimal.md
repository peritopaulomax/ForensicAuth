# Entrega — spec 17, painel hexadecimal forense

- **Branch:** `spec-17-painel-hexadecimal`
- **Base:** `spec-16-correcao-parsers-conteineres` em `982d29f`
- **Data:** 23/12/2026
- **Merge, push e deploy:** não feitos
- **Publicação:** não feita

Esta nota registra o que foi executado. Trabalho sem o teste correspondente permanece pendente. Nenhum leitor é declarado validado em campo.

## Commits

| Commit | Etapa |
|---|---|
| `449f861` | Spec 17 revisada, LICENSE, THIRD_PARTY, README |
| `89e682e` | Infraestrutura de 5 GB |
| `a643a8e` | Contrato, índice, leitores e cobertura |
| `95b8bd8` | API, plugin, tela, templates, marcações e quadro |

## Medição de 5 GB

Arquivo: `tmp/hex-measure/five.bin`, 5.368.709.120 bytes, criado com `fallocate` (conteúdo zerado). O arquivo foi apagado depois da medição. A máquina tinha cerca de 3,4 TB livres em `/mnt/4T-Ext4`.

| Operação | Meta | Medido |
|---|---|---|
| Abrir os primeiros 512 bytes | ≤ 2 s | 0,000 s |
| Ir ao fim e ler 512 bytes | ≤ 300 ms | 0,000 s |
| Busca `FF D8 FF` no arquivo inteiro | sob demanda com teto de 5 s | 5,062 s, parcial, varreu 48.234.496 bytes, 0 ocorrências |
| Estrutura do arquivo não identificado, com SHA-256 | sem meta específica | 3,181 s, cobertura = tamanho, 1 nó |
| Histograma dos primeiros 64 MB | seleção até 64 MB sob demanda | 1,316 s |
| Blocos idênticos nos primeiros 64 MB | arquivo de 5 GB ≤ 10 min | 3,644 s no prefixo; o arquivo de 5 GB inteiro não foi medido |
| Memória máxima observada no processo de medição | job ≤ 2 GB | cerca de 245 MB no prefixo de blocos idênticos |
| Envio HTTP de 5 GB | medir se o ambiente comportar | não executado |
| Estrutura de MP4 de 5 GB | ≤ 2 min | não executado |
| Estatística do arquivo de 5 GB inteiro | ≤ 3 min | não executado |

A busca sob demanda para no teto de 5 s e devolve `partial: true`. A meta de varrer 5 GB em 5 s não foi atingida com o motor atual.

Abrir e deslocar ficaram abaixo da meta neste arquivo zerado, já em cache do sistema. Isso não mede disco frio.

## Verificação no navegador

Sessão já autenticada em `http://127.0.0.1:3000`.

- O painel abriu `fusca.jpg`, mostrou `FF D8 FF`, cobertura 100% e o caminho `JPEG › SOI`.
- A árvore abriu SOI, marcadores e EOI.
- A busca `FF D8 FF` devolveu 3 ocorrências.
- O quadro gravou texto e PNG com hash, offset, leitor, template e versão.
- A aba Documento apareceu. O grupo `documento-estrutura` abriu. Neste caso de exemplo não havia evidência original do tipo `documento`; o seletor do grupo ficou vazio. O seletor interno do painel lista os arquivos do caso.
- A comparação JPEG mostrou **Ver no hexadecimal**.

Não houve login novo nesta verificação. E2E automatizado de Opus não foi executado.

## Testes executados

| Comando | Resultado |
|---|---|
| `pytest tests/unit/test_hex_api.py tests/unit/test_hex_map.py` | 28 passaram |
| `pytest tests/unit/test_hex_api.py tests/unit/test_hex_map.py tests/unit/test_evidence.py` | 44 passaram antes dos testes de tempo, prova e JSON; a rodada hex posterior permaneceu verde |
| `pytest tests/unit tests/integration -m "not weights and not gpu"` | 846 passaram, 7 pulados, 25 deselecionados, 4 falhas |
| `npx tsc --noEmit` | passou |
| Vitest de grupos, registry e abas | passou; `MediaEvidenceSelector.test.tsx` passou com erro não tratado pré-existente de `IntersectionObserver` |

Falhas da suíte padrão, reproduzidas:

| Teste | Causa observada | Relação com a spec 17 |
|---|---|---|
| `test_trim_migration_fixes_legacy_whitespace` | `ensure_trim_usernames_and_emails` ausente | fora do painel |
| `test_zero_grid_runtime_via_plugin` | `libtiff.so.5` ausente | fora do painel |
| `test_forbidden_legacy_names_absent_from_root` | existe `tmp/` na raiz | pasta já presente; a medição usou `tmp/hex-measure` e apagou o arquivo de 5 GB |
| `test_truvil_runtime_status_shape` | falhou na suíte completa e passou na repetição isolada | fora do painel |

## Requisitos

| ID | Estado | Teste ou evidência |
|---|---|---|
| Infra 5 GB, upload, disco, BigInteger, nginx, Celery | feito | `test_evidence.py`; commit `89e682e` |
| Tipos HEIC, TS, JP2, ZIP, XML, JSON | feito no upload | `test_evidence.py` |
| Cobertura soma o tamanho | feito nas amostras testadas | `test_coverage_sums_to_file_size_on_opus_and_mp3`, `test_generated_readers_cover_png_zip_json`, API de cobertura; navegador em `fusca.jpg` mostrou 100% |
| SHA-256 igual depois do mapa | feito | `test_sha256_unchanged_after_map` |
| Leitores da seção 10 | existem | testes gerados e fixtures; seção 10.1 pendente |
| Seção 10.1 | pendente | faltam 3 amostras reais por formato, confronto e mutações |
| Spec 16 seção 12.4 e TU-PAR-012 | pendente | não bloqueia o desenvolvimento; leitores da spec 16 não estão validados em campo |
| TU-HEX-001 a 004, 006 a 008, 012, 014, 016 | feito | `test_hex_map.py` |
| TU-HEX-005 | parcial | TOC Opus testado; bits HEVC sem fixture própria |
| TU-HEX-009 | pendente | repetição estrutural de Opus não tem teste dedicado nesta rodada |
| TU-HEX-010 | feito | `test_aligned_compare_reports_one_insertion` |
| TU-HEX-011 | pendente de execução explícita nesta nota | leitor ISOBMFF marca não referenciado; teste nomeado não rodou aqui |
| TU-HEX-013 | feito | `test_template_isolated_reads_and_timeout` |
| TU-HEX-015 | pendente | compilador oficial do Kaitai não estava no ambiente |
| TU-HEX-017 | feito | `test_structural_search_rejects_bad_grammar` |
| TU-HEX-018 | feito | testes de limite e disco em `test_evidence.py` |
| TI-HEX-001 | parcial | outro perito recebe 404 em `/info` |
| TI-HEX-002 | pendente | explorar e derivado não foram medidos na custódia |
| TI-HEX-003 | feito | `test_changed_file_returns_409` |
| TI-HEX-004 | feito | `test_index_rebuild_keeps_annotations` |
| TI-HEX-005 | parcial | leitura local de 5 GB medida; envio HTTP de 5 GB não executado |
| TI-HEX-006 | feito | `test_annotation_revision_conflict` |
| E2E-HEX-001 | parcial | JPEG no navegador: bytes, árvore e quadro; Opus automatizado não rodou |
| E2E-HEX-002 | parcial | link presente na comparação JPEG; parser Opus tem o link no código |
| Autor usa template não aprovado; admin aprova | feito na API | `test_template_author_uses_unapproved_and_admin_approves` |
| Quadro com hash, offset, template e versão | feito | `test_proof_records_hash_and_offset` e arquivo gerado no navegador |
| Achado sem linguagem de fraude | feito no código dos leitores | revisão textual das mensagens; sem amostra real |
| RN-HEX-01 a 18 | parcial | o que tem teste está acima; o restante permanece pendente |
| Avaliação com peritos | não executada | — |
| Retomada de upload em partes | pendente operacional | envio único; medição HTTP de 5 GB não feita |
| Versão 2 | fora desta entrega | divergência como produto, perfil de origem, roteiro, byte ↔ imagem, quase repetição, autossimilaridade |

## Falhas e limites encontrados

- A primeira abertura do painel falhou com HTTP 500 porque o inspetor de valores serializava `NaN`. Os floats não finitos agora saem como `null`.
- A busca em Python não percorre 5 GB em 5 s. O teto devolve resultado parcial.
- Comparação, padrões e estatística grande ainda rodam no pedido HTTP, sem job separado.
- O quadro PNG desenha o texto com glifo aproximado. O texto do quadro é a referência.
- A tela cobre árvore, bytes, busca, inspetor, achados, estatística, padrões, comparação, marcações e templates. Teclado, minimapa e codificações estão na tela; não houve roteiro E2E para cada tecla.
- Índice acima de 512 MB é recusado. A cota de 20 GB apaga o índice mais antigo. Essa cota não foi exercitada com disco cheio.

## Riscos

| Risco | Classe | O que pode falhar | Como detectar | Como recuperar | Residual |
|---|---|---|---|---|---|
| Leitor aponta byte errado | Alto | campo no offset incorreto | gabarito e seção 10.1 | corrigir o leitor e reconstruir o índice | amostras reais ausentes |
| Busca de 5 GB incompleta | Alto | ocorrência depois do trecho varrido | `partial: true` e `scanned_until` | repetir a busca a partir do offset seguinte, ou job | motor ainda linear em Python |
| Envio de 5 GB | Alto | proxy, tempo ou disco | medir TI-HEX-005 pela API | margem de disco e tempo de 3600 s já configurados | envio único sem retomada |
| Template hostil | Alto | worker preso | teste de tempo limite | processo separado e corte em 60 s | o teste de tempo usa um arquivo de 2 MB |
| Índice e prova em `RESULTS_DIR` | Médio | disco | cota e espaço livre | reconstruir índice; marcações ficam no banco | prova gravada não é elo de custódia |

## Pendências

1. Seção 10.1 de cada leitor.
2. Spec 16, seção 12.4 e TU-PAR-012.
3. TU-HEX-015, se o compilador Kaitai for instalado.
4. Envio HTTP de 5 GB e estrutura de MP4 de 5 GB.
5. Blocos idênticos e estatística no arquivo de 5 GB inteiro.
6. Job para busca, padrões e comparação acima do teto sob demanda.
7. Avaliação com peritos.
8. Publicação, merge e deploy, só com confirmação.
