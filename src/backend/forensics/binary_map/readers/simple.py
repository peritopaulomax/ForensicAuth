"""Leitor de JBIG2 e de arquivo sem formato conhecido."""

from __future__ import annotations

import struct

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource


def read_jbig2(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "jbig2", "JBIG2", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="ITU-T T.88")
    offset = 0
    if src.read(0, 8) == b"\x97JB2\r\n\x1a\n":
        builder.add(root, "signature", "Assinatura", "bytes", [[0, 8]], spec_ref="ITU-T T.88")
        offset = 8
        if src.size > 8:
            flags = src.read(8, 1)[0]
            builder.add(root, "flags", "Flags", "u8", [[8, 1]], value=flags, spec_ref="ITU-T T.88")
            offset = 9
            if (flags & 0x02) == 0 and src.size >= 13:
                pages = struct.unpack(">I", src.read(9, 4))[0]
                builder.add(root, "pages", "Páginas", "u32be", [[9, 4]], value=pages, spec_ref="ITU-T T.88")
                offset = 13
    # segmentos: número 4, flags 1, depois tamanho conforme organização
    guard = 0
    while offset + 11 <= src.size and guard < 100000:
        guard += 1
        number = struct.unpack(">I", src.read(offset, 4))[0]
        flags = src.read(offset + 4, 1)[0]
        page_assoc_len = 4 if flags & 0x40 else 1
        header = 4 + 1 + page_assoc_len + 4
        if offset + header > src.size:
            break
        data_len = struct.unpack(">I", src.read(offset + header - 4, 4))[0]
        total = header + data_len
        if data_len > src.size or offset + total > src.size:
            builder.finding("GEN_SIZE", "medium", "Segmento JBIG2 truncado", [[offset, src.size - offset]])
            builder.coverage.paint(offset, src.size - offset, "invalid")
            return
        builder.add(root, f"seg_{number}", f"Segmento {number}", "segment", [[offset, total]], value=number, spec_ref="ITU-T T.88")
        offset += total
    if offset < src.size:
        builder.coverage.paint(offset, src.size - offset, "unknown")
        builder.finding("GEN_UNKNOWN", "low", "JBIG2 lido só na estrutura; o conteúdo não é decodificado", [[offset, src.size - offset]])


def read_unknown(src: ByteSource, builder: MapBuilder) -> None:
    builder.add(None, "unknown", "Não identificado", "bytes", [[0, src.size]], status="unknown", spec_ref="")
