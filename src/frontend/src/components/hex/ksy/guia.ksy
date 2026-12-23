meta:
  id: exemplo
  endian: le
seq:
  # Assinatura: se os bytes forem outros, a leitura para e avisa.
  - id: assinatura
    contents: DEMO

  # Tamanho que está escrito no próprio arquivo.
  - id: tamanho_nome
    type: u1
  - id: nome
    type: str
    size: tamanho_nome
    encoding: UTF-8

  # Posição de outra parte do arquivo; veja "instances".
  - id: posicao_indice
    type: u4

  # Repetir até uma condição. Para ir até o fim do arquivo, use só: repeat: eos
  - id: blocos
    type: bloco
    repeat: until
    repeat-until: _.tipo == tipos::fim

# Ler em outra posição, fora da sequência.
instances:
  total_no_indice:
    pos: posicao_indice
    type: u2

types:
  bloco:
    seq:
      - id: tipo
        type: u1
        enum: tipos
      - id: tamanho
        type: u2

      # Ler de um jeito ou de outro, conforme o tipo.
      - id: conteudo
        size: tamanho
        type:
          switch-on: tipo
          cases:
            tipos::texto: bloco_texto
            tipos::medida: bloco_medida

      # Campo que só existe em alguns casos.
      - id: conferencia
        type: u4
        if: tipo == tipos::medida
  bloco_texto:
    seq:
      - id: texto
        type: str
        size-eos: true
        encoding: UTF-8
  bloco_medida:
    seq:
      - id: largura
        type: u2
      - id: altura
        type: u2

# Nome para cada valor numérico.
enums:
  tipos:
    0: fim
    1: texto
    2: medida
