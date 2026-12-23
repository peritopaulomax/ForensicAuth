meta:
  id: wav
  title: WAV, áudio RIFF
  file-extension: wav
  endian: le
  encoding: ASCII
doc: |
  Modelo simplificado, para copiar e adaptar. Descreve os campos, mas não faz as
  conferências do leitor automático deste formato (CRC, índice, cortes e sobras).

seq:
  - id: riff
    contents: RIFF
  - id: tamanho
    type: u4
  - id: tipo
    contents: WAVE
  - id: blocos
    type: bloco
    repeat: eos

types:
  bloco:
    -webide-representation: '{identificador}'
    seq:
      - id: identificador
        type: str
        size: 4
      - id: tamanho
        type: u4
      - id: conteudo
        size: tamanho
        type:
          switch-on: identificador
          cases:
            '"fmt "': formato
            '"fact"': fact
      - id: alinhamento
        size: tamanho % 2
        if: not _io.eof

  formato:
    -webide-representation: '{codigo}, {canais} canal(is), {taxa} Hz'
    seq:
      - id: codigo
        type: u2
        enum: codigo_formato
      - id: canais
        type: u2
      - id: taxa
        type: u4
      - id: bytes_por_segundo
        type: u4
      - id: bytes_por_bloco
        type: u2
      - id: bits_por_amostra
        type: u2

  fact:
    seq:
      - id: amostras
        type: u4

enums:
  codigo_formato:
    1: pcm
    2: adpcm_microsoft
    3: ponto_flutuante
    6: a_law
    7: mu_law
    17: adpcm_ima
    85: mp3
    65534: extensivel
