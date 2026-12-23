# 16 — Correção dos parsers de contêineres (MP3, Ogg/Opus, ISOBMFF, JPEG)

- **Status:** Fases 0 a 6 no branch `spec-16-correcao-parsers-conteineres`; entrega em `16-entrega-correcao-parsers.md`. A meta de memória do MP3 de 500 MB foi medida de novo. Seção 12.4 e TU-PAR-012 permanecem pendentes
- **Tipo:** plano de ação + especificação
- **Base analisada:** commit `e8b175c` (17/12/2026)
- **Audiência:** desenvolvedores, agentes de código, revisores forenses
- **Relacionados:** `07-module-audio.md`, `08-module-video.md`, `06-module-image.md`
- **Fora de escopo desta spec:** painel hexadecimal (spec 17, `17-painel-hexadecimal-forense.md`). Esta correção não depende da spec 17.
- **Regra de ouro:** nenhum parser pode concluir "sem inconsistência" sobre bytes que não leu.

---

## 0. Mandato de execução

Autorizada a mudança de resultado (Regra 8) somente em:

- `forensics/audio`: `mp3_parser.py`, `opus_parser.py`, `container_parser_jobs.py`, `audio_probe.py`
- `forensics/video/isom_parser.py`
- `core/metadata`: `jpeg_markers.py`, `jpeg_structure_dump.py`

Critério: igual ao anterior onde estava certo; igual ao gabarito onde estava errado.

Podem mudar também, no necessário: plugins `mp3`/`opus`, `core/reproducibility.py`, `AudioContainerParserAnalysis.tsx`, a base de assinaturas, testes e docs.

Encanamento autorizado até o artefato com hash: `core/metadata/jpeg_structure.py`, `extractor.py`, `video_extractor.py`, `metadata_plugin.py`, `isomedia_parser_plugin.py`, `core/job_artifacts.py`, `core/reproducibility.py` e as telas que exibem esses resultados.

Complementos aceitos na revisão:

1. Gate da fase 0 com `pytest.mark.xfail(strict=True, reason="<ID>")`. A suíte permanece verde; XPASS obriga a retirar a marca. A entrega da fase 0 prova, com `--runxfail`, que cada teste falha pelo motivo esperado.
2. Progresso e cancelamento usam `pop_progress_callback` e `report_progress` de `core/progress.py`. A chave é `_on_progress`. Relato por volume lido ou por tempo. `JobCancelled` herda de `BaseException`; retirar `except:` sem tipo no parser MP3. Corrigir a chave também em `isomedia_parser_plugin`. O mesmo erro de chave em `isomedia_compare`, `jpeg_structure_compare`, `pdf_inspector`, `pdf_forensic_extract` e `pdf_structure_similarity` é corrigido só na leitura do callback, em commit separado, sem tocar nos algoritmos. Teste com cancelamento no meio da varredura.
3. JPEG e MP4 até o artefato com hash, com as restrições da seção 8.1.
4. CRC do Ogg: algoritmo próprio; vetores `entrada vazia = 0x00000000` e `"123456789" = 0x89A1897F` testam só o algoritmo. A prova principal é conferir todas as páginas de um arquivo gerado pelo libopus. A RFC 3533 não traz vetor de teste.
5. Ambiente: `golden.json` grava a versão do FFmpeg e o SHA-256 de cada arquivo. Os testes usam os arquivos versionados e nunca os regeneram. JPEG lido por blocos ou mmap, sem mudar os marcadores retornados.

`sample_opus` não deve quebrar o job: CRC errado é achado, `success` continua `true`, e o teste passa a exigir `OGG_CRC`.

`filepath` não entra no hash canônico do resultado do plugin; sai do resumo JSON por expor o caminho do servidor. O que quebra o hash é o texto de `report`.

O defeito do ID3 (`len(data) - 10`) entra na fase 3B, com teste.

Sem amostras reais, a seção 12.4 permanece pendência.

---

## 1. Resumo

Os parsers atuais entregam conclusões sobre o arquivo inteiro depois de examinar só uma parte dele. Isso foi reproduzido em teste, com arquivos gerados para esse fim (seção 3).

| Prioridade | O que corrigir | Consequência pericial hoje |
|---|---|---|
| **P0** | MP3 lê só 100 quadros | Emenda após ~2,6 s recebe "Arquivo consistente" |
| **P0** | Opus para no primeiro bloco inválido, sem avisar | Dados ocultos ou resto do áudio são ignorados |
| **P0** | Opus não confere o CRC | Byte adulterado passa sem alerta |
| **P0** | Tabela de largura de banda do Opus errada em 22 de 32 códigos | Informação técnica incorreta no relatório |
| **P0** | Falsos alertas do Opus | Arquivo legítimo é descrito como inconsistente |
| **P1** | Tags ID3 perdidas ou corrompidas; duração errada; relatório não reproduzível | Omissão de metadado e reexecução com hash diferente |
| **P1** | Textos acusatórios do MP3 (VBR, Stereo/Joint Stereo) | Arquivo legítimo descrito como suspeito |
| **P2** | MP4 e JPEG não informam bytes após o fim | Mesma classe de omissão |

**Ordem recomendada:** esta correção vem antes de qualquer painel hexadecimal futuro.

### Escopo

**Inclui:** corrigir os quatro parsers, informar cobertura de leitura e criar arquivos de teste com gabarito.

**Não inclui:** revisar ou reprocessar análises já feitas, decodificar áudio, substituir parsers por bibliotecas de alto nível (proibido por RN-AUD-01), criar o painel hexadecimal ou decidir se houve fraude.

---

## 2. Princípios

1. **Cobertura declarada.** Todo resultado informa quantos bytes foram lidos, reconhecidos e não reconhecidos.
2. **Fato, interpretação e hipótese são coisas diferentes.** "CRC da página 12 não confere" é fato. "Página alterada após a gravação" é hipótese.
3. **Ausência de achado não é prova de integridade.** O texto do relatório precisa dizer isso.
4. **Falso alerta também é defeito.** Comportamento legítimo do codec não pode aparecer como suspeita.
5. **Resultado antigo não é reescrito.** Correção gera versão nova; o que já foi emitido permanece como estava.
6. **Leitura parcial.** Com cobertura incompleta, o relatório nunca diz "consistente" nem "nenhuma inconsistência", nem sobre o trecho lido.

---

## 3. Evidência dos defeitos

### 3.1 Como foi testado

Os parsers foram executados sem alteração sobre arquivos sintéticos. O valor correto veio de um leitor de conferência independente. **Nenhum arquivo de caso real foi usado.**

A evidência original usou FFmpeg 6.1.1. Os arquivos versionados neste ciclo são gerados com o FFmpeg disponível no ambiente de implementação; os números de gabarito são recalculados pelo leitor independente e gravados em `tests/fixtures/audio/golden.json`, junto com a versão do FFmpeg e o SHA-256 de cada arquivo.

### 3.2 MP3

| Arquivo | Construção | Parser atual | Valor correto |
|---|---|---|---|
| `a.mp3` | 30 s, 44,1 kHz, 128 kbps | 100 quadros; duração 2,61 s | total real de quadros, sendo 1 Info; ~30 s |
| `emenda.mp3` | `a.mp3` + 10 s em 22,05 kHz, 64 kbps | 100 quadros; "Arquivo consistente"; "Nenhum alerta" | mudança de parâmetros na posição recalculada |
| `trunc.mp3` | `a.mp3` cortado em 200.000 bytes | mesma saída do original | último quadro incompleto, com bytes esperados e presentes |
| `lacuna.mp3` | 512 bytes estranhos inseridos no byte 20.000 | mesma saída do original | lacuna percebida no início do quadro seguinte |

> Em `lacuna.mp3`, a inserção foi no byte 20.000, no meio de um quadro. A leitura estrutural só a percebe onde o quadro seguinte deveria começar. O relatório deve dizer "percebida em", e não "inserida em".

### 3.3 Opus

| Arquivo | Construção | Parser atual | Valor correto |
|---|---|---|---|
| `a.opus` | 20 s, codificado normalmente por libopus | avisos de mudança de TOC | Arquivo íntegro; o codificador pode alternar modos |
| `lixo.opus` | `a.opus` + 4.200 bytes de texto no fim | Nada sobre os bytes extras | bytes não reconhecidos após a última página |
| `crc.opus` | 1 byte invertido no meio | Nenhum erro | CRC inválido na página afetada |
| `meio.opus` | 16 bytes zero inseridos entre páginas | Lê só parte das páginas | lacuna registrada; duração do arquivo original |
| `cont.opus` | Arquivo válido com pacote dividido em duas páginas | erro de granule e aviso de TOC | Válido; TOC lido do pacote, não da página de continuação |

### 3.4 Largura de banda do Opus

A função `get_bandwidth()` diverge da tabela de configurações da RFC 6716 em **22 dos 32 códigos**:

| Códigos | Valor atual | Valor correto (RFC 6716) |
|---|---|---|
| 0–1 | Narrowband | Narrowband |
| 2–3 | Wideband | Narrowband |
| 4–7 | Wideband | Mediumband |
| 8–11 | Wideband | Wideband |
| 12–13 | Narrowband | Super-wideband |
| 14–15 | Wideband | Fullband |
| 16–19 | Super-wideband | Narrowband |
| 20–23 | Fullband | Wideband |
| 24–27 | Fullband | Super-wideband |
| 28–31 | Fullband | Fullband |

### 3.5 MP4 e JPEG

| Caso | Parser atual | Correto |
|---|---|---|
| JPEG + 5.000 bytes após o EOI | Mesma saída do original | Informar 5.000 bytes após o fim da imagem |
| MP4 + 3.008 bytes com cabeçalho inválido | Mesma árvore do original | Informar bytes não reconhecidos e sua posição |
| MP4 com caixa de tamanho impossível | Mostra caixa enorme, sem alerta | Marcar "tamanho maior que o arquivo" |

---

## 4. Catálogo de defeitos

Situação inicial: **T** = reproduzido em teste; **L** = identificado na leitura do código, a confirmar com teste. Se um item L não se confirmar, registrar e não "corrigir".

### 4.1 MP3 — `src/backend/forensics/audio/mp3_parser.py`

| ID | Prio. | Sit. | Defeito | Causa |
|---|---|---|---|---|
| MP3-01 | P0 | T | Só 100 quadros são lidos | `max_frames = 100` em `parse_frames` |
| MP3-02 | P0 | T | "Arquivo consistente" sem ler tudo | `generate_report` usa só `self.frames` |
| MP3-03 | P0 | T | Lacunas e bytes estranhos são pulados em silêncio | `f.seek(offset + 1)` sem registro |
| MP3-04 | P0 | T | Truncamento não é informado | O tamanho do último quadro não é comparado ao fim do arquivo |
| MP3-05 | P1 | T | Duração é a dos 100 primeiros quadros | `len(self.frames) * 1152` |
| MP3-06 | P1 | L | Em MPEG-2/2.5 Layer III, a duração dobra | São 576 amostras por quadro, não 1.152 |
| MP3-07 | P1 | T | Tags repetidas se perdem | `frames` é um dicionário por ID |
| MP3-08 | P1 | T | `COMM` em UTF-16 sai corrompido | Procura um único `0x00` como fim da descrição |
| MP3-09 | P1 | L | `COMM` em UTF-16BE retorna vazio | Codificação 2 não é tratada |
| MP3-10 | P1 | L | Dessincronização, cabeçalho estendido, rodapé, compressão e criptografia do ID3v2 são ignorados | Flags lidas, mas não aplicadas |
| MP3-11 | P1 | L | Total do Xing/Info não é comparado ao total real | Só é exibido |
| MP3-12 | P1 | L | Quadro Xing/Info conta como áudio | Não há distinção |
| MP3-13 | P1 | L | Falso sincronismo é possível após lacuna | Aceita um cabeçalho isolado, sem confirmar o próximo |
| MP3-14 | P2 | L | Layers I e II são rejeitados | Tabela de bitrate é `None` |
| MP3-15 | P2 | L | APEv2, Lyrics3 e ID3v2 no meio ou no fim não são reconhecidos | Não implementado |
| MP3-16 | P2 | L | CRC do quadro e campos LAME (atraso, preenchimento, CRC) não são examinados | Não implementado |
| MP3-17 | P1 | L | Relatório muda a cada execução | Ver COM-01 |
| MP3-18 | P0 | T | "ALERTA: VBR detectado" | Bitrate variável tratado como alerta |
| MP3-19 | P0 | T | "VBR sem header (suspeito)" | Ausência de Xing/Info tratada como suspeita |
| MP3-20 | P0 | T | Stereo e Joint Stereo geram alerta de canal | Compara o modo, não o número de canais |
| MP3-21 | P1 | L | Último frame ID3 some | `while pos < len(data) - 10`; some tag vazia ou, no ID3v2.2, corpo de até 4 bytes |

### 4.2 Opus — `src/backend/forensics/audio/opus_parser.py`

| ID | Prio. | Sit. | Defeito | Causa |
|---|---|---|---|---|
| OPUS-01 | P0 | T | Leitura para no primeiro bloco que não é `OggS` | `parse_single_page` devolve `None` para erro e para fim |
| OPUS-02 | P0 | T | Bytes restantes não são informados | Não compara com `filesize` |
| OPUS-03 | P0 | T | CRC lido, mas não conferido | Ausência de cálculo |
| OPUS-04 | P0 | T | TOC lido do primeiro byte de cada **página** | Em página de continuação esse byte está no meio de um pacote |
| OPUS-05 | P0 | T | Largura de banda errada em 22 códigos | Tabela de `get_bandwidth` |
| OPUS-06 | P0 | T | Mudança legítima de modo vira aviso | Compara com o primeiro TOC |
| OPUS-07 | P0 | T | Granule −1 é tratado como número enorme e gera erro | Lido como inteiro sem sinal |
| OPUS-08 | P0 | L | "Conforme com RFC 7845" sem conferir CRC nem o fim do arquivo | `generate_report` |
| OPUS-09 | P1 | L | Só um TOC por página, chamado de "pacotes" | Uma página costuma ter vários pacotes |
| OPUS-10 | P1 | L | `OpusTags` dividido em várias páginas é dado como truncado | Só examina a segunda página |
| OPUS-11 | P1 | L | Comentários repetidos se perdem | Dicionário por nome |
| OPUS-12 | P1 | L | Encadeamento gera um erro por página | Só compara com o primeiro serial |
| OPUS-13 | P1 | L | Página cortada no cabeçalho some sem aviso | `except struct.error: return None` |
| OPUS-14 | P1 | L | Origem "ALTA" com base só no serial 0 ou 100 | Ver seção 7 |
| OPUS-15 | P2 | L | Famílias de mapeamento com tabela adicional não são interpretadas | Não implementado |
| OPUS-16 | P2 | L | Todo o áudio fica em memória | `OggPage.data` |

### 4.3 ISOBMFF — `src/backend/forensics/video/isom_parser.py`

| ID | Prio. | Sit. | Defeito |
|---|---|---|---|
| BMFF-01 | P1 | T | Para no primeiro cabeçalho inválido sem informar o restante |
| BMFF-02 | P1 | T | Tamanho maior que o arquivo não gera alerta |
| BMFF-03 | P1 | L | Caixa filha pode ultrapassar a caixa mãe sem alerta |

### 4.4 JPEG — `jpeg_markers.py` e `jpeg_structure_dump.py`

| ID | Prio. | Sit. | Defeito |
|---|---|---|---|
| JPEG-01 | P1 | T | Bytes após o primeiro EOI não são informados |
| JPEG-02 | P1 | L | Bytes estranhos entre segmentos são pulados sem registro |
| JPEG-03 | P1 | L | Arquivo inteiro carregado com `read_bytes()` |

> Bytes após o EOI têm causas legítimas: imagens múltiplas (MPF), foto com movimento, dados de fabricante. O achado é "há N bytes após o EOI", com identificação do conteúdo quando possível, e nunca "arquivo adulterado".

### 4.5 Comuns

| ID | Prio. | Sit. | Defeito |
|---|---|---|---|
| COM-01 | P1 | L | O texto `report` traz data, hora e caminho absoluto. Como `report` participa do hash canônico, a reexecução tende a gerar hash diferente |
| COM-02 | P1 | T | A pasta `tests/fixtures/audio/`, prevista em `test-module-audio.md`, não existe |
| COM-03 | P1 | L | Os testes de MP3 e Opus só verificam que o parser roda, não se o resultado está certo |
| COM-04 | P1 | L | Plugins leem `_progress_reporter`; o serviço injeta `_on_progress` |

---

## 5. Comportamento exigido — MP3

### 5.1 Leitura

1. Abrir por mapeamento de memória ou blocos. Não carregar o arquivo inteiro.
2. Delimitar tags nas extremidades: ID3v2 no início; ID3v1, APEv2, Lyrics3 e ID3v2 no fim.
3. Percorrer **toda** a região de áudio.
4. Aceitar um quadro quando o cabeçalho for válido **e** o seguinte estiver na posição esperada, com versão e layer compatíveis. No último quadro, aceitar se terminar exatamente no fim da região.
5. Se o cabeçalho falhar, abrir uma **lacuna** e procurar a próxima sequência confirmada. Exigir 3 quadros coerentes para retomar, ou menos se a região acabar antes.
6. Registrar toda lacuna com início, tamanho, amostra inicial e conteúdo reconhecido, se houver.
7. Um ID3v2 no meio do áudio é estrutura própria, não lacuna. É também indício de concatenação.
8. Quadro incompleto no fim é registrado como truncado, com bytes esperados e presentes.

### 5.2 Verificações

| Código | Fato relatado | Severidade |
|---|---|---|
| `MP3_PARAM_CHANGE` | Mudou versão, layer, taxa ou número de canais, com posição | alta |
| `MP3_GAP` | Bytes não reconhecidos entre quadros | alta |
| `MP3_TRUNCATED` | Último quadro incompleto | média |
| `MP3_XING_COUNT` | Total declarado ≠ total encontrado | média |
| `MP3_XING_BYTES` | Bytes declarados ≠ encontrados | média |
| `MP3_XING_MIDSTREAM` | Outro cabeçalho Xing/Info/VBRI no meio | alta |
| `MP3_ID3_MIDSTREAM` | Tag no meio do áudio | alta |
| `MP3_CRC_FRAME` | CRC do quadro não confere, quando existe | média |
| `MP3_RESERVOIR` | `main_data_begin` aponta para mais dados do que os quadros anteriores oferecem | média |
| `MP3_BITRATE_VARIES` | Há mais de um bitrate | informativa |

**Regras de interpretação:**

- Bitrate variável **não é suspeito** por si. A ausência de cabeçalho VBR também ocorre em arquivos legítimos.
- Alternar Stereo e Joint Stereo é normal. Só a mudança no **número de canais** é relevante.
- `MP3_RESERVOIR` é experimental até ser validado com um conjunto de casos conhecidos e **não altera a conclusão**.

### 5.3 Duração

- Somar as amostras de cada quadro ÷ taxa daquele quadro.
- Amostras: Layer I = 384; Layer II = 1.152; Layer III = 1.152 em MPEG-1 e 576 em MPEG-2/2.5.
- Excluir o quadro Xing/Info/VBRI.
- Com atraso e preenchimento LAME válidos, informar também a duração ajustada.
- Mostrar as duas com nome próprio: **duração estrutural** e **duração ajustada**.

### 5.4 Tags

- Guardar uma **lista ordenada**, com ID, posição, tamanho, flags, conteúdo e repetição.
- Tratar as quatro codificações de texto. Em UTF-16, o terminador são dois bytes zero alinhados.
- Aplicar ID3v2.2, 2.3 e 2.4 conforme suas diferenças de tamanho e flags.
- Conteúdo não decodificável permanece como bytes, com motivo.
- O laço de frames cobre o último frame da tag, inclusive corpo vazio e frames ID3v2.2 curtos.

---

## 6. Comportamento exigido — Ogg/Opus

### 6.1 Leitura de páginas

1. Distinguir quatro resultados: página válida, página inválida, página truncada e fim do arquivo.
2. Conferir o CRC de toda página: polinômio `0x04C11DB7`, valor inicial 0, sem reflexão, sem XOR final, com o campo de CRC zerado no cálculo. Não usar `zlib.crc32`.
3. Se não houver `OggS` na posição esperada, registrar a lacuna e procurar a próxima página cujo CRC confira. Se só houver candidata com CRC ruim, usá-la com ressalva.
4. Ao terminar, a soma das regiões precisa ser igual ao tamanho do arquivo.

CRC do algoritmo, só para o CRC em si:

- entrada vazia = `0x00000000`
- `"123456789"` = `0x89A1897F`

A prova principal é conferir todas as páginas de um arquivo gerado pelo libopus.

### 6.2 Pacotes

1. Remontar pacotes pela tabela de segmentos. Segmento de 255 bytes continua; menor que 255 termina.
2. Unir pacotes que atravessam páginas, guardando **todos os intervalos de bytes** de cada um.
3. Ler o TOC do primeiro byte de cada **pacote de áudio**.
4. Calcular quadros por pacote, inclusive no código 3, e duração (máximo de 120 ms).
5. Ler `OpusHead` e `OpusTags` do pacote remontado, qualquer que seja o número de páginas.

### 6.3 Verificações

| Código | Fato relatado | Severidade |
|---|---|---|
| `OGG_CRC` | CRC calculado ≠ gravado, com ambos os valores | alta |
| `OGG_GAP` | Bytes entre páginas não reconhecidos | alta |
| `OGG_TRAILING` | Bytes após a última página | alta |
| `OGG_TRUNCATED` | Página incompleta | média |
| `OGG_SEQ` | Quebra na numeração de páginas | alta |
| `OGG_SERIAL` | Novo fluxo lógico (**um** achado por mudança) | alta |
| `OGG_CONT_FLAG` | Flag de continuação não condiz com os segmentos | média |
| `OPUS_GRANULE_BACK` | Granule recua, desconsiderando −1 | alta |
| `OPUS_GRANULE_DELTA` | Avanço do granule ≠ duração dos pacotes | média |
| `OPUS_NO_EOS` | Fluxo sem marca de fim | informativa |
| `OPUS_MODE_CHANGE` | Mudança de modo ou largura de banda | informativa |

**Regras de interpretação:**

- `OPUS_MODE_CHANGE` é estatística, não alerta.
- `OPUS_NO_EOS` ocorre em gravação interrompida.
- `OPUS_GRANULE_DELTA` deve tratar à parte a primeira página de áudio, a última (o corte final é permitido) e descontinuidades legítimas.
- CRC correto **não** prova autenticidade.

### 6.4 Correção da tabela

Substituir `get_bandwidth()` pela tabela da seção 3.4 e testar os 32 códigos um a um.

---

## 7. Atribuição de origem

O parser associa características a plataformas. **Nenhum valor isolado sustenta confiança "ALTA"**.

Exigências:

1. Trocar "é assinatura de" por **"compatível com"**.
2. Avaliar o conjunto: vendor, tags, serial, pre-skip, taxa, padrão de páginas e TOC.
3. Listar o que é favorável **e o que é contrário**.
4. Manter as assinaturas em arquivo versionado (`reference_data/container_signatures/opus.yaml`), com versão do aplicativo, sistema, data de coleta, número de amostras e responsável.
5. Assinatura sem amostra documentada recebe a marca **"não validada"** e não eleva a confiança.
6. Níveis: `insuficiente`, `compatível`, `fortemente compatível`. Não usar porcentagem sem estudo que a sustente.

**Depende do perito:** reunir as amostras que originaram as assinaturas atuais.

`TU-AUD-003` deixa de exigir "confiança Alta" e passa a usar os níveis desta seção.

---

## 8. Contrato de saída

Os campos atuais continuam, para não quebrar tela nem testes. São acrescentados:

```json
{
  "schema_version": 2,
  "parser_version": "2.0.0",
  "file_size": 55753,
  "coverage": {
    "scanned_bytes": 55753,
    "recognized_bytes": 51553,
    "unrecognized_bytes": 4200,
    "complete": true,
    "stop_reason": null
  },
  "regions": [
    {"start": 0, "length": 51553, "kind": "ogg_pages", "status": "recognized"},
    {"start": 51553, "length": 4200, "kind": "trailing", "status": "unrecognized"}
  ],
  "findings_v2": [
    {
      "code": "OGG_TRAILING",
      "severity": "high",
      "nature": "fact",
      "ranges": [[51553, 4200]],
      "message": "4.200 bytes não reconhecidos após a última página Ogg",
      "possible_causes": ["dados anexados", "cópia de setor", "formato proprietário"],
      "validated": true
    }
  ]
}
```

| Campo | Regra |
|---|---|
| `coverage.complete` | `true` só se **todo** byte foi examinado, reconhecido ou não |
| `regions` | Ordenadas, sem sobreposição e sem buraco; a soma é o tamanho do arquivo |
| `nature` | `fact`, `interpretation` ou `hypothesis` |
| `findings`, `errors`, `warnings` | Mantidos como texto, derivados de `findings_v2` |
| `frame_count` | Passa a ser o total real; muda de valor, não de nome |
| `frames_sample`, `pages_sample` | Continuam como amostra, com `sample_of` indicando o total |

**Relatório em texto:** sem data de execução e sem caminho absoluto. Sem `filepath` no resumo JSON.

**Frases permitidas na conclusão:**

- Cobertura completa, sem achado: *"Todos os bytes foram examinados. Nenhuma das verificações listadas encontrou inconsistência. Isso não exclui edição prévia."*
- Cobertura parcial: *"Análise parcial: N% do arquivo examinado. Não é possível concluir sobre o restante."*

### 8.1 ISOBMFF e JPEG até o hash

- `isom_tree.json` continua lista na raiz. A tela depende disso.
- Criar `isom_structure_report.json` com `schema_version`, `parser_version`, `tree`, `coverage`, `regions` e `findings_v2`. Ele passa a ser o artefato primário do `isomedia_parser`.
- Não inserir regiões desconhecidas como nós no grafo ISOBMFF nem como marcadores JPEG. `isom_similarity.py` e `jpeg_structure_compare.py` usam essas estruturas.
- Teste de regressão: a similaridade MP4 e a comparação JPEG dos arquivos íntegros devem ser idênticas antes e depois.
- JPEG: incluir cobertura e achados no `metadata_report.json`.
- Retirar o `file_path` absoluto de `build_metadata`; manter `file_name`.

---

## 9. Regras de negócio

- **RN-PAR-01:** nenhum parser limita a leitura sem declarar `coverage.complete = false` e o motivo.
- **RN-PAR-02:** a soma de `regions` é igual ao tamanho do arquivo.
- **RN-PAR-03:** a palavra "consistente" só aparece com cobertura completa.
- **RN-PAR-04:** erro de leitura e fim do arquivo são resultados distintos.
- **RN-PAR-05:** nenhum bloco `except` descarta erro sem registrar achado.
- **RN-PAR-06:** todo achado tem código, severidade, natureza e intervalo de bytes, quando aplicável.
- **RN-PAR-07:** elementos repetidos são preservados na ordem original.
- **RN-PAR-08:** mesma entrada e mesma versão produzem o mesmo hash canônico.
- **RN-PAR-09:** atribuição de origem usa "compatível com" e cita a base de referência.
- **RN-PAR-10:** verificação sem validação aparece como experimental e não muda a conclusão.
- **RN-PAR-11:** o arquivo de evidência é aberto somente para leitura.
- **RN-PAR-12:** o parser aceita qualquer sequência de bytes sem travar, dentro dos limites da seção 10.

---

## 10. Limites e robustez

| Item | Requisito |
|---|---|
| Memória | Uso limitado por arquivo de qualquer tamanho; meta ≤ 300 MB |
| Tempo | Meta: MP3 de 500 MB em até 60 s. Medir antes de fixar |
| Limite do sistema | Tarefa de CPU é encerrada em 600 s; cancelamento e progresso são obrigatórios |
| Progresso | `pop_progress_callback` / `report_progress`; chave `_on_progress`; relatar por volume ou tempo |
| Cancelamento | Cooperativo no meio da varredura; `JobCancelled` não pode ser engolido por `except:` |
| Ressincronização | Busca por bloco (`find`), não byte a byte em Python |
| Entrada hostil | Tamanhos validados antes de alocar; limite de tags, páginas e profundidade |
| Lacunas numerosas | Guardar todas de forma agregada; detalhar as 10.000 primeiras e informar o total |
| JPEG | Leitura por blocos ou mmap |

O upload aceita hoje 500 MB. A ampliação para 5 GB não faz parte desta spec.

---

## 11. Versões do parser

Resultados antigos permanecem como estão. Um job antigo reproduzido na versão nova terá hash diferente. A tela deve dizer **"versão do parser diferente"**, e não apenas "não reproduzido".

---

## 12. Testes

### 12.1 Arquivos de teste

Criar `tests/fixtures/audio/generate_container_fixtures.py`, que gera os arquivos e um `golden.json`. Versionar também os arquivos. Os testes usam os arquivos versionados e nunca os regeneram.

O leitor independente (`tests/fixtures/audio/independent_container_reader.py`) não pode importar nem copiar código dos parsers.

Números da spec original valem para FFmpeg 6.1.1. Ao gerar com outra versão, recalcular o gabarito com o leitor independente. `golden.json` registra a versão do FFmpeg e o SHA-256 de cada arquivo.

### 12.2 Testes unitários

- **TU-PAR-001:** [RN-PAR-02] soma das regiões = tamanho, em todos os arquivos.
- **TU-PAR-002:** [MP3-01 a 04] os quatro MP3 geram resultados diferentes entre si.
- **TU-PAR-003:** [MP3-06] duração correta em MPEG-1, 2 e 2.5.
- **TU-PAR-004:** [MP3-07 a 09, MP3-21] tags repetidas e `COMM` nas quatro codificações; último frame ID3.
- **TU-PAR-005:** [OPUS-05] os 32 códigos de configuração.
- **TU-PAR-006:** [OPUS-04, 06, 07] `a.opus` e `cont.opus` sem falso alerta.
- **TU-PAR-007:** [OPUS-03] inverter um byte em cada campo da página gera `OGG_CRC`.
- **TU-PAR-008:** [OPUS-10] `OpusTags` maior que uma página.
- **TU-PAR-009:** [OPUS-12] dois fluxos encadeados geram um único `OGG_SERIAL`.
- **TU-PAR-010:** [RN-PAR-08] duas execuções, em horários e pastas diferentes, com o mesmo hash.
- **TU-PAR-011:** [BMFF-01 a 03, JPEG-01 e 02] casos da seção 3.5.
- **TU-PAR-012:** [RN-PAR-12] entradas aleatórias e mutações: não travar, não estourar limite.
- **TU-PAR-013:** [RN-PAR-03] a palavra "consistente" não aparece em análise parcial.
- **TU-PAR-014:** CRC do algoritmo Ogg (vazio e `"123456789"`) e CRC de todas as páginas de `a.opus`.
- **TU-PAR-015:** cancelamento no meio da varredura de MP3 e Opus.
- **TU-PAR-016:** similaridade MP4 e comparação JPEG de arquivos íntegros idênticas antes e depois.

### 12.3 Verificação cruzada

Comparar com ffprobe em um conjunto de arquivos legítimos: quadros, pacotes, duração e parâmetros. Divergência não significa erro automático, mas precisa de explicação escrita.

### 12.4 Conjunto real de validação

Reunir gravações **não sigilosas e de origem conhecida**. **Meta: zero** alertas altos em arquivos legítimos. Sem amostras reais, esta seção permanece **pendência** e não se declara cumprida.

---

## 13. Plano de ação

| Fase | Entrega | Condição para avançar |
|---|---|---|
| **0. Rede de proteção** | Spec já gravada; arquivos de teste, gabarito e testes xfail | Cada defeito T tem teste que falha com `--runxfail`; suíte padrão verde por causa do xfail |
| **1. Emergencial** | OPUS-05, OPUS-06, OPUS-07; textos de conclusão (MP3-02, OPUS-08); MP3-18, MP3-19, MP3-20 | Nenhum relatório afirma o que não verificou; leitura parcial não diz "consistente" |
| **2. Opus completo** | OPUS-01 a 04 e 09 a 13; progresso e cancelamento no parser Opus | Todos os `*.opus` com o resultado esperado |
| **3A. MP3 estrutura** | MP3-01 a 06, 11 a 13 e 17; progresso e cancelamento no parser MP3 | Quadros, lacunas, truncamento, duração e Xing |
| **3B. MP3 tags** | MP3-07 a 10 e MP3-21 | Tags ID3 e último frame |
| **4. MP4 e JPEG** | BMFF-01 a 03; JPEG-01 a 03; artefato com hash | Casos da seção 3.5; similaridade íntegra inalterada |
| **5. Tela e contrato** | Cobertura visível, achados estruturados, aviso de versão | Tela antiga continua funcionando |
| **6. Refinamentos** | Itens P2 e base de assinaturas documentada | 12.4 permanece pendência sem amostras reais |

A fase 1 pode ser liberada sozinha: enquanto a leitura completa não chega, o relatório de MP3 já passa a dizer *"análise parcial: primeiros 100 quadros"*.

Cada fase retira as marcas xfail dos defeitos que corrigiu. No fim, nenhum xfail desta spec pode restar, exceto pendência declarada.

### Arquivos afetados

- `forensics/audio/mp3_parser.py`, `opus_parser.py`, `container_parser_jobs.py`, `audio_probe.py`
- `forensics/video/isom_parser.py`
- `core/metadata/jpeg_markers.py`, `jpeg_structure_dump.py`, `jpeg_structure.py`, `extractor.py`, `video_extractor.py`
- `core/plugins/mp3_parser_plugin.py`, `opus_parser_plugin.py`, `isomedia_parser_plugin.py`, `metadata_plugin.py`
- `core/job_artifacts.py`, `core/reproducibility.py`
- `src/frontend/src/pages/AudioContainerParserAnalysis.tsx` e telas de ISOBMFF/JPEG/metadata
- `docs/specs/modules/07-module-audio.md`, `tests/specs/test-module-audio.md`

> **Regra 8:** a mudança de resultado é **intencional**. Critério: igual ao anterior onde ele estava certo, e igual ao gabarito onde estava errado. Aprovação expressa registrada neste mandato.

---

## 14. Critérios de aceite

1. Todos os defeitos P0 e P1 têm teste que falhava antes e passa depois.
2. Os nove arquivos da seção 12.1 produzem o resultado esperado do gabarito recalculado.
3. A soma das regiões fecha em 100% dos testes.
4. A seção 12.4 só se declara cumprida com o conjunto real; sem amostras, fica pendente.
5. O hash canônico é igual em duas execuções da mesma versão.
6. A tela atual abre resultados antigos e novos.
7. Nenhum xfail desta spec resta, salvo pendência declarada.

## 15. Riscos

| Risco | Mitigação |
|---|---|
| Mais achados podem ser lidos como mais fraudes | Separar fato de hipótese e listar causas legítimas |
| Falso sincronismo em MP3 danificado | Confirmação por vários quadros e teste com mutações |
| Mudança de valores quebrar consumidores | Campos antigos mantidos; `schema_version` |
| Assinaturas de plataforma mudarem com o aplicativo | Base versionada; marca "não validada" |
| Similaridade MP4/JPEG mudar por região extra no grafo | Regiões e achados à parte; teste de regressão |

## 16. Decisões do perito já tomadas neste ciclo

1. Mudança de resultado aprovada no recorte da seção 0.
2. Assinaturas permanecem "não validadas" até haver amostras documentadas.
3. MP4 e JPEG entram neste ciclo.

## 17. Referências

- RFC 3533 — formato Ogg
- RFC 6716 — codec Opus (TOC e configurações)
- RFC 7845 — Opus em Ogg
- ISO/IEC 11172-3 e 13818-3 — áudio MPEG
- ID3v2.2, 2.3 e 2.4 — especificações do ID3
- ISO/IEC 14496-12 — ISOBMFF
- ITU-T T.81 — JPEG
