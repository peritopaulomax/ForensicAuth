meta:
  id: jpeg
  title: JPEG
  file-extension:
    - jpg
    - jpeg
  endian: be
doc: |
  Modelo simplificado, para copiar e adaptar. Descreve os campos, mas não faz as
  conferências do leitor automático deste formato (CRC, índice, cortes e sobras).

seq:
  - id: segmentos
    type: segmento
    repeat: eos

types:
  segmento:
    -webide-representation: '{marcador}'
    seq:
      - id: magic
        contents: [0xff]
      - id: marcador
        type: u1
        enum: tipo_marcador
      - id: tamanho
        type: u2
        doc: Conta os 2 bytes do próprio campo.
        if: tem_tamanho
      - id: dados
        size: tamanho - 2
        if: tem_tamanho
        type:
          switch-on: marcador
          cases:
            'tipo_marcador::app0': segmento_app0
            'tipo_marcador::sof0': segmento_sof
            'tipo_marcador::sof2': segmento_sof
      - id: dados_imagem
        size-eos: true
        if: marcador == tipo_marcador::sos
        doc: |
          Vai até o fim do arquivo. Não dá para parar no primeiro FF: dentro da imagem
          comprimida, todo byte FF é gravado como FF 00, e há marcas FF D0 a FF D7.
    instances:
      tem_tamanho:
        value: marcador != tipo_marcador::soi and marcador != tipo_marcador::eoi

  segmento_app0:
    seq:
      - id: identificador
        type: strz
        encoding: ASCII
      - id: versao_maior
        type: u1
      - id: versao_menor
        type: u1
      - id: unidades_densidade
        type: u1
      - id: densidade_x
        type: u2
      - id: densidade_y
        type: u2
      - id: miniatura_x
        type: u1
      - id: miniatura_y
        type: u1

  segmento_sof:
    -webide-representation: '{largura} x {altura}'
    seq:
      - id: precisao_bits
        type: u1
      - id: altura
        type: u2
      - id: largura
        type: u2
      - id: num_componentes
        type: u1
      - id: componentes
        type: componente
        repeat: expr
        repeat-expr: num_componentes

  componente:
    seq:
      - id: identificador
        type: u1
      - id: amostragem_horizontal
        type: b4
      - id: amostragem_vertical
        type: b4
      - id: tabela_quantizacao
        type: u1

enums:
  tipo_marcador:
    0xc0: sof0
    0xc2: sof2
    0xc4: dht
    0xd8: soi
    0xd9: eoi
    0xda: sos
    0xdb: dqt
    0xdd: dri
    0xe0: app0
    0xe1: app1
    0xe2: app2
    0xed: app13
    0xee: app14
    0xfe: com
