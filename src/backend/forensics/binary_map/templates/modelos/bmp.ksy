meta:
  id: bmp
  title: BMP, imagem do Windows
  file-extension: bmp
  endian: le
doc: |
  Modelo simplificado, para copiar e adaptar. Descreve os campos, mas não faz as
  conferências do leitor automático deste formato (CRC, índice, cortes e sobras).

seq:
  - id: assinatura
    contents: BM
  - id: tamanho_arquivo
    type: u4
  - id: reservado
    size: 4
  - id: posicao_pixels
    type: u4
  - id: tamanho_cabecalho
    type: u4
  - id: cabecalho
    type: cabecalho_info
    size: tamanho_cabecalho - 4

instances:
  pixels:
    pos: posicao_pixels
    size-eos: true

types:
  cabecalho_info:
    -webide-representation: '{largura} x {altura}, {bits_por_pixel} bits'
    seq:
      - id: largura
        type: s4
      - id: altura
        type: s4
        doc: Negativa quando a imagem é gravada de cima para baixo.
      - id: planos
        type: u2
      - id: bits_por_pixel
        type: u2
      - id: compressao
        type: u4
        enum: compressao
      - id: tamanho_imagem
        type: u4
      - id: pixels_por_metro_x
        type: s4
      - id: pixels_por_metro_y
        type: s4
      - id: cores_usadas
        type: u4
      - id: cores_importantes
        type: u4

enums:
  compressao:
    0: nenhuma
    1: rle8
    2: rle4
    3: mascaras
    4: jpeg
    5: png
