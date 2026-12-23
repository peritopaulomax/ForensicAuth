# Entrega — spec 17, painel hexadecimal forense

- **Branch:** `spec-17-painel-hexadecimal`
- **Base:** `spec-16-correcao-parsers-conteineres` em `982d29f`
- **Data:** 23/12/2026
- **Checkout principal:** atualizado em 23/12/2026, no mesmo branch, até `38a9384`
- **Push e publicação:** não feitos

Trabalho sem o teste correspondente permanece pendente. **Nenhum leitor é declarado validado em campo.**

## Situação atual

A primeira entrega foi revista no mesmo dia. Esta seção vale mais que o registro da primeira entrega, mantido abaixo como histórico.

### O que mudou desde a primeira entrega

| Tema | Antes | Agora | Teste |
|---|---|---|---|
| MP4 | Ignorava `stsc`: MP4 normal com 92,8% sem referência e 299 achados falsos | Intervalos por `stsc`, `stsz` e `stco`/`co64` | `test_mp4_legit_has_no_unreferenced`, `test_tu_hex_011_sample_outside_table_is_unreferenced` |
| MP3 | Só MPEG-1 Layer III; parava na primeira lacuna | Usa o parser da spec 16 | `test_spec16_mp3_golden_on_panel`, `test_mp3_mpeg2_frames_are_identified`, `test_mp3_gap_does_not_hide_the_rest` |
| Opus | Parava na primeira lacuna | Usa o parser da spec 16, com ressincronização | `test_spec16_opus_golden_on_panel`, `test_gabarito_opus` |
| JPEG | Blocos sem conteúdo | Segmentos em campos com valor | `test_jpeg_segments_have_valued_fields` |
| Repetição de pacotes | Não ligada aos leitores | Cópia é achado alto; sinal periódico é informativo | `test_hex_patterns.py` |
| Cobertura | "Cobertura 100%" mesmo com bytes não identificados | Percentual por situação; leitura parcial e conteúdo não detalhado declarados | `test_coverage_summary_reports_every_status`, `hexCoverage.test.ts` |
| Busca longa | Parava em 5 s | Continua em job, com progresso e cancelamento | `test_search_continues_as_job_after_immediate_window`, `test_long_operation_becomes_job_with_progress_and_cancel` |
| Comparação | Só bytes | Também por estrutura, alinhada (decisão D10) | `test_compare_structure_by_field` |
| Templates | Caixa de texto; resultado não aparecia na tela | Editor de `.ksy` com número de linha e erro na linha; exemplo inicial e guia; campos na árvore e nos bytes. A edição por tabela saiu: não descrevia tamanho variável, repetição nem condição | `test_hex_ksy.py`, `templateModel.test.ts`, `templateReveal.test.ts` |
| Templates `.ksy` | Recusava `file-extension`, enums e `switch-on`; ignorava `instances` | Lê `seq`, `instances`, `switch-on`, enums, bits e repetições; importar, baixar e modelos prontos | `test_hex_ksy.py`, `segments.test.ts`, `templateModel.test.ts` |
| Envio de evidências | Recusava GIF, FLAC, AMR, WMA, WMV, MKV, WebM, DOCX e XLSX | Aceita todo formato que o painel lê, menos SVG | `test_evidence.py` |
| Derivados | Quadro gravado em pasta do servidor, com PNG ilegível | "Salvar em derivados": quadro, bytes, conteúdo de item, entropia, histograma, achados, estrutura e comparação, com registro na custódia e reprodução | `test_hex_export.py`, `test_hex_api.py` |
| Job dos derivados | Um job por salvamento | Um job por leitura; a receita (tipo, posição, template, referência) fica no derivado. "Reproduzir" relê o arquivo sem usar o índice, refaz todos os derivados e compara cada hash. `INCOMPLETE` quando algum não pôde ser refeito. Jobs antigos, com `export_kind`, continuam válidos | `test_one_reading_is_one_job_and_each_derivative_keeps_its_recipe`, `test_reproduction_catches_a_wrong_derivative_and_a_wrong_index`, `test_job_from_the_old_model_still_works` |
| Marca de achado | "!" subia até a raiz | "!" só no item do achado, com cor pela gravidade; na raiz, a quantidade, que abre a lista | `test_finding_marks_only_its_own_item` |
| Explicação dos campos | 29% dos tipos de campo nas amostras | Todos, menos nomes escolhidos pelo autor em XML e JSON; textos em `binary_map/explain.py` | `test_every_field_is_explained_except_names_chosen_by_the_author` |
| PNG, BMP e MP4 | Lidos só por bloco | Campo a campo: dimensões, datas, textos, rotação, codec, tabelas e etiquetas | `test_hex_formats.py` |
| XML e JSON | JSON em um nó só; XML em lista plana de marcações, até 5.000 | Árvore aninhada com a posição de cada chave, atributo e valor; arquivo quebrado mostra o que foi lido até o erro; limites de 32 MB, 300 mil itens e 500 níveis | `test_hex_textual.py`, `treeModel.test.ts` |
| PDF | Só a posição do início de cada objeto, até 5.000 | Segmentos físicos com número, geração, valores e stream de cada objeto; confere xref, startxref, `/Length`, `endobj` e bytes após `%%EOF`; não abre streams comprimidos; campos internos até 250 mil itens | `test_hex_pdf.py` |
| WAV e AVI | Sem leitor | Blocos RIFF, inclusive BWF, RF64 e OpenDML; confere tamanhos, campos de `fmt`, contagem de quadros e índice `idx1`; não decodifica áudio nem vídeo; até 400 mil itens | `test_hex_riff.py` |
| TIFF, ZIP/DOCX, AAC, MPEG-TS, JPEG 2000 | Só os blocos externos | Campos com valor; confere CRC-32 e diretório do ZIP, continuidade do TS, trechos sem referência do TIFF | `test_hex_formats.py` |
| WebP, GIF, FLAC, MKV/WebM, AMR, WMA/WMV | Sem leitor, ou só os blocos | Campos, quadros com tempo; confere CRC e numeração do FLAC, índice do MKV e totais do ASF | `test_hex_formats.py`, `test_hex_riff.py` |
| Versão do leitor | Fixa | `READER_BUNDLE_VERSION` 2.7.0; teste exige versão nova quando o resultado muda | `test_reader_result_change_requires_version_bump` |
| Acesso | Aba dentro das técnicas | Botão em cada evidência e derivado, "Ver nos bytes" nos achados, volta à origem | `hexNav.test.tsx`, `hexFiles.test.ts`, `test_derivative_gets_same_acl_and_hash_check_as_original` |
| Testes | Gravavam em `data/results` | Diretório temporário, com guarda que falha se `data/` mudar | commit `823e1bb` |

Decisões e limites: `docs/developer/DECISOES-2026-12-23.md`, D9 a D11.

### Arquivo de 5 GB

A medição da primeira entrega usou um arquivo **zerado** e **não vale** como desempenho. Na conferência da demonstração, com um MP4 de 5.003.400.008 bytes já indexado:

| Operação | Medido na tela |
|---|---|
| Mostrar os primeiros bytes | 0,6 s |
| Ir ao fim do arquivo | 0,1 s |
| Leitura de estrutura | parcial: varredura NAL limitada aos primeiros 8 MB da carga |

Pela API da demonstração, no mesmo arquivo, em 23/12/2026. Cada etapa começou com o arquivo fora do cache de páginas (`posix_fadvise DONTNEED`); memória é o pico de RSS do processo da API, amostrado a cada 100 ms.

| Operação | Tempo | Pico de RSS da API | Código medido | Registro |
|---|---|---|---|---|
| Indexação da estrutura do MP4 | 5,5 s | 298 MB (286 MB antes) | leitores de `7af7acf` | `measure2.log` |
| Estatística do arquivo inteiro (1.193 pontos, bloco de 4 MiB) | 34 s | não medido: o amostrador lia outro processo nessa execução | `stats.py` de `4200f08` | só no registro da sessão |
| Blocos idênticos de 4 KB, arquivo inteiro | 109,5 s | 598 MB | `e6a0f48` | só no registro da sessão |

Os registros estão em `/mnt/4T-Ext4/ForensicAuth-backups/medicoes-5gb-20261223/`, fora do repositório. Ficaram de fora: a segunda chamada da estatística (0,0 s, devolve o resultado já gravado, não recalcula) e a medição de blocos idênticos de `c51505f` (24,4 s, algoritmo substituído).

Envio HTTP de 5 GB: **sem medição**.

### Continua pendente

1. Seção 10.1 de cada leitor: 3 amostras reais por formato, confronto com outra ferramenta e mutações.
2. Spec 16, seção 12.4 (gravações reais, sobretudo WhatsApp) e TU-PAR-012.
3. TU-HEX-005 para bits HEVC, e TU-HEX-015, que depende do compilador Kaitai.
4. TI-HEX-002: explorar e salvar derivado, medidos na custódia.
5. Medições de 5 GB listadas acima.
6. Avaliação com peritos.

---

# Registro da primeira entrega (histórico, substituído)

O que segue descreve o estado até `760f0b5`. Números de cobertura, medição de 5 GB, requisitos e pendências desta parte **não** representam a versão atual.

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
| Quadro com hash, offset, template e versão | feito | `test_export_saves_derivatives_with_custody_and_exploring_does_not` e arquivo gerado no navegador |
| Achado sem linguagem de fraude | feito no código dos leitores | revisão textual das mensagens; sem amostra real |
| RN-HEX-01 a 18 | parcial | o que tem teste está acima; o restante permanece pendente |
| Avaliação com peritos | não executada | — |
| Retomada de upload em partes | pendente operacional | envio único; medição HTTP de 5 GB não feita |
| Versão 2 | fora desta entrega | divergência como produto, perfil de origem, roteiro, byte ↔ imagem, quase repetição, autossimilaridade |

## Falhas e limites encontrados

- A primeira abertura do painel falhou com HTTP 500 porque o inspetor de valores serializava `NaN`. Os floats não finitos agora saem como `null`.
- A busca em Python não percorre 5 GB em 5 s. O teto devolve resultado parcial.
- Comparação, padrões e estatística grande ainda rodam no pedido HTTP, sem job separado.
- O quadro em imagem mostra até 256 bytes; o texto que o acompanha, até 64 KB. Os dois declaram o corte.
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
