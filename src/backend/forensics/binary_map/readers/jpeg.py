"""Leitor JPEG: segmentos com campos de valor, Exif por entrada e dados comprimidos."""

from __future__ import annotations

import struct

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.fmt import num
from forensics.binary_map.source import ByteSource

T81 = "ITU-T T.81, anexo B"
JFIF = "JFIF 1.02"
EXIF = "CIPA DC-008 (Exif 2.3)"
TIFF = "TIFF 6.0, seção 2"
IFD_ENTRY_LIMIT = 1000
EXIF_VALUE_LIMIT = 200

_NAMES = {
    0xC0: "SOF0", 0xC1: "SOF1", 0xC2: "SOF2", 0xC3: "SOF3", 0xC5: "SOF5", 0xC6: "SOF6", 0xC7: "SOF7",
    0xC9: "SOF9", 0xCA: "SOF10", 0xCB: "SOF11", 0xCD: "SOF13", 0xCE: "SOF14", 0xCF: "SOF15",
    0xC4: "DHT", 0xCC: "DAC", 0xDA: "SOS", 0xDB: "DQT", 0xDC: "DNL", 0xDD: "DRI", 0xDE: "DHP", 0xDF: "EXP",
    0xFE: "COM",
}
_STANDALONE = {0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7}
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
_SOF_HELP = {
    0xC0: "Baseline", 0xC1: "Sequencial estendido", 0xC2: "Progressivo", 0xC3: "Sem perdas",
}
_TAGS = {
    0x010F: "Fabricante", 0x0110: "Modelo", 0x0112: "Orientação", 0x011A: "Resolução X", 0x011B: "Resolução Y",
    0x0128: "Unidade de resolução", 0x0131: "Software", 0x0132: "Data e hora", 0x013B: "Artista",
    0x0213: "Posicionamento YCbCr", 0x8298: "Direitos", 0x8769: "Ponteiro Exif", 0x8825: "Ponteiro GPS",
    0x0201: "Início da miniatura", 0x0202: "Tamanho da miniatura", 0x0103: "Compressão",
    0x829A: "Tempo de exposição", 0x829D: "Número F", 0x8822: "Programa de exposição", 0x8827: "ISO",
    0x9000: "Versão Exif", 0x9003: "Data original", 0x9004: "Data de digitalização", 0x9010: "Fuso horário",
    0x9011: "Fuso original", 0x9012: "Fuso de digitalização", 0x9101: "Configuração de componentes",
    0x9201: "Velocidade do obturador", 0x9202: "Abertura", 0x9204: "Compensação de exposição",
    0x9207: "Modo de medição", 0x9209: "Flash", 0x920A: "Distância focal", 0x927C: "MakerNote",
    0x9286: "Comentário do usuário", 0x9290: "Subsegundo", 0x9291: "Subsegundo original",
    0x9292: "Subsegundo de digitalização", 0xA000: "Versão FlashPix", 0xA001: "Espaço de cor",
    0xA002: "Largura em pixels", 0xA003: "Altura em pixels", 0xA005: "Ponteiro de interoperabilidade",
    0xA402: "Modo de exposição", 0xA403: "Balanço de branco", 0xA405: "Distância focal 35 mm",
    0xA406: "Tipo de cena", 0xA420: "Identificador único", 0xA431: "Número de série do corpo",
    0xA432: "Lente", 0xA433: "Fabricante da lente", 0xA434: "Modelo da lente",
    0x0000: "Versão GPS", 0x0001: "Referência de latitude", 0x0002: "Latitude", 0x0003: "Referência de longitude",
    0x0004: "Longitude", 0x0005: "Referência de altitude", 0x0006: "Altitude", 0x0007: "Hora GPS",
    0x001D: "Data GPS",
}
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_POINTERS = {0x8769: "Exif", 0x8825: "GPS", 0xA005: "Interoperabilidade"}


def read_jpeg(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "arquivo", "Arquivo", "container", [[0, src.size]],
                       display=f"{num(src.size)} bytes · JPEG", status="opaque", category="page",
                       spec_ref=T81, paint=False)
    if src.read(0, 2) != b"\xff\xd8":
        node = builder.add(root, "sem_soi", "Sem SOI", "bytes", [[0, src.size]], status="unknown", category="unknown")
        builder.finding("JPEG_NO_SOI", "high", "Arquivo não começa com SOI", [[0, min(2, src.size)]], node_id=node)
        return
    builder.add(root, "soi", "SOI", "marker", [[0, 2]], value="FFD8", category="header", spec_ref=T81,
                help="Início da imagem.")
    offset = 2
    eoi = None
    while offset < src.size:
        if src.read(offset, 1) != b"\xff":
            end = _next_marker(src, offset)
            node = builder.add(root, "fora_de_marcador", "Bytes fora de marcador", "bytes", [[offset, end - offset]],
                               display=f"{num(end - offset)} bytes", status="unknown", category="unknown",
                               help="Nenhum segmento explica estes bytes.")
            builder.finding("JPEG_GAP", "medium", f"{num(end - offset)} bytes fora de marcador", [[offset, end - offset]],
                            causes=["inserção", "corrupção"], node_id=node)
            offset = end
            continue
        fill = offset
        while offset < src.size and src.read(offset, 1) == b"\xff":
            offset += 1
        if offset >= src.size:
            builder.coverage.paint(fill, offset - fill, "padding")
            break
        if offset - fill > 1:
            builder.coverage.paint(fill, offset - fill - 1, "padding")
        marker = src.read(offset, 1)[0]
        marker_off = offset - 1
        offset += 1
        if marker == 0xD9:
            builder.add(root, "eoi", "EOI", "marker", [[marker_off, 2]], value="FFD9", category="header",
                        spec_ref=T81, help="Fim da imagem.")
            eoi = marker_off
            break
        if marker in _STANDALONE or marker == 0xD8:
            builder.add(root, f"ff{marker:02x}", f"Marcador FF{marker:02X}", "marker", [[marker_off, 2]],
                        category="header", spec_ref=T81)
            continue
        if offset + 2 > src.size:
            node = builder.add(root, "marcador_truncado", "Marcador truncado", "bytes", [[marker_off, src.size - marker_off]],
                               status="invalid", category="invalid")
            builder.finding("JPEG_SIZE", "high", "Marcador sem tamanho", [[marker_off, src.size - marker_off]], node_id=node)
            return
        seglen = struct.unpack(">H", src.read(offset, 2))[0]
        if seglen < 2 or marker_off + 2 + seglen > src.size:
            node = builder.add(root, "segmento_invalido", f"Segmento FF{marker:02X}", "bytes",
                               [[marker_off, src.size - marker_off]], status="invalid", category="invalid",
                               help="O tamanho declarado ultrapassa o arquivo.")
            builder.finding("JPEG_SIZE", "high", f"Segmento FF{marker:02X} declara {num(seglen)} bytes além do fim",
                            [[marker_off, src.size - marker_off]], node_id=node)
            return
        total = 2 + seglen
        body = marker_off + 4
        body_len = seglen - 2
        data = src.read(body, body_len)
        seg = _segment(builder, root, marker, marker_off, total, data)
        if 0xE0 <= marker <= 0xEF:
            _app(builder, seg, marker, body, data)
        elif marker == 0xDB:
            _dqt(builder, seg, body, data)
        elif marker in _SOF:
            _sof(builder, seg, body, data, marker)
        elif marker == 0xC4:
            _dht(builder, seg, body, data)
        elif marker == 0xDD and len(data) >= 2:
            builder.add(seg, "intervalo", "Intervalo de reinício", "u16be", [[body, 2]],
                        value=struct.unpack(">H", data[:2])[0], category="header", spec_ref=T81)
        elif marker == 0xFE:
            text = data.decode("latin-1", errors="replace")
            builder.add(seg, "texto", "Comentário", "string", [[body, body_len]], value=text[:500],
                        category="metadata", spec_ref=T81, help="Texto livre gravado por quem gerou o arquivo.")
        elif body_len:
            builder.add(seg, "conteudo", "Conteúdo", "bytes", [[body, body_len]], display=f"{num(body_len)} bytes",
                        category="header", spec_ref=T81)
        offset = marker_off + total
        if marker == 0xDA:
            _sos(builder, seg, body, data)
            end = _next_marker(src, offset)
            if end > offset:
                builder.add(root, "dados_comprimidos", "Dados comprimidos", "bytes", [[offset, end - offset]],
                            display=f"{num(end - offset)} bytes", status="opaque", category="payload", spec_ref=T81,
                            help="Coeficientes codificados por Huffman. Conhecidos, não decodificados aqui.")
            offset = end
    if eoi is not None and eoi + 2 < src.size:
        start = eoi + 2
        node = builder.add(root, "apos_eoi", "Bytes após EOI", "bytes", [[start, src.size - start]],
                           display=f"{num(src.size - start)} bytes", status="unknown", category="unknown",
                           help="A imagem terminou no EOI; estes bytes não fazem parte dela.")
        builder.finding("JPEG_TRAILING", "medium", f"{num(src.size - start)} bytes após EOI", [[start, src.size - start]],
                        causes=["dados anexados", "miniatura concatenada", "formato proprietário"], node_id=node,
                        data={"eoi": eoi})
    builder.summary = {"format_label": "JPEG", "eoi_offset": eoi, "trailing_after_eoi": 0 if eoi is None else src.size - eoi - 2}


def _next_marker(src: ByteSource, offset: int) -> int:
    pos = offset
    chunk = 1 << 20
    while pos < src.size:
        window = src.read(pos, min(chunk + 1, src.size - pos))
        i = window.find(b"\xff")
        while i != -1 and i + 1 < len(window):
            nxt = window[i + 1]
            if nxt != 0x00 and not (0xD0 <= nxt <= 0xD7) and nxt != 0xFF:
                return pos + i
            i = window.find(b"\xff", i + 1)
        if len(window) <= 1:
            break
        pos += len(window) - 1
    return src.size


def _segment(builder, root, marker, off, total, data) -> int:
    name = _NAMES.get(marker) or (f"APP{marker - 0xE0}" if 0xE0 <= marker <= 0xEF else f"FF{marker:02X}")
    label = name
    if marker == 0xE0 and data.startswith(b"JFIF\x00"):
        label = "APP0 (JFIF)"
    elif marker == 0xE1 and data.startswith(b"Exif\x00"):
        label = "APP1 (Exif)"
    elif marker == 0xE1 and data.startswith(b"http://ns.adobe.com/xap"):
        label = "APP1 (XMP)"
    elif marker in _SOF_HELP:
        label = f"{name} ({_SOF_HELP[marker]})"
    category = "metadata" if 0xE0 <= marker <= 0xEF or marker == 0xFE else "header"
    seg = builder.add(root, name.lower(), label, "segment", [[off, total]], value=total - 2,
                      display=f"{num(total)} bytes", category=category, spec_ref=T81, paint=False)
    builder.coverage.paint(off + 4, total - 4, "opaque")
    builder.add(seg, "marcador", "Marcador", "marker", [[off, 2]], value=f"FF{marker:02X}", category=category,
                spec_ref=T81, help="0xFF seguido do código do segmento.")
    builder.add(seg, "tamanho", "Tamanho", "u16be", [[off + 2, 2]], value=total - 2, display=f"{num(total - 2)} bytes",
                category=category, spec_ref=T81, help="Inclui os 2 bytes do próprio tamanho.")
    return seg


def _app(builder, seg, marker, body, data) -> None:
    if marker == 0xE0 and data.startswith(b"JFIF\x00") and len(data) >= 14:
        f = lambda name, label, rel, n, value, display=None, help_text="": builder.add(  # noqa: E731
            seg, name, label, "u8", [[body + rel, n]], value=value, display=display, category="metadata",
            spec_ref=JFIF, help=help_text)
        f("identificador", "Identificador", 0, 5, "JFIF", None, "Marca do formato JFIF.")
        f("versao", "Versão", 5, 2, f"{data[5]}.{data[6]:02d}")
        units = {0: "sem unidade", 1: "pontos por polegada", 2: "pontos por centímetro"}.get(data[7], str(data[7]))
        f("unidades", "Unidades", 7, 1, data[7], units)
        f("densidade_x", "Densidade X", 8, 2, struct.unpack(">H", data[8:10])[0])
        f("densidade_y", "Densidade Y", 10, 2, struct.unpack(">H", data[10:12])[0])
        f("miniatura_largura", "Largura da miniatura", 12, 1, data[12])
        f("miniatura_altura", "Altura da miniatura", 13, 1, data[13])
        if len(data) > 14:
            builder.add(seg, "miniatura", "Miniatura", "bytes", [[body + 14, len(data) - 14]],
                        display=f"{num(len(data) - 14)} bytes", status="opaque", category="payload", spec_ref=JFIF)
        return
    if marker == 0xE1 and data.startswith(b"Exif\x00"):
        builder.add(seg, "identificador", "Identificador", "bytes", [[body, 6]], value="Exif", category="metadata",
                    spec_ref=EXIF, help="Marca do bloco Exif.")
        _exif(builder, seg, body + 6, data[6:])
        return
    if marker == 0xE1 and data.startswith(b"http://ns.adobe.com/xap"):
        nul = data.find(b"\x00")
        if nul > 0:
            builder.add(seg, "namespace", "Namespace", "string", [[body, nul + 1]], value=data[:nul].decode("latin-1"),
                        category="metadata", spec_ref="ISO 16684-1")
            builder.add(seg, "xmp", "XMP", "string", [[body + nul + 1, len(data) - nul - 1]],
                        value=data[nul + 1:nul + 401].decode("utf-8", errors="replace"),
                        display=f"{num(len(data) - nul - 1)} bytes de XML", category="metadata", spec_ref="ISO 16684-1",
                        help="Metadados em XML. Editáveis por qualquer programa.")
            return
    if data:
        builder.add(seg, "conteudo", "Conteúdo", "bytes", [[body, len(data)]], display=f"{num(len(data))} bytes",
                    category="metadata", spec_ref=T81)


def _exif(builder, seg, base, tiff) -> None:
    if len(tiff) < 8 or tiff[:2] not in (b"II", b"MM"):
        if tiff:
            builder.add(seg, "tiff_invalido", "TIFF inválido", "bytes", [[base, len(tiff)]], status="invalid",
                        category="invalid", spec_ref=TIFF)
        return
    endian = "<" if tiff[:2] == b"II" else ">"
    builder.add(seg, "ordem", "Ordem dos bytes", "bytes", [[base, 2]], value=tiff[:2].decode(),
                display="little-endian (II)" if endian == "<" else "big-endian (MM)", category="metadata", spec_ref=TIFF)
    builder.add(seg, "marca_42", "Marca 42", "u16", [[base + 2, 2]], value=struct.unpack(endian + "H", tiff[2:4])[0],
                category="metadata", spec_ref=TIFF)
    first = struct.unpack(endian + "I", tiff[4:8])[0]
    builder.add(seg, "ifd0_ptr", "Posição do IFD0", "u32", [[base + 4, 4]], value=first, category="metadata", spec_ref=TIFF)
    seen: set[int] = set()
    queue = [(first, "IFD0")]
    ifd_index = 0
    while queue:
        pos, label = queue.pop(0)
        if pos in seen or pos <= 0 or pos + 2 > len(tiff):
            continue
        seen.add(pos)
        count = struct.unpack(endian + "H", tiff[pos:pos + 2])[0]
        if count > IFD_ENTRY_LIMIT or pos + 2 + count * 12 + 4 > len(tiff):
            node = builder.add(seg, "ifd_invalido", label, "bytes", [[base + pos, min(len(tiff) - pos, 2 + count * 12)]],
                               status="invalid", category="invalid", spec_ref=TIFF)
            builder.finding("EXIF_IFD", "medium", f"{label} declara {count} entradas além do bloco", [[base + pos, 2]],
                            node_id=node)
            continue
        ifd = builder.add(seg, f"ifd_{ifd_index}", label, "ifd", [[base + pos, 2 + count * 12 + 4]],
                          display=f"{count} entradas", category="metadata", spec_ref=EXIF, paint=False)
        ifd_index += 1
        builder.add(ifd, "quantidade", "Quantidade de entradas", "u16", [[base + pos, 2]], value=count,
                    category="metadata", spec_ref=TIFF)
        for i in range(count):
            e = pos + 2 + i * 12
            tag, typ, n = struct.unpack(endian + "HHI", tiff[e:e + 8])
            size = _TYPE_SIZE.get(typ, 1) * n
            name = _TAGS.get(tag, f"Tag 0x{tag:04X}")
            in_line = size <= 4
            vpos = e + 8 if in_line else struct.unpack(endian + "I", tiff[e + 8:e + 12])[0]
            value = _exif_value(tiff, endian, typ, n, vpos) if vpos + min(size, EXIF_VALUE_LIMIT) <= len(tiff) else None
            entry = builder.add(ifd, f"tag_{tag:04x}", name, "ifd_entry", [[base + e, 12]], value=value,
                                display=_short(value), category="metadata", spec_ref=EXIF,
                                help=f"Tag 0x{tag:04X}, tipo {typ}, {n} valor(es).")
            if not in_line:
                if vpos + size <= len(tiff):
                    builder.add(entry, "valor", "Valor", "bytes", [[base + vpos, size]], value=value,
                                display=_short(value), category="metadata", spec_ref=EXIF)
                else:
                    builder.finding("EXIF_VALUE", "medium", f"Valor de {name} aponta para fora do bloco Exif",
                                    [[base + e, 12]], node_id=entry)
            if tag in _POINTERS and isinstance(value, int):
                queue.append((value, _POINTERS[tag]))
        nxt = struct.unpack(endian + "I", tiff[pos + 2 + count * 12:pos + 6 + count * 12])[0]
        builder.add(ifd, "proximo", "Próximo IFD", "u32", [[base + pos + 2 + count * 12, 4]], value=nxt,
                    category="metadata", spec_ref=TIFF)
        if nxt:
            queue.append((nxt, "IFD1 (miniatura)" if label == "IFD0" else "IFD seguinte"))


def _exif_value(tiff, endian, typ, n, pos):
    try:
        if typ == 2:
            return tiff[pos:pos + min(n, EXIF_VALUE_LIMIT)].split(b"\x00", 1)[0].decode("latin-1", errors="replace")
        if typ in (3, 8) and n == 1:
            return struct.unpack(endian + ("H" if typ == 3 else "h"), tiff[pos:pos + 2])[0]
        if typ in (4, 9) and n == 1:
            return struct.unpack(endian + ("I" if typ == 4 else "i"), tiff[pos:pos + 4])[0]
        if typ in (5, 10) and n >= 1:
            parts = []
            for k in range(min(n, 4)):
                a, b = struct.unpack(endian + ("II" if typ == 5 else "ii"), tiff[pos + 8 * k:pos + 8 * k + 8])
                parts.append(f"{a}/{b}")
            return " ".join(parts)
        if typ in (1, 7) and n <= 8:
            return tiff[pos:pos + n].hex(" ").upper()
    except struct.error:
        return None
    return f"{n} valores"


def _short(value) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= 120 else text[:117] + "…"


def _dqt(builder, seg, body, data) -> None:
    pos = 0
    while pos < len(data):
        pq, tq = data[pos] >> 4, data[pos] & 15
        n = 128 if pq else 64
        if pos + 1 + n > len(data):
            builder.add(seg, "resto", "Resto", "bytes", [[body + pos, len(data) - pos]], status="invalid",
                        category="invalid", spec_ref=T81)
            builder.finding("JPEG_DQT", "medium", "Tabela de quantização incompleta", [[body + pos, len(data) - pos]])
            return
        table = builder.add(seg, f"tabela_{tq}", f"Tabela {tq}", "dqt", [[body + pos, 1 + n]],
                            display=f"{'16' if pq else '8'} bits", category="codec", spec_ref=T81, paint=False)
        builder.add(table, "precisao_destino", "Precisão e destino", "u8", [[body + pos, 1]], value=data[pos],
                    display=f"precisão {'16' if pq else '8'} bits, destino {tq}", category="codec", spec_ref=T81,
                    bits={"offset": 0, "length": 8, "groups": [{"bits": 4, "label": "precisão", "value": pq},
                                                               {"bits": 4, "label": f"destino {tq}", "value": tq}]})
        values = data[pos + 1:pos + 1 + n]
        nums = list(values) if not pq else [struct.unpack(">H", values[k:k + 2])[0] for k in range(0, n, 2)]
        builder.add(table, "valores", "Valores (zigue-zague)", "bytes", [[body + pos + 1, n]], value=nums,
                    display=" ".join(str(v) for v in nums[:16]) + " …", category="codec", spec_ref=T81,
                    help="64 coeficientes em ordem zigue-zague. Tabelas iguais às de outro equipamento indicam a mesma origem de compressão, não a mesma câmera.")
        pos += 1 + n


def _sof(builder, seg, body, data, marker) -> None:
    if len(data) < 6:
        return
    precision, height, width, ncomp = data[0], *struct.unpack(">HH", data[1:5]), data[5]
    f = lambda name, label, rel, n, value, display=None: builder.add(  # noqa: E731
        seg, name, label, "u8", [[body + rel, n]], value=value, display=display, category="codec", spec_ref=T81)
    f("precisao", "Precisão", 0, 1, precision, f"{precision} bits")
    f("altura", "Altura", 1, 2, height, f"{num(height)} pixels")
    f("largura", "Largura", 3, 2, width, f"{num(width)} pixels")
    f("componentes", "Componentes", 5, 1, ncomp)
    for i in range(ncomp):
        rel = 6 + i * 3
        if rel + 3 > len(data):
            break
        cid, hv, tq = data[rel], data[rel + 1], data[rel + 2]
        comp = builder.add(seg, f"componente_{cid}", f"Componente {cid}", "struct", [[body + rel, 3]],
                           display=f"amostragem {hv >> 4}×{hv & 15}, tabela {tq}", category="codec", spec_ref=T81,
                           paint=False)
        builder.add(comp, "id", "Identificador", "u8", [[body + rel, 1]], value=cid, category="codec", spec_ref=T81)
        builder.add(comp, "amostragem", "Amostragem", "u8", [[body + rel + 1, 1]], value=hv,
                    display=f"{hv >> 4}×{hv & 15}", category="codec", spec_ref=T81)
        builder.add(comp, "tabela", "Tabela de quantização", "u8", [[body + rel + 2, 1]], value=tq, category="codec",
                    spec_ref=T81)


def _dht(builder, seg, body, data) -> None:
    pos = 0
    while pos + 17 <= len(data):
        tc, th = data[pos] >> 4, data[pos] & 15
        counts = list(data[pos + 1:pos + 17])
        total = sum(counts)
        if pos + 17 + total > len(data):
            builder.add(seg, "resto", "Resto", "bytes", [[body + pos, len(data) - pos]], status="invalid",
                        category="invalid", spec_ref=T81)
            builder.finding("JPEG_DHT", "medium", "Tabela de Huffman incompleta", [[body + pos, len(data) - pos]])
            return
        kind = "AC" if tc else "DC"
        table = builder.add(seg, f"tabela_{kind}{th}", f"Tabela {kind} {th}", "dht", [[body + pos, 17 + total]],
                            display=f"{total} símbolos", category="codec", spec_ref=T81, paint=False)
        builder.add(table, "classe_destino", "Classe e destino", "u8", [[body + pos, 1]], value=data[pos],
                    display=f"{kind}, destino {th}", category="codec", spec_ref=T81)
        builder.add(table, "contagens", "Contagens por comprimento", "bytes", [[body + pos + 1, 16]], value=counts,
                    display=" ".join(str(c) for c in counts), category="codec", spec_ref=T81)
        if total:
            builder.add(table, "simbolos", "Símbolos", "bytes", [[body + pos + 17, total]],
                        display=f"{total} bytes", category="codec", spec_ref=T81)
        pos += 17 + total
    if pos < len(data):
        builder.add(seg, "resto", "Resto", "bytes", [[body + pos, len(data) - pos]], status="invalid",
                    category="invalid", spec_ref=T81)


def _sos(builder, seg, body, data) -> None:
    if not data:
        return
    ncomp = data[0]
    builder.add(seg, "componentes", "Componentes", "u8", [[body, 1]], value=ncomp, category="codec", spec_ref=T81)
    for i in range(ncomp):
        rel = 1 + i * 2
        if rel + 2 > len(data):
            return
        builder.add(seg, f"componente_{data[rel]}", f"Componente {data[rel]}", "u8", [[body + rel, 2]],
                    value=data[rel + 1], display=f"DC {data[rel + 1] >> 4}, AC {data[rel + 1] & 15}",
                    category="codec", spec_ref=T81)
    rel = 1 + ncomp * 2
    if rel + 3 <= len(data):
        builder.add(seg, "espectral", "Seleção espectral", "u8", [[body + rel, 2]], value=[data[rel], data[rel + 1]],
                    display=f"{data[rel]} a {data[rel + 1]}", category="codec", spec_ref=T81)
        builder.add(seg, "aproximacao", "Aproximação", "u8", [[body + rel + 2, 1]], value=data[rel + 2],
                    display=f"Ah {data[rel + 2] >> 4}, Al {data[rel + 2] & 15}", category="codec", spec_ref=T81)
