"""Leitores de PNG, TIFF, BMP, AAC, TS, JP2, JBIG2, PDF, ZIP, XML e JSON."""

from __future__ import annotations

import json
import struct
import zlib
from xml.parsers import expat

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


def read_tiff(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "tiff", "TIFF", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="TIFF 6.0")
    head = src.read(0, 8)
    endian = "<" if head.startswith(b"II") else ">"
    builder.add(root, "header", "Cabeçalho", "struct", [[0, 8]], spec_ref="TIFF 6.0")
    ifd = struct.unpack(endian + "I", head[4:8])[0]
    seen = set()
    while ifd and ifd not in seen and ifd + 2 <= src.size:
        seen.add(ifd)
        count = struct.unpack(endian + "H", src.read(ifd, 2))[0]
        table_len = 2 + count * 12 + 4
        if ifd + table_len > src.size:
            builder.finding("GEN_SIZE", "high", "IFD truncado", [[ifd, src.size - ifd]])
            break
        node = builder.add(root, f"ifd_{ifd}", f"IFD em {ifd}", "ifd", [[ifd, table_len]], value=count, spec_ref="TIFF 6.0")
        for i in range(min(count, 512)):
            entry = ifd + 2 + i * 12
            tag = struct.unpack(endian + "H", src.read(entry, 2))[0]
            builder.add(node, f"tag_{tag}", f"Tag {tag}", "ifd_entry", [[entry, 12]], value=tag, spec_ref="TIFF 6.0")
        next_ifd = struct.unpack(endian + "I", src.read(ifd + 2 + count * 12, 4))[0]
        ifd = next_ifd
    # valores fora das tabelas permanecem unknown até nova pintura; pixels não são localizados aqui
    regions_unknown_ok = True
    del regions_unknown_ok


def read_aac(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "aac", "AAC ADTS", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="ADTS")
    offset = 0
    count = 0
    start = 0
    while offset + 7 <= src.size:
        hdr = src.read(offset, 7)
        if hdr[0] != 0xFF or (hdr[1] & 0xF6) != 0xF0:
            break
        length = ((hdr[3] & 0x03) << 11) | (hdr[4] << 3) | ((hdr[5] >> 5) & 0x07)
        if length < 7 or offset + length > src.size:
            builder.finding("GEN_SIZE", "medium", "Quadro ADTS truncado", [[offset, src.size - offset]])
            break
        if count == 0:
            start = offset
        builder.coverage.paint(offset, 7, "field")
        builder.coverage.paint(offset + 7, length - 7, "opaque")
        count += 1
        offset += length
    if count:
        node = builder.add(root, "frames", f"Quadros ({count})", "series", [[start, offset - start]], value=count, status="opaque", paint=False)
        builder.add_series(node, "adts", start, 0, count, 0, "opaque")
    if offset < src.size:
        builder.coverage.paint(offset, src.size - offset, "unknown")
        builder.finding("GEN_TRAILING", "medium", f"{src.size - offset} bytes após o AAC", [[offset, src.size - offset]])


def read_mpegts(src: ByteSource, builder: MapBuilder) -> None:
    packet = 188
    if src.size >= 192 and src.read(0, 1) != b"\x47" and src.read(4, 1) == b"\x47":
        packet = 192
    root = builder.add(None, "mpegts", "MPEG-TS", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="ISO/IEC 13818-1")
    count = src.size // packet
    if count:
        builder.coverage.paint(0, count * packet, "opaque")
        node = builder.add(root, "packets", f"Pacotes ({count})", "series", [[0, count * packet]], value=count, status="opaque", paint=False)
        builder.add_series(node, "ts", 0, packet, count, packet, "opaque")
        # PAT no primeiro pacote, se PID 0
        head = src.read(0, 4 if packet == 188 else 8)
        base = 0 if packet == 188 else 4
        if len(head) >= base + 3:
            pid = ((head[base + 1] & 0x1F) << 8) | head[base + 2]
            if pid == 0:
                builder.coverage.paint(0, packet, "field")
                builder.add(node, "pat", "PAT", "packet", [[0, packet]], spec_ref="ISO/IEC 13818-1")
    rest = src.size - count * packet
    if rest:
        builder.coverage.paint(count * packet, rest, "unknown")
        builder.finding("GEN_TRAILING", "medium", f"{rest} bytes após o último pacote TS", [[count * packet, rest]])


def read_jp2(src: ByteSource, builder: MapBuilder) -> None:
    if src.read(0, 2) == b"\xff\x4f":
        root = builder.add(None, "j2k", "Codestream JPEG 2000", "container", [[0, src.size]], status="opaque", spec_ref="ITU-T T.800")
        builder.coverage.paint(0, src.size, "opaque")
        del root
        return
    root = builder.add(None, "jp2", "JP2", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="ITU-T T.800")
    offset = 0
    while offset + 8 <= src.size:
        length = struct.unpack(">I", src.read(offset, 4))[0]
        kind = src.read(offset + 4, 4)
        if length == 0:
            length = src.size - offset
        if length < 8 or offset + length > src.size:
            builder.finding("GEN_SIZE", "high", "Caixa JP2 inválida", [[offset, src.size - offset]])
            break
        name = kind.decode("latin-1", "replace")
        status = "opaque" if kind == b"jp2c" else "field"
        builder.add(root, name, name, "box", [[offset, length]], status=status, spec_ref="ITU-T T.800")
        offset += length
    if offset < src.size:
        builder.coverage.paint(offset, src.size - offset, "unknown")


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


def read_pdf(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "pdf", "PDF", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="ISO 32000")
    data_head = src.read(0, min(src.size, 1024 * 1024))
    # varredura por blocos para achar objetos e EOF, sem carregar arquivo grande inteiro
    offset = 0
    carry = b""
    objects = []
    eof_at = None
    while offset < src.size:
        chunk = src.read(offset, 1024 * 1024)
        buf = carry + chunk
        base = offset - len(carry)
        start = 0
        while True:
            pos = buf.find(b" obj", start)
            if pos < 0:
                break
            # recua até o início da linha
            line = buf.rfind(b"\n", 0, pos)
            obj_at = base + (0 if line < 0 else line + 1)
            objects.append(obj_at)
            start = pos + 4
        eof = buf.rfind(b"%%EOF")
        if eof >= 0:
            eof_at = base + eof
        carry = buf[-8:]
        offset += len(chunk)
    del data_head
    for i, obj_at in enumerate(objects[:5000]):
        builder.add(root, f"obj_{i}", f"Objeto em {obj_at}", "pdf_object", [[obj_at, 1]], status="field", spec_ref="ISO 32000", paint=False)
        builder.coverage.paint(obj_at, 1, "field")
    if eof_at is not None:
        builder.add(root, "eof", "%%EOF", "marker", [[eof_at, 5]], spec_ref="ISO 32000")
        end = eof_at + 5
        if end < src.size and src.read(end, min(2, src.size - end)).strip() == b"":
            # espaço após EOF comum; só marca se houver byte não branco
            tail = src.read(end, src.size - end)
            if tail.strip(b"\r\n \t"):
                builder.coverage.paint(end, src.size - end, "unknown")
                builder.finding("GEN_TRAILING", "medium", "Dados após %%EOF", [[end, src.size - end]])
    if not objects:
        builder.finding("GEN_UNKNOWN", "medium", "Nenhum objeto PDF localizado na varredura", [[0, src.size]])


def read_zip(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "zip", "ZIP", "container", [[0, src.size]], paint=False, status="opaque", spec_ref="PKWARE APPNOTE")
    offset = 0
    locals_found = []
    while offset + 30 <= src.size:
        sig = src.read(offset, 4)
        if sig == b"PK\x03\x04":
            head = src.read(offset, 30)
            name_len = struct.unpack_from("<H", head, 26)[0]
            extra_len = struct.unpack_from("<H", head, 28)[0]
            comp = struct.unpack_from("<I", head, 18)[0]
            total = 30 + name_len + extra_len + comp
            if offset + total > src.size:
                builder.finding("GEN_SIZE", "high", "Entrada ZIP truncada", [[offset, src.size - offset]])
                break
            name = src.read(offset + 30, name_len).decode("utf-8", "replace")
            node = builder.add(root, f"local_{len(locals_found)}", name or "entrada", "zip_local", [[offset, 30 + name_len + extra_len]], spec_ref="APPNOTE")
            builder.coverage.paint(offset + 30 + name_len + extra_len, comp, "opaque")
            locals_found.append(name)
            offset += total
            del node
            continue
        if sig in (b"PK\x01\x02", b"PK\x05\x06", b"PK\x06\x06", b"PK\x06\x07"):
            break
        builder.coverage.paint(offset, 1, "unreferenced")
        offset += 1
    # diretório central e EOCD
    while offset + 4 <= src.size:
        sig = src.read(offset, 4)
        if sig == b"PK\x01\x02" and offset + 46 <= src.size:
            head = src.read(offset, 46)
            name_len, extra_len, comment_len = struct.unpack_from("<HHH", head, 28)
            total = 46 + name_len + extra_len + comment_len
            if offset + total > src.size:
                break
            builder.add(root, f"central_{offset}", "Diretório central", "zip_central", [[offset, total]], spec_ref="APPNOTE")
            offset += total
            continue
        if sig == b"PK\x05\x06" and offset + 22 <= src.size:
            comment = struct.unpack("<H", src.read(offset + 20, 2))[0]
            total = min(src.size - offset, 22 + comment)
            builder.add(root, "eocd", "EOCD", "zip_eocd", [[offset, total]], spec_ref="APPNOTE")
            offset += total
            break
        builder.coverage.paint(offset, 1, "unknown")
        offset += 1
    if offset < src.size:
        builder.coverage.paint(offset, src.size - offset, "unknown")


def read_xml(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "xml", "XML", "document", [[0, src.size]], paint=False, spec_ref="XML")
    if src.size > 32 * 1024 * 1024:
        builder.partial = True
        builder.stop_reason = "XML acima de 32 MB não é expandido em nós"
        builder.coverage.paint(0, src.size, "opaque")
        return
    data = src.read(0, src.size)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        builder.finding("GEN_UNKNOWN", "medium", "XML com DOCTYPE ou ENTITY; entidades externas não são resolvidas", [[0, min(64, src.size)]])
    parser = expat.ParserCreate()
    parser.StartElementHandler = lambda name, attrs: None
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        builder.finding("GEN_SIZE", "medium", f"XML malformado: {exc}", [[0, src.size]])
        builder.coverage.paint(0, src.size, "invalid")
        return
    # posições por varredura de tags
    offset = 0
    count = 0
    while count < 5000:
        start = data.find(b"<", offset)
        if start < 0:
            break
        end = data.find(b">", start)
        if end < 0:
            builder.coverage.paint(start, src.size - start, "invalid")
            break
        builder.add(root, f"tag_{count}", "Marcação", "xml_tag", [[start, end - start + 1]], spec_ref="XML")
        offset = end + 1
        count += 1
    if offset < src.size:
        builder.coverage.paint(offset, src.size - offset, "opaque")


def read_json(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "json", "JSON", "document", [[0, src.size]], paint=False, spec_ref="RFC 8259")
    if src.size > 32 * 1024 * 1024:
        builder.partial = True
        builder.stop_reason = "JSON acima de 32 MB"
        builder.coverage.paint(0, src.size, "opaque")
        return
    data = src.read(0, src.size)
    try:
        text = data.decode("utf-8")
        json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        builder.finding("GEN_SIZE", "medium", f"JSON inválido: {exc}", [[0, src.size]])
        builder.coverage.paint(0, src.size, "invalid")
        return
    builder.add(root, "value", "Valor raiz", "json", [[0, src.size]], status="field", spec_ref="RFC 8259")
    # chaves repetidas
    if text.count("{") and _duplicate_keys(text):
        builder.finding("GEN_OVERLAP", "low", "Objeto JSON com chave repetida", [[0, src.size]], nature="interpretation")


def _duplicate_keys(text: str) -> bool:
    def hook(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            hook.found = True
        return dict(pairs)

    hook.found = False
    json.loads(text, object_pairs_hook=hook)
    return bool(hook.found)


def read_unknown(src: ByteSource, builder: MapBuilder) -> None:
    builder.add(None, "unknown", "Não identificado", "bytes", [[0, src.size]], status="unknown", spec_ref="")
