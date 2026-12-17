# 09-module-pdf.md - Modulo de Analise Forense de PDF

## Responsabilidade Unica

Implementar adaptadores forenses para analise estrutural de documentos PDF, deteccao de manipulacoes, overlays visuais e inspecao interativa de estrutura (Inspetor PDF), encapsulando PyMuPDF, pdfminer, pikepdf e tokenizadores customizados sob a interface `ForensicPlugin` (com API on-demand para o inspetor).

## Tecnicas Implementadas

| Nome | Motor / pipeline | Biblioteca Sensivel | Usa GPU |
|------|------------------|---------------------|---------|
| `pdf_structure_metrics` / `pdf_structure_similarity` | Metricas e grafo estrutural | pypdf + pdfminer.six + networkx | Nao |
| `pdf_font_color_overlay` | Overlay por fonte/cor/tamanho/TouchUp | PyMuPDF + pikepdf (recurso/TouchUp) | Nao |
| `pdf_forensic_extract` | Extracao forense incremental (incl. deteccao TouchUp no scanner) | PyMuPDF + pypdf + pyHanko | Nao |
| `pdf_inspector` | Inspetor estrutural interativo (arvore, XREF gravada/interpretada, objeto, forense) | pikepdf + Pillow + pyHanko (overview) + PyMuPDF (visual) | Nao |

`pdf_forensic_extract` extrai imagens embutidas, metadados (/Info + XMP), versoes incrementais (`%%EOF`) e assinaturas digitais via motor **pdfsig_forense** (PAdES/CAdES, enfase ICP-Brasil): digest/ByteRange, cadeia matematica (inclusive orfaos), DSS/VRI/LCR/OCSP, carimbos TSA, revisoes incrementais, nivel PAdES e relatório Markdown humanizado. Artefatos: `signatures_report.txt` (relatório), `signatures.json`, PEMs em `signatures/certs/`. Ancora recomendada: raiz oficial do ITI em `models/icpbrasil/` ou `PDF_SIG_TRUST_ANCHORS`; sem isso usa raiz do arquivo e marca circularidade. Nao substitui `validar.iti.gov.br`.

### `pdf_inspector` (Inspetor PDF)

Port do motor REA (`Projeto-REA/linux/pdf_inspector`), adequado ao FA.

**Arquitetura hibrida (B):**

1. **Job Celery** gera bootstrap + relatorio JSON no `result_dir`.
2. **API on-demand** autenticada le a evidencia no disco (sessao/cache de `Document`) para objeto, HEX, busca, analises forenses e exports.

**Fronteiras (nao duplicar superficie):**

| Capacidade | Inspetor | Outra tecnica FA |
|------------|----------|------------------|
| Browser estrutural / XREF gravada | Sim | — |
| Extracao / exportacao de imagens (incl. JBIG2 etc.) | Preview de miniatura apenas | `pdf_forensic_extract` |
| Assinaturas | Overview leve (ByteRange + validacao offline) | `pdfsig_forense` via extract |
| Overlay TouchUp/fonte | Nao | `pdf_font_color_overlay` |
| Grafo topológico PyVis | Nao | `pdf_structure_metrics` |
| Persistencia de exports (objeto, stream, revisao, relatorio) | Promover a derivado | Aba Derivados (download/copiar) |

**Artefatos do job:**

| Arquivo | Conteudo |
|---------|----------|
| `inspector_bootstrap.json` | summary, security, tree, hierarchy, warnings, recovered, stored, xref |
| `inspector_report.json` | Relatorio forense agregado (`forensics.report`) |
| `exports/*` (on-demand) | Materializacoes pontuais antes de promover a derivado |

**API on-demand (prefixo `/api/v1/pdf-inspector`):**

- Bootstrap relido / status da sessao por `evidence_id` (+ job opcional)
- `object/{num}/{gen}` (vista JSON); preview de imagem via `object/.../image` e `inline/.../image` (somente leitura na UI)
- `xref`, `search`, `page/{i}`, `page/{i}/paint-flow` (+ `.png`), `page/{i}/hidden` (+ `.png?mode=overlay|reconstruct`), `hex`, `inline/{i}`
- `analysis/{key}` (`identity`, `map`, `timeline`, `signatures`, `inventory`, `visual`)
- `diff/{a}/{b}` (objetos, tecnico), `diff/{a}/{b}/visual?mode=pixel|object`
  (pixel = raster; object = objetos alterados→paginas→raster/overlay),
  `diff/{a}/{b}/page/{i}?side=before|after|diff|overlay` (PNG)
- `entry/{section}/{slot}`
- Comparacao entre PDFs distintos: `pdf_structure_similarity` (nao no Inspetor)
- `POST .../materialize` — grava bytes no `result_dir` do job (`exports/` ou artefato estatico) e devolve `artifact_filename` + hashes para `POST /evidences/derivatives`
  (inclui `revision_page_diff` / `revision_page_trio` / `revision_page_overlay`
  e `paint_flow_json` / `paint_flow_png` para fluxo de desenho por pagina;
  `hidden_json` / `hidden_overlay_png` / `hidden_reconstruct_png` para conteudo oculto)

**UI:** card hub `pdf-inspetor`; layout 3 paineis 1:1 com o REA; pele estilo ForensicAuth (`TechniquePageShell`). A arvore do painel esquerdo navega por teclado com foco no painel: setas cima/baixo percorrem nos visiveis; direita expande ou entra no filho; esquerda recolhe ou sobe ao pai.
Sem download direto, sem clipboard, sem ZIP/salvar imagem no Inspetor — persistencia so via derivados; imagens via Extração forense.

**Limites:** arquivo ate 80 MB; hex page 4 KiB; texto truncado conforme motor; JBIG2 e formatos especiais de imagem na extracao forense (nao no Inspetor).

## Interfaces Publicas

```python
class PDFStructureAdapter(ForensicPlugin):
    name = "pdf_structure"
    supported_types = ["pdf"]
    
    def validate_parameters(self, params: dict) -> tuple[bool, str]:
        # Sem parametros obrigatorios
        return True, ""
        
    def analyze(self, evidence_path: str, parameters: dict) -> dict:
        # 1. Parseia arvore de objetos indiretos do PDF
        # 2. Constroi grafo dirigido (trailer, dicionarios, streams, referencias)
        # 3. Calcula similaridade de Jaccard e kernel Weisfeiler-Lehman se houver PDFs de referencia
        # 4. Gera visualizacao do grafo (Graphviz ou PyVis)
        # Retorna: success, artifacts=[graph.json, similarity_matrix.png, report.txt], metrics={object_count, xref_count}
        pass
```

```python
class PDFFontOverlayAdapter(ForensicPlugin):
    name = "pdf_font_color_overlay"
    supported_types = ["pdf"]
    
    def validate_parameters(self, params: dict) -> tuple[bool, str]:
        # mode: font|size; key_mode: family|subset|resource|object|class
        # by_subset mantido por compatibilidade quando key_mode ausente
        return True, ""
        
    def analyze(self, evidence_path: str, parameters: dict) -> dict:
        # Familia/subset: PyMuPDF get_text(dict) (+ glyph match no subset)
        # Recurso/objeto/classe: instrumentacao RGB (pikepdf) + get_texttrace()
        # Artefatos: font_overlay.pdf, font_legend.txt; CSV nos modos recurso*
        pass
```

```python
class PDFInspectorAdapter(ForensicPlugin):
    name = "pdf_inspector"
    supported_types = ["pdf"]

    def validate_parameters(self, params: dict) -> tuple[bool, str]:
        # password opcional (PDF criptografado)
        return True, ""

    def analyze(self, evidence_path: str, parameters: dict) -> dict:
        # Abre via pikepdf Document; grava inspector_bootstrap.json + inspector_report.json
        # Analises pesadas sob demanda via API (nao bloqueiam o job alem do bootstrap)
        pass
```

### Modos de chave (overlay por fonte)

| Modo | Chave | Quando usar |
|------|-------|-------------|
| `family` | Nome de familia do span | Visao geral por familia logica |
| `subset` | `/BaseFont` completo (com tag) | Distinguir subsets embutidos |
| `resource` | `escopo:nome` do `Tf` | Separar edicoes com o **mesmo** BaseFont (ex.: TT0 vs C2_8) |
| `object` | `obj N G` do dicionario | Ver aliases / objetos distintos |
| `classe` | Regex sobre nome do recurso | Agrupar padroes (ex. Acrobat `C<n>_<n>`) |
| `size` | Tamanho do span (pt) | Heatmap por tamanho de fonte |
| `touchup` | Marcador `/TouchUp_TextEdit` | Destacar bloco/segmento editado no Acrobat |

## Dependencias de Outros Modulos

- **Core**: `ForensicPlugin` interface
- **Jobs**: Executado via Celery task (bootstrap do inspetor)
- **Custody**: Registra inicio/fim de cada analise
- **API auth / case_access**: Endpoints on-demand do inspetor

## Fluxo Interno (Exemplo: extracao forense + TouchUp no scanner)

1. Worker Celery chama o plugin ativo (ex.: `pdf_forensic_extract`).
2. O motor `pdf_forensic_scanner` abre o PDF e percorre content streams.
3. Quando aplicavel, o interpretador detecta marked content `TouchUp_TextEdit`,
   refina geometria e registra regioes no relatorio da extracao.
4. Artefatos e metricas voltam pelo contrato `ForensicPlugin` (sem plugin
   dedicado `pdf_touchup` na superficie atual).

## Fluxo Interno (Inspetor PDF)

1. UI submete job `pdf_inspector` (evidencia do caso, senha opcional).
2. Worker abre `Document`, grava bootstrap + report, fecha.
3. UI carrega bootstrap do artefato do job.
4. Navegacao (objeto/HEX/forense) chama `/api/v1/pdf-inspector/...` com ACL do caso;
   API reabre/cacheia `Document` na evidencia (somente leitura).

## Regras de Negocio Especificas

- **RN-PDF-01**: O tokenizador customizado de content streams NAO pode ser substituido por parser generico que nao expoe operadores PDF individuais.
- **RN-PDF-02**: O overlay de fontes deve usar blend mode `Multiply` e opacidade configuravel (default 0.3).
- **RN-PDF-03**: A deteccao de TouchUp_TextEdit deve incluir agrupamento por baseline para areas extensas de texto editado.
- **RN-PDF-04**: O relatorio forense deve incluir coordenadas em user space e texto extraido de cada regiao detectada.
- **RN-PDF-05**: O Inspetor NAO altera bytes da evidencia; exports interessantes sao materializados no job e promovidos a derivados (sem download solto na UI do Inspetor).
- **RN-PDF-06**: Assinaturas no Inspetor sao overview; validacao ICP-Brasil profunda permanece em `pdf_forensic_extract` / pdfsig_forense.
- **RN-PDF-07**: Flag `recovered` e avisos de interpretacao devem ser visiveis quando a abertura usou reconstrucao qpdf.
- **RN-PDF-08**: A UI do Inspetor nao oferece Copiar, download de arquivo nem exportacao em massa de imagens/ZIP; preview de miniatura e permitido. Exportar/copiar arquivo ocorre na aba Derivados.
- **RN-PDF-08b**: Excecao: imagem **inline** (`BI`/`ID`/`EI`) pode ser promovida a derivado PNG (reconstrucao interpretada) e/ou `.bin` bruto — o extract tipicamente nao as inventaria como `/XObject /Image`.
- **RN-PDF-09**: Inventario e exportacao de imagens-objeto embutidas (incluindo formatos que o extract ainda nao cubra, ex. JBIG2) pertencem a `pdf_forensic_extract`, nao ao Inspetor.
- **RN-PDF-10**: `materialize` exige `job_id` do job `pdf_inspector` concluido da mesma evidencia; senha nao entra em `effective_parameters` do derivado.
- **RN-PDF-11**: Comparar revisoes prioriza diferenca **visual** de paginas (PyMuPDF); so lista paginas com delta raster acima do limiar (ou presentes em um so lado). Diff de objetos permanece painel tecnico.
- **RN-PDF-12**: Paginas da comparacao visual podem ser ampliadas (zoom/pan) e promovidas a derivados: mascara `revision_page_diff`, trio horizontal `revision_page_trio` (Rₐ|Rᵦ|diff) ou overlay de bboxes `revision_page_overlay`.
- **RN-PDF-13**: Modo `object` reutiliza o diff logico (N G), mapeia objetos a /Page (fecho Contents/Resources/Annots) e gera imagens so nessas paginas; `side=overlay` mistura bboxes tipados (annot/imagem/form) com regioes do Δ pixel quando Contents/Page nao tem geometria local (nao e diff de operadores); objetos sem pagina ficam em `unmapped_objects`.
- **RN-PDF-14**: O inspetor expoe **fluxo de desenho** por pagina (`paint-flow`): segmentacao mecanica do content stream na ordem de paint (texto/imagem/Form/TouchUp/desenho), tabela + overlay PNG numerado + texto estruturado; visoes `layers` (padrao, sintese tipo Tabela 5), `grouped` e `raw`; rotulos sugeridos sao heuristicas editaveis pelo perito, distintos do overlay de fontes (`pdf_font_color_overlay`) e do overlay de revisoes.
- **RN-PDF-15**: O inspetor expoe **conteudo oculto** por pagina (`hidden`): texto/imagem que existe e nao aparece no raster (Tr 3, opacidade, fora da area visivel, cor proxima do fundo, cobertura, imagem sem colocacao); tabela + overlay numerado + reconstrucao forcada PNG. A reconstrucao pinta cada glifo na origem e no corpo originais, preservando espacos. Imagem so listada em recurso compartilhado e pintada noutra pagina nao e oculto da pagina atual; imagem de recurso sem colocacao em nenhuma pagina permanece indicio. Indicio, nao prova de adulteracao; Tr 3 de OCR e uso legitimo comum. Distinto do fluxo de desenho e de Indicios visuais (documento inteiro).
- **RN-PDF-16**: Com foco no painel esquerdo, a arvore do Inspetor navega por teclado: setas cima/baixo selecionam o no visivel seguinte/anterior; direita expande o no fechado ou entra no primeiro filho; esquerda recolhe o no aberto ou sobe ao pai. As setas nao atuam fora desse painel.

## Tratamento de Erros

| Cenario | Comportamento |
|---------|---------------|
| PDF corrompido ou protegido por senha | Retorna `success=false`, log do erro |
| Content stream malformado | Loga warning, continua processamento da pagina |
| Fonte sem metrics disponiveis | Usa estimativa de largura (0.5 * font_size) |
| Sem TouchUp_TextEdit encontrado | Retorna `success=true`, metrics={touchup_count: 0} |
| PDF > 80 MB no Inspetor | Recusa abertura com erro claro |
| Sessao on-demand sem ACL do caso | HTTP 403/404 via `case_access` |

## Dados de Entrada/Saida

- Entrada: arquivo PDF, parametros JSON
- Saida: JSON com metrics + artefatos (PDF, TXT, JSON, PNG)
- Artefatos sao salvos em disco e seus paths retornados no dict
