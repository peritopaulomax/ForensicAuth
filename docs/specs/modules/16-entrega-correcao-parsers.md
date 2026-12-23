# Entrega — spec 16, correção dos parsers de contêineres

- **Branch:** `spec-16-correcao-parsers-conteineres`
- **Base:** `e8b175c`
- **HEAD desta entrega:** memória do MP3 corrigida neste fechamento; o commit anterior da nota é `007b84b`
- **Data:** 22/12/2026
- **Merge e deploy:** não feitos
- **Spec 17:** não implementada
- **Seção 12.4:** pendente. Não há conjunto real de validação.

Esta nota registra o que foi executado e o que ficou de fora. Não declara a spec cumprida por inteiro.

## Commits

| Commit | Fase |
|---|---|
| `fde8107` | Spec 16 revisada |
| `738053c` | Fase 0: gabarito, leitor independente e testes |
| `84ed355` | Fase 1 |
| `99381eb` | Fase 2 |
| `596d96f` | Fase 3A |
| `ac3145b` | Fase 3B |
| `c80e4fd` | Fase 4 |
| `97453e8` | Fase 5 |
| `d3b62cb` | Fase 6 |
| `876b258` | Chave `_on_progress` nos plugins fora do parser |
| `9d17dba` | Cobertura JPEG: entropia após RST não é lacuna |
| `495559d` | Cabeçalho ISOBMFF inválido vira bytes não reconhecidos |
| `007b84b` | Nota de entrega |
| memória | O parser MP3 agrega contagens e retém só amostra, mudanças, lacunas e achados |

## Estado por ID

| ID | Estado | Commit | Teste |
|---|---|---|---|
| MP3-01 | feito | `596d96f` | `test_mp3_01_reads_all_frames` |
| MP3-02 | feito | `84ed355` | `test_mp3_02_does_not_claim_consistent_without_full_read` |
| MP3-03 | feito | `596d96f` | `test_mp3_03_gap_is_reported` |
| MP3-04 | feito | `596d96f` | `test_mp3_04_truncation_is_reported` |
| MP3-05 | feito | `596d96f` | `test_mp3_05_duration_uses_all_frames` |
| MP3-06 | feito | `596d96f` | `test_mp3_06_mpeg2_uses_576_samples` |
| MP3-07 | feito | `ac3145b` | `test_mp3_07_repeated_id3_frames_are_kept` |
| MP3-08 | feito | `ac3145b` | `test_mp3_08_comm_utf16_bom` |
| MP3-09 | feito | `ac3145b` | `test_mp3_09_comm_utf16be` |
| MP3-10 | feito | `ac3145b` | `test_mp3_10_unsync_and_extended_header` |
| MP3-11 | feito | `596d96f` | `test_mp3_11_12_xing_count_and_not_audio` |
| MP3-12 | feito | `596d96f` | `test_mp3_11_12_xing_count_and_not_audio` |
| MP3-13 | feito | `596d96f` | varredura com ressincronização; `lacuna.mp3` |
| MP3-14 | feito | `d3b62cb` | `test_mp3_14_layer_ii_frames_are_accepted` |
| MP3-15 | feito | `d3b62cb` | `test_mp3_15_trailing_ape_lyrics_and_id3_are_recognized` |
| MP3-16 | feito | `d3b62cb` | `test_mp3_16_frame_crc_and_lame_fields` |
| MP3-17 | feito | `84ed355` | `test_com_01_report_has_no_datetime_or_absolute_path` |
| MP3-18 | feito | `84ed355` | `test_mp3_18_vbr_is_not_alert` |
| MP3-19 | feito | `84ed355` | `test_mp3_19_vbr_without_header_is_not_suspect` |
| MP3-20 | feito | `84ed355` | `test_mp3_20_stereo_joint_stereo_is_not_alert` |
| MP3-21 | feito | `ac3145b` | `test_mp3_21_last_id3_frame_is_kept` |
| OPUS-01 | feito | `99381eb` | `test_opus_01_does_not_stop_at_first_gap` |
| OPUS-02 | feito | `99381eb` | `test_opus_02_trailing_bytes_are_reported` |
| OPUS-03 | feito | `99381eb` | `test_opus_03_crc_mismatch_is_reported` |
| OPUS-04 | feito | `99381eb` | `test_opus_04_continuation_page_is_not_toc_source` |
| OPUS-05 | feito | `84ed355` | `test_opus_05_bandwidth_table` |
| OPUS-06 | feito | `84ed355` | `test_opus_06_legitimate_mode_change_is_not_warning` |
| OPUS-07 | feito | `84ed355` | `test_opus_07_granule_minus_one_is_not_error` |
| OPUS-08 | feito | `84ed355` | relatório sem conformidade automática |
| OPUS-09 | feito | `99381eb` | `test_opus_09_toc_comes_from_audio_packets` |
| OPUS-10 | feito | `99381eb` | `test_opus_10_tags_spanning_pages` |
| OPUS-11 | feito | `99381eb` | `test_opus_11_repeated_comments_are_preserved` |
| OPUS-12 | feito | `99381eb` | `test_opus_12_chained_streams_one_serial_finding` |
| OPUS-13 | feito | `99381eb` | `test_opus_13_truncated_header_is_reported` |
| OPUS-14 | feito | `84ed355` | `test_opus_signatures_remain_unvalidated` |
| OPUS-15 | feito | `d3b62cb` | `test_opus_15_mapping_family_table` |
| OPUS-16 | feito | `d3b62cb` | `test_opus_16_audio_payload_is_not_retained` |
| BMFF-01 | feito | `c80e4fd`, `495559d` | `test_bmff_01_trailing_unrecognized_bytes` |
| BMFF-02 | feito | `c80e4fd` | `test_bmff_02_oversize_box_alerts` |
| BMFF-03 | feito | `c80e4fd` | `BMFF_CHILD_OVERFLOW` no registro L |
| JPEG-01 | feito | `c80e4fd` | `test_jpeg_01_trailing_bytes_after_eoi` |
| JPEG-02 | feito | `c80e4fd`, `9d17dba` | `test_jpeg_02_bytes_between_markers_are_reported` |
| JPEG-03 | feito | `c80e4fd` | `test_jpeg_markers_source_does_not_use_read_bytes` |
| COM-01 | feito | `84ed355` | `test_com_01_report_has_no_datetime_or_absolute_path` |
| COM-02 | feito | `738053c` | `tests/fixtures/audio/` versionado |
| COM-03 | feito | `738053c` | `test_com_03_mp3_result_matches_golden_frame_count` |
| COM-04 | feito | `99381eb`, `596d96f`, `c80e4fd`, `876b258` | `test_progress_callback_key.py` |
| TU-PAR-001 | feito | `99381eb`, `596d96f` | regiões cobrem o arquivo |
| TU-PAR-012 | pendente | — | não há suíte de entradas aleatórias e mutações |
| TU-PAR-014 | feito | `99381eb` | `test_tu_par_014_ogg_crc_algorithm_and_libopus_pages` |
| TU-PAR-015 | feito | `99381eb`, `596d96f` | cancelamento no meio da varredura |
| TU-PAR-016 | feito | `c80e4fd` | `test_tu_par_016_intact_similarity_and_jpeg_compare_unchanged` |
| 12.3 | parcial | — | ffprobe rodou em quatro fixtures; ver divergências abaixo |
| 12.4 | pendente | — | sem amostras reais |

Na fase 0, os testes novos falhavam com `--runxfail` por asserção, não por import ou arquivo ausente. Nenhum `pytest.mark.xfail` desta spec resta em `tests/unit/test_parser_spec16.py`.

## Nove arquivos, antes e depois

O “antes” é o parser de `e8b175c`. O “depois” foi medido em `495559d` e conferido de novo depois da mudança de memória. Os nove arquivos deram o mesmo resultado.

| Arquivo | Antes | Depois |
|---|---|---|
| `a.mp3` | 100 quadros | 1151 quadros, duração estrutural 30,040816 s, cobertura completa, sem achado |
| `emenda.mp3` | 100 quadros | 1537 quadros, duração 40,124082 s, achados `MP3_ID3_MIDSTREAM`, `MP3_XING_MIDSTREAM`, `MP3_PARAM_CHANGE`, `MP3_XING_COUNT`, `MP3_XING_BYTES`, `MP3_BITRATE_VARIES` |
| `trunc.mp3` | 100 quadros | 478 quadros, 173 bytes não reconhecidos, `MP3_TRUNCATED`, `MP3_XING_COUNT`, `MP3_XING_BYTES` |
| `lacuna.mp3` | 100 quadros | 1150 quadros, 930 bytes não reconhecidos, `MP3_GAP`, `MP3_XING_COUNT`, `MP3_XING_BYTES` |
| `a.opus` | 23 páginas, aviso de mudança de TOC | 23 páginas, CRC ok, duração 20,0 s, `OPUS_MODE_CHANGE` duas vezes, 0 bytes não reconhecidos |
| `lixo.opus` | 23 páginas, sem relato do resto | `OGG_TRAILING`, 4200 bytes não reconhecidos, duração 20,0 s |
| `crc.opus` | CRC não conferido | `OGG_CRC`, duração 20,0 s |
| `meio.opus` | 11 páginas | 23 páginas, `OGG_GAP`, 16 bytes não reconhecidos, duração 20,0 s |
| `cont.opus` | erro de granule e aviso de TOC | 4 páginas, CRC ok, duração 0,12 s, sem achado |

Fixtures de contêiner medidas no mesmo ponto:

| Arquivo | Resultado |
|---|---|
| `a.jpg` | cobertura completa, sem achado |
| `jpeg_trailing.jpg` | 5000 bytes após o EOI, `JPEG_TRAILING` |
| `a.mp4` | árvore lista `ftyp`, `free`, `mdat`, `moov`; cobertura completa |
| `mp4_trailing.mp4` | 3008 bytes não reconhecidos a partir de 4411, `BMFF_TRAILING`; a árvore continua só com as quatro caixas válidas |
| `mp4_oversize.mp4` | `BMFF_OVERSIZE`, mensagem de tamanho maior que o arquivo |

`golden.json` registra FFmpeg `8.0.1-3ubuntu2` e o SHA-256 de cada arquivo. Os testes leem os arquivos versionados e não os regeneram.

## Verificação cruzada com ffprobe

| Arquivo | Parser | ffprobe | Explicação |
|---|---|---|---|
| `a.mp3` | duração estrutural 30,040816 s | 30,000000 s | o ffprobe usa a duração declarada; a estrutural soma 1150 quadros de áudio de 1152 amostras a 44100 Hz e exclui o quadro Info |
| `emenda.mp3` | 40,124082 s | 35,085125 s | o arquivo concatena dois fluxos; o parser soma todos os quadros, o ffprobe não reproduz essa soma |
| `a.opus` | 20,0 s | 20,006500 s | diferença de pre-skip e granule final |
| `cont.opus` | 0,12 s | 0,126500 s, com erro “Error parsing the packet header” | o arquivo de continuação não é um fluxo que o ffprobe leia por inteiro |

A seção 12.3 não foi fechada para um conjunto maior de arquivos legítimos.

## Testes

Comando do backend, ambiente `forensicauth`, `PYTHONPATH=src/backend`:

```text
pytest tests/unit tests/integration -m "not weights and not gpu" -q --tb=line
```

Resultado depois da correção de memória: **5 failed, 814 passed, 7 skipped, 25 deselected**.

As cinco falhas, comparadas com o mesmo teste em worktree destacada de `e8b175c`:

| Teste | Erro neste branch | Em `e8b175c` | Classificação |
|---|---|---|---|
| `tests/unit/test_auth.py::TestUserService::test_trim_migration_fixes_legacy_whitespace` | `ImportError: cannot import name 'ensure_trim_usernames_and_emails' from 'app.db_migrations'` | o mesmo `ImportError` | fora da spec |
| `tests/unit/test_jobs.py::TestJobService::test_submit_job_valid` | `AssertionError`: o resultado inclui `evidence_citation` e `evidence_original_filename` além de `threshold` | passou | não é fora da spec; vem da alteração local não commitada em `job_service.py` |
| `tests/unit/test_plugin_contracts.py::test_zero_grid_runtime_via_plugin` | `libzero.so_` não carrega: `libtiff.so.5: cannot open shared object file` | o mesmo erro | fora da spec |
| `tests/unit/test_repo_forbidden_names.py::test_forbidden_legacy_names_absent_from_root` | `AssertionError: sobras na raiz: ['tmp']` | passou; a worktree não tem `tmp/` | não é fora da spec; a pasta `tmp/` não rastreada está só na árvore atual |
| `tests/unit/test_truvil.py::test_truvil_runtime_status_shape` | `Checkpoint TruVIL ausente` e o caminho aponta para o diretório temporário criado por `test_huggingface_cache_ignores_incomplete_env_cache` | o mesmo erro, com o mesmo desvio de caminho | fora da spec |

Isolado, o teste TruVIL passa nas duas árvores. Ele falha na suíte porque o teste anterior de cache deixa `MODELS_DIR` resolvido para o diretório temporário.

Skips:

- `test_audio_representations.py` — script de repair ausente em `ops/calibration`
- `test_legacy_plugins.py` — probe só para Windows
- `test_legacy_plugins.py` — `libzero` indisponível
- `test_peritus_bridge.py` — três skips, `Imagem9.zip` ausente
- `test_wavelet_noise_residue.py` — referência C++ indisponível

`tests/unit/test_parser_spec16.py` e `tests/unit/test_progress_callback_key.py`: 64 passaram depois do último commit.

Frontend, `npm run test -- --run`, repetido neste fechamento: **1 failed, 132 passed**, mais um erro não tratado.

- Falha: `src/config/mediaAnalysisGroups.test.ts` espera os grupos PDF sem `pdf-inspetor`. A alteração local não commitada inclui esse grupo.
- Erro: `IntersectionObserver is not defined` em `EvidenceThumbnail.tsx`, durante `MediaEvidenceSelector.test.tsx`.

A suíte geral não está verde.

## Tempo e memória

Medição anterior, com um `FrameInfo` por quadro: MP3 de 500 MB em 7,485 s e RSS máximo 1048116 KB.

Medição depois de agregar os quadros. O pico foi lido em `/proc/self/status` no instante de maior `VmRSS`.

| Arquivo | Tamanho | Tempo | RSS máximo | RssAnon | RssFile | RssShmem | Resultado |
|---|---|---|---|---|---|---|---|
| MP3 de 500 MB | 512000878 bytes | 6,71 s | 23480 KB | 7344 KB | 6884 KB | 9252 KB | 1225002 quadros, amostra de 32, 3 regiões, cobertura completa |
| Opus de 1 hora, 64 kbps | 39620895 bytes | 3,496 s | 135508 KB | 90236 KB | 6892 KB | 38380 KB | 3603 páginas, 180003 pacotes, cobertura completa, payload de página não retido |

`/usr/bin/time -v` no mesmo MP3 registrou RSS máximo de 22112 KB. A soma de RssAnon, RssFile e RssShmem no pico amostrado é o RSS desse instante. Os dois arquivos ficaram abaixo da meta de 300 MB. O parser MP3 não guarda um objeto por quadro.

## Telas

Caso `JEC - Exemplos` (`eeaf925b-1c3a-45b7-a835-f9ca979638b7`):

- Parser MP3, job `638da472-2e4c-49a0-a077-1675b84cdc64`: a tela mostrou “Versão do parser: 2.0.0 · schema 2”, cobertura de 782926 bytes e 1784 frames. O resumo não traz `filepath`.
- Parser Opus, job `482e509c-3f58-4e3d-866e-7d4b26208244`: versão 2.0.0, 86483 bytes examinados, achado informativo `OPUS_NO_EOS`.
- Resultado antigo `7c16dd8c-1284-46ea-98b2-ff609cba1345`, sem `parser_version` nem `coverage`: a tela abriu o relatório e os 255 frames, sem a linha de versão.
- Metadados de `fusca.jpg`, job `a741f0a4-6c65-4218-a0a3-3dd2d12d4986`: a aba Estrutura JPEG mostrou versão 2.0.0 e, nesse job anterior à correção `9d17dba`, 258329 bytes não reconhecidos e `JPEG_GAP`. A releitura direta do mesmo arquivo depois da correção deu 0 bytes não reconhecidos e nenhum achado. Uma nova extração pela tela, depois da correção, não gerou job novo: os cliques voltaram ao job antigo.
- Parser ISO BMFF: a página abriu e informou “Nenhuma evidência de video neste caso.” Não há MP4 em `data/uploads`. O parser foi exercido nas fixtures, não nessa tela.

## Desvios e pendências

- 12.4 permanece pendente.
- TU-PAR-012 não foi implementado.
- 12.3 ficou parcial.
- A meta de memória de 300 MB foi medida de novo no MP3 de 500 MB e ficou abaixo do limite.
- `MP3_RESERVOIR` continua experimental.
- Assinaturas Opus em `reference_data/container_signatures/opus.yaml` continuam não validadas.
- Análises antigas não foram reprocessadas.
- O job de metadados `a741f0a4-…` guarda a cobertura JPEG anterior à correção da entropia. Uma reexecução nova é necessária para a tela mostrar o valor corrigido.
- `mp4_oversize.mp4` marca `BMFF_OVERSIZE`. O leitor independente também registra os 8 bytes finais como não reconhecidos; o parser mantém esses bytes na região da caixa truncada e não os conta como não reconhecidos.
- Alterações locais alheias a esta spec permanecem fora dos commits.

## Riscos

| Risco | Classe | O que pode falhar | Como detectar | Como recuperar | Residual |
|---|---|---|---|---|---|
| Achado estrutural lido como fraude | Alto | `JPEG_GAP` ou `MP3_GAP` em arquivo legítimo | comparar achado com causa possível no relatório | reexecutar na versão corrigida; não reescrever laudo antigo automaticamente | resultados já gravados conservam o texto da versão que os gerou |
| Memória do MP3 longo | Baixo | um arquivo hostil com milhões de lacunas ainda acumula achados | RSS e contagem de achados durante o job | cancelar o job; limite de 600 s | a amostra de quadros fica limitada; a lista de lacunas ainda cresce com o número de lacunas |
| Worker antigo | Alto | job novo sai com o parser anterior | resumo sem `parser_version` ou com `filepath` | reiniciar o worker CPU e reexecutar | vários workers antigos estavam na mesma fila durante a verificação |
| Similaridade | Alto | região desconhecida entrar no grafo ou nos marcadores | `test_tu_par_016` e hash dos marcadores de `a.jpg` | reverter o commit que alterou a árvore | a comparação de arquivos defeituosos pode mudar de propósito |
| 12.4 ausente | Alto | falso alerta em gravação real | conjunto real ainda não reunido | não usar esta entrega como validação de campo | a spec não pode ser declarada validada em amostra real |
