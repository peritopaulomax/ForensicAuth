# 09-module-pdf.md - Modulo de Analise Forense de PDF

## Responsabilidade Unica

Implementar adaptadores forenses para analise estrutural de documentos PDF, deteccao de manipulacoes e geracao de overlays visuais, encapsulando PyMuPDF, pdfminer e tokenizadores customizados sob a interface `ForensicPlugin`.

## Tecnicas Implementadas

| Nome | Motor / pipeline | Biblioteca Sensivel | Usa GPU |
|------|------------------|---------------------|---------|
| `pdf_structure_metrics` / `pdf_structure_similarity` | Metricas e grafo estrutural | pypdf + pdfminer.six + networkx | Nao |
| `pdf_font_color_overlay` | Overlay por fonte/cor/tamanho/TouchUp | PyMuPDF + pikepdf (recurso/TouchUp) | Nao |
| `pdf_forensic_extract` | Extracao forense incremental (incl. deteccao TouchUp no scanner) | PyMuPDF + pypdf + pyHanko | Nao |

`pdf_forensic_extract` extrai imagens embutidas, metadados (/Info + XMP), versoes incrementais (`%%EOF`) e assinaturas digitais via motor **pdfsig_forense** (PAdES/CAdES, enfase ICP-Brasil): digest/ByteRange, cadeia matematica (inclusive orfaos), DSS/VRI/LCR/OCSP, carimbos TSA, revisoes incrementais, nivel PAdES e relatório Markdown humanizado. Artefatos: `signatures_report.txt` (relatório), `signatures.json`, PEMs em `signatures/certs/`. Ancora recomendada: raiz oficial do ITI em `models/icpbrasil/` ou `PDF_SIG_TRUST_ANCHORS`; sem isso usa raiz do arquivo e marca circularidade. Nao substitui `validar.iti.gov.br`.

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
- **Jobs**: Executado via Celery task
- **Custody**: Registra inicio/fim de cada analise

## Fluxo Interno (Exemplo: extracao forense + TouchUp no scanner)

1. Worker Celery chama o plugin ativo (ex.: `pdf_forensic_extract`).
2. O motor `pdf_forensic_scanner` abre o PDF e percorre content streams.
3. Quando aplicavel, o interpretador detecta marked content `TouchUp_TextEdit`,
   refina geometria e registra regioes no relatorio da extracao.
4. Artefatos e metricas voltam pelo contrato `ForensicPlugin` (sem plugin
   dedicado `pdf_touchup` na superficie atual).

## Regras de Negocio Especificas

- **RN-PDF-01**: O tokenizador customizado de content streams NAO pode ser substituido por parser generico que nao expoe operadores PDF individuais.
- **RN-PDF-02**: O overlay de fontes deve usar blend mode `Multiply` e opacidade configuravel (default 0.3).
- **RN-PDF-03**: A deteccao de TouchUp_TextEdit deve incluir agrupamento por baseline para areas extensas de texto editado.
- **RN-PDF-04**: O relatorio forense deve incluir coordenadas em user space e texto extraido de cada regiao detectada.

## Tratamento de Erros

| Cenario | Comportamento |
|---------|---------------|
| PDF corrompido ou protegido por senha | Retorna `success=false`, log do erro |
| Content stream malformado | Loga warning, continua processamento da pagina |
| Fonte sem metrics disponiveis | Usa estimativa de largura (0.5 * font_size) |
| Sem TouchUp_TextEdit encontrado | Retorna `success=true`, metrics={touchup_count: 0} |

## Dados de Entrada/Saida

- Entrada: arquivo PDF, parametros JSON
- Saida: JSON com metrics + artefatos (PDF, TXT, JSON, PNG)
- Artefatos sao salvos em disco e seus paths retornados no dict
