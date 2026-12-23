"""Leitores de PNG, BMP e JBIG2."""

from __future__ import annotations

import struct
import zlib

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource


def read_png(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "png", "PNG", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="PNG")
    builder.add(root, "signature", "Assinatura", "bytes", [[0, 8]], spec_ref="PNG")
    offset = 8
    saw_iend = False
    while offset + 12 <= src.size:
        length = struct.unpack(">I", src.read(offset, 4))[0]
        ctype = src.read(offset + 4, 4)
        total = 12 + length
        if offset + total > src.size:
            builder.finding("GEN_SIZE", "high", "Chunk PNG truncado", [[offset, src.size - offset]])
            builder.coverage.paint(offset, src.size - offset, "invalid")
            return
        data = src.read(offset + 8, length)
        crc_stored = struct.unpack(">I", src.read(offset + 8 + length, 4))[0]
        crc_calc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        status = "field" if crc_calc == crc_stored else "invalid"
        name = ctype.decode("latin-1", "replace")
        node = builder.add(root, name, name, "chunk", [[offset, total]], value=length, status=status, spec_ref="PNG")
        builder.add(node, "crc", "CRC", "u32be", [[offset + 8 + length, 4]], value=crc_stored, status=status)
        if crc_calc != crc_stored:
            builder.finding("GEN_CHECKSUM", "high", f"CRC do chunk {name} não confere", [[offset + 8 + length, 4]])
        if ctype == b"IDAT":
            builder.coverage.paint(offset + 8, length, "opaque")
        offset += total
        if ctype == b"IEND":
            saw_iend = True
            break
    if offset < src.size:
        builder.coverage.paint(offset, src.size - offset, "unknown")
        builder.finding("GEN_TRAILING" if saw_iend else "GEN_UNKNOWN", "medium", f"{src.size - offset} bytes após a estrutura PNG", [[offset, src.size - offset]])


def read_bmp(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "bmp", "BMP", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="BMP")
    if src.size < 54:
        builder.finding("GEN_SIZE", "high", "BMP menor que o cabeçalho", [[0, src.size]])
        return
    header = src.read(0, 54)
    pixel_off = struct.unpack_from("<I", header, 10)[0]
    dib = struct.unpack_from("<I", header, 14)[0]
    builder.add(root, "file_header", "Cabeçalho", "struct", [[0, 14]], spec_ref="BMP")
    builder.add(root, "dib", "DIB", "struct", [[14, min(dib, src.size - 14)]], value=dib, spec_ref="BMP")
    if pixel_off > 14 + dib and pixel_off <= src.size:
        builder.add(root, "gap", "Espaço até os pixels", "bytes", [[14 + dib, pixel_off - (14 + dib)]], status="padding", spec_ref="BMP")
    if pixel_off < src.size:
        builder.add(root, "pixels", "Pixels", "bytes", [[pixel_off, src.size - pixel_off]], status="opaque", spec_ref="BMP")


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
