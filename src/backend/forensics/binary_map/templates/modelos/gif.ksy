meta:
  id: gif
  title: GIF
  file-extension: gif
  endian: le
  encoding: ASCII
doc: |
  Modelo simplificado, para copiar e adaptar. Descreve os campos, mas não faz as
  conferências do leitor automático deste formato (CRC, índice, cortes e sobras).

seq:
  - id: assinatura
    contents: GIF
  - id: versao
    type: str
    size: 3
  - id: tela
    type: tela
  - id: cores
    size: 3 * (2 << tela.tamanho_tabela)
    if: tela.tem_tabela
  - id: blocos
    type: bloco
    repeat: until
    repeat-until: _.tipo == tipo_bloco::fim or _io.eof

types:
  tela:
    -webide-representation: '{largura} x {altura}'
    seq:
      - id: largura
        type: u2
      - id: altura
        type: u2
      - id: tem_tabela
        type: b1
      - id: bits_por_cor
        type: b3
      - id: ordenada
        type: b1
      - id: tamanho_tabela
        type: b3
      - id: cor_de_fundo
        type: u1
      - id: proporcao
        type: u1

  bloco:
    -webide-representation: '{tipo}'
    seq:
      - id: tipo
        type: u1
        enum: tipo_bloco
      - id: conteudo
        type:
          switch-on: tipo
          cases:
            'tipo_bloco::extensao': extensao
            'tipo_bloco::imagem': imagem

  extensao:
    -webide-representation: '{rotulo}'
    seq:
      - id: rotulo
        type: u1
        enum: tipo_extensao
      - id: partes
        type: parte
        repeat: until
        repeat-until: _.tamanho == 0

  imagem:
    -webide-representation: '{largura} x {altura}'
    seq:
      - id: esquerda
        type: u2
      - id: topo
        type: u2
      - id: largura
        type: u2
      - id: altura
        type: u2
      - id: tem_tabela
        type: b1
      - id: entrelacada
        type: b1
      - id: ordenada
        type: b1
      - id: reservado
        type: b2
      - id: tamanho_tabela
        type: b3
      - id: cores
        size: 3 * (2 << tamanho_tabela)
        if: tem_tabela
      - id: bits_lzw
        type: u1
      - id: partes
        type: parte
        repeat: until
        repeat-until: _.tamanho == 0

  parte:
    seq:
      - id: tamanho
        type: u1
      - id: dados
        size: tamanho
        if: tamanho > 0

enums:
  tipo_bloco:
    0x21: extensao
    0x2c: imagem
    0x3b: fim
  tipo_extensao:
    0x01: texto
    0xf9: controle
    0xfe: comentario
    0xff: aplicacao
