meta:
  id: png
  title: PNG
  file-extension: png
  endian: be
  encoding: ASCII
doc: |
  Modelo simplificado, para copiar e adaptar. Descreve os campos, mas não faz as
  conferências do leitor automático deste formato (CRC, índice, cortes e sobras).

seq:
  - id: assinatura
    contents: [0x89, 'PNG', 0x0d, 0x0a, 0x1a, 0x0a]
  - id: blocos
    type: bloco
    repeat: until
    repeat-until: _.tipo == "IEND" or _io.eof

types:
  bloco:
    -webide-representation: '{tipo}'
    seq:
      - id: tamanho
        type: u4
      - id: tipo
        type: str
        size: 4
      - id: conteudo
        size: tamanho
        type:
          switch-on: tipo
          cases:
            '"IHDR"': cabecalho
            '"pHYs"': resolucao
            '"tIME"': data
            '"tEXt"': texto
      - id: crc
        size: 4

  cabecalho:
    -webide-representation: '{largura} x {altura}, {bits} bits, {cor}'
    seq:
      - id: largura
        type: u4
      - id: altura
        type: u4
      - id: bits
        type: u1
      - id: cor
        type: u1
        enum: tipo_cor
      - id: compressao
        type: u1
      - id: filtro
        type: u1
      - id: entrelacamento
        type: u1

  resolucao:
    seq:
      - id: horizontal
        type: u4
      - id: vertical
        type: u4
      - id: unidade
        type: u1

  data:
    -webide-representation: '{dia}/{mes}/{ano} {hora}:{minuto}:{segundo}'
    seq:
      - id: ano
        type: u2
      - id: mes
        type: u1
      - id: dia
        type: u1
      - id: hora
        type: u1
      - id: minuto
        type: u1
      - id: segundo
        type: u1

  texto:
    -webide-representation: '{chave} = {valor}'
    seq:
      - id: chave
        type: strz
        encoding: ISO-8859-1
      - id: valor
        type: str
        size-eos: true
        encoding: ISO-8859-1

enums:
  tipo_cor:
    0: cinza
    2: rgb
    3: paleta
    4: cinza_com_transparencia
    6: rgb_com_transparencia
