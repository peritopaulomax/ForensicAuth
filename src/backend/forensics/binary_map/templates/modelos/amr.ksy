meta:
  id: amr
  title: AMR, áudio de voz de celular
  file-extension: amr
doc: |
  Modelo simplificado, para copiar e adaptar. Descreve os campos, mas não faz as
  conferências do leitor automático deste formato (CRC, índice, cortes e sobras).

seq:
  - id: assinatura
    contents: ["#!AMR", 0x0a]
  - id: quadros
    type: quadro
    repeat: eos
    doc: Cada quadro dura 20 ms.

types:
  quadro:
    -webide-representation: '{modo}'
    seq:
      - id: continua
        type: b1
      - id: modo
        type: b4
        enum: modo
      - id: boa_qualidade
        type: b1
      - id: reservado
        type: b2
      - id: dados
        size: tamanhos[modo.to_i]
        if: tamanhos[modo.to_i] > 0
    instances:
      tamanhos:
        value: '[12, 13, 15, 17, 19, 20, 26, 31, 5, 6, 5, 5, 0, 0, 0, 0]'

enums:
  modo:
    0: kbps_4_75
    1: kbps_5_15
    2: kbps_5_90
    3: kbps_6_70
    4: kbps_7_40
    5: kbps_7_95
    6: kbps_10_2
    7: kbps_12_2
    8: silencio
    15: sem_dados
