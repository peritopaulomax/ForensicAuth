# Template novo. Mude as linhas e clique em "Salvar e aplicar": os campos aparecem na árvore e nos bytes.
# Cada campo começa onde o anterior termina.
meta:
  id: meu_template
  endian: le              # ordem dos bytes: le (Intel) ou be (rede, JPEG, PNG)
  -fa-start: 0x0          # posição onde a leitura começa
seq:
  - id: assinatura        # nome que você quiser, sem espaço nem acento
    size: 4               # 4 bytes, sem interpretar
  - id: numero
    type: u4              # inteiro de 4 bytes; há u1, u2, u4, u8, s1 a s8 (com sinal), f4 e f8
  - id: pares
    type: par             # tipo criado por você, descrito abaixo
    repeat: expr
    repeat-expr: 2        # quantas vezes
types:
  par:
    seq:
      - id: primeiro
        type: u1
      - id: segundo
        type: u1
