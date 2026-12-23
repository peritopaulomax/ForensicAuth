meta:
  id: elf
  title: ELF, executável e biblioteca do Linux e do Android
  file-extension:
    - elf
    - so
    - o

doc: |
  Modelo para copiar e adaptar.

seq:
  - id: magic
    contents: [0x7f, "ELF"]
  - id: bits
    type: u1
    enum: classe_bits # 1 = 32-bit, 2 = 64-bit
  - id: endianness
    type: u1
    enum: tipo_endian # 1 = Little-Endian, 2 = Big-Endian
  - id: versao_cabecalho
    type: u1
  - id: abi
    type: u1
    enum: os_abi
  - id: versao_abi
    type: u1
  - id: padding
    size: 7
  - id: cabecalho
    type: cabecalho_principal

types:
  cabecalho_principal:
    meta:
      # Define o endianness para todo o restante da árvore com base no byte lido anteriormente
      endian:
        switch-on: _root.endianness
        cases:
          'tipo_endian::le': le
          'tipo_endian::be': be
    seq:
      - id: tipo_arquivo
        type: u2
        enum: tipo_elf
      - id: arquitetura
        type: u2
        enum: maquina
      - id: versao
        type: u4
      # Campos que mudam de tamanho (4 ou 8 bytes) dependendo se o binário é 32 ou 64 bits
      - id: entry_point
        type:
          switch-on: _root.bits
          cases:
            'classe_bits::b32': u4
            'classe_bits::b64': u8
      - id: program_header_offset
        type:
          switch-on: _root.bits
          cases:
            'classe_bits::b32': u4
            'classe_bits::b64': u8
      - id: section_header_offset
        type:
          switch-on: _root.bits
          cases:
            'classe_bits::b32': u4
            'classe_bits::b64': u8
      - id: flags
        type: u4
      - id: tamanho_cabecalho
        type: u2
      - id: tamanho_entrada_ph
        type: u2
      - id: qtd_entradas_ph
        type: u2
      - id: tamanho_entrada_sh
        type: u2
      - id: qtd_entradas_sh
        type: u2
      - id: indice_shstrtab
        type: u2

    # 'instances' executam saltos (seeks) para posições arbitrárias do arquivo
    instances:
      program_headers:
        pos: program_header_offset
        type: program_header
        size: tamanho_entrada_ph
        repeat: expr
        repeat-expr: qtd_entradas_ph
        if: program_header_offset != 0

      section_headers:
        pos: section_header_offset
        type: section_header
        size: tamanho_entrada_sh
        repeat: expr
        repeat-expr: qtd_entradas_sh
        if: section_header_offset != 0

      # Localiza a seção especial que guarda os nomes de todas as outras seções
      secao_strings_nomes:
        value: section_headers[indice_shstrtab]
        if: indice_shstrtab != 0 and indice_shstrtab < qtd_entradas_sh

    # Ficam dentro do cabeçalho para herdar dele a ordem dos bytes (little ou big-endian)
    types:
      # --- Tabela de Segmentos (Para execução em memória) ---
      program_header:
        -webide-representation: '{tipo}'
        seq:
          - id: tipo
            type: u4
            enum: ph_tipo
          - id: flags_64
            type: u4
            if: _root.bits == classe_bits::b64
          - id: offset
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: vaddr
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: paddr
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: tamanho_no_arquivo
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: tamanho_na_memoria
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: flags_32
            type: u4
            if: _root.bits == classe_bits::b32
          - id: alinhamento
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
        instances:
          # Carrega os bytes brutos do segmento sob demanda (lazy loading)
          dados_segmento:
            io: _root._io
            pos: offset
            size: tamanho_no_arquivo
            if: tamanho_no_arquivo > 0

      # --- Tabela de Seções (Para linking e depuração) ---
      section_header:
        -webide-representation: '{nome} · {tipo}'
        seq:
          - id: offset_nome
            type: u4
          - id: tipo
            type: u4
            enum: sh_tipo
          - id: flags
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: endereco_virtual
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: offset_arquivo
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: tamanho
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: link
            type: u4
          - id: info
            type: u4
          - id: alinhamento_endereco
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
          - id: tamanho_entidade
            type:
              switch-on: _root.bits
              cases:
                'classe_bits::b32': u4
                'classe_bits::b64': u8
        instances:
          # Salta para a seção '.shstrtab' + 'offset_nome' para resolver o nome real da seção
          nome:
            io: _root._io
            pos: _parent.secao_strings_nomes.offset_arquivo + offset_nome
            type: strz
            encoding: ASCII
            if: _parent.indice_shstrtab != 0

          # Lê o conteúdo da seção, fazendo parse especializado se for uma Tabela de Símbolos
          conteudo:
            io: _root._io
            pos: offset_arquivo
            size: tamanho
            if: tipo != sh_tipo::nobits and tamanho > 0
            type:
              switch-on: tipo
              cases:
                'sh_tipo::symtab': tabela_simbolos
                'sh_tipo::dynsym': tabela_simbolos

      # --- Sub-estrutura: Tabela de Símbolos (.symtab / .dynsym) ---
      tabela_simbolos:
        seq:
          - id: entradas
            type: entrada_simbolo
            repeat: eos

      entrada_simbolo:
        seq:
          - id: offset_nome
            type: u4
          - id: valor_32
            type: u4
            if: _root.bits == classe_bits::b32
          - id: tamanho_32
            type: u4
            if: _root.bits == classe_bits::b32
          - id: info
            type: u1
          - id: outro
            type: u1
          - id: indice_secao
            type: u2
          - id: valor_64
            type: u8
            if: _root.bits == classe_bits::b64
          - id: tamanho_64
            type: u8
            if: _root.bits == classe_bits::b64
        instances:
          bind:
            value: "info >> 4"
          tipo_simbolo:
            value: "info & 0xf"

enums:
  classe_bits:
    1: b32
    2: b64
  tipo_endian:
    1: le
    2: be
  os_abi:
    0: system_v
    1: hp_ux
    2: netbsd
    3: linux
    6: solaris
    9: freebsd
  tipo_elf:
    0: none
    1: relocatable
    2: executable
    3: shared_object
    4: core
  maquina:
    0x03: x86
    0x08: mips
    0x28: arm
    0x3e: x86_64
    0xb7: aarch64
    0xf3: risc_v
  ph_tipo:
    0: null_type
    1: load
    2: dynamic
    3: interp
    4: note
    6: phdr
    7: tls
  sh_tipo:
    0: null_type
    1: progbits
    2: symtab
    3: strtab
    4: rela
    5: hash
    6: dynamic
    7: note
    8: nobits
    9: rel
    11: dynsym
