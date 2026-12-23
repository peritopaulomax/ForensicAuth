"""Leitor JPEG, com APP1 Exif e XMP como blocos."""

from __future__ import annotations

import struct

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

_STANDALONE = {0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0x01}


def read_jpeg(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "jpeg", "JPEG", "container", [[0, src.size]], status="opaque", paint=False, spec_ref="ITU-T T.81")
    if src.read(0, 2) != b"\xff\xd8":
        builder.finding("GEN_UNKNOWN", "high", "Arquivo não começa com SOI", [[0, min(2, src.size)]])
        return
    builder.add(root, "soi", "SOI", "marker", [[0, 2]], value="FFD8", spec_ref="ITU-T T.81")
    offset = 2
    while offset < src.size:
        if src.read(offset, 1) != b"\xff":
            builder.coverage.paint(offset, src.size - offset, "unknown")
            builder.finding("GEN_UNKNOWN", "medium", f"Byte fora de marcador em {offset}", [[offset, src.size - offset]])
            return
        while offset < src.size and src.read(offset, 1) == b"\xff":
            offset += 1
        if offset >= src.size:
            break
        marker = src.read(offset, 1)[0]
        marker_off = offset - 1
        offset += 1
        if marker == 0xD9:
            builder.add(root, "eoi", "EOI", "marker", [[marker_off, 2]], value="FFD9", spec_ref="ITU-T T.81")
            if offset < src.size:
                builder.coverage.paint(offset, src.size - offset, "unknown")
                builder.finding("GEN_TRAILING", "medium", f"{src.size - offset} bytes após EOI", [[offset, src.size - offset]], causes=["dados anexados", "miniatura concatenada"])
            return
        if marker in _STANDALONE or marker == 0xD8:
            builder.add(root, f"marker_{marker:02x}", f"Marcador FF{marker:02X}", "marker", [[marker_off, 2]], spec_ref="ITU-T T.81")
            continue
        if offset + 2 > src.size:
            builder.finding("GEN_SIZE", "high", "Marcador sem tamanho", [[marker_off, src.size - marker_off]])
            return
        seglen = struct.unpack(">H", src.read(offset, 2))[0]
        if seglen < 2 or marker_off + 2 + seglen > src.size:
            builder.finding("GEN_SIZE", "high", "Segmento JPEG maior que o arquivo", [[marker_off, src.size - marker_off]])
            builder.coverage.paint(marker_off, src.size - marker_off, "invalid")
            return
        total = 2 + seglen
        name = f"FF{marker:02X}"
        node = builder.add(root, name, name, "segment", [[marker_off, total]], value=seglen, spec_ref="ITU-T T.81")
        payload = src.read(offset + 2, min(16, seglen - 2))
        if marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
            builder.add(node, "exif", "Exif", "block", [[offset + 2, seglen - 2]], spec_ref="CIPA DC-008", status="field")
        elif marker == 0xE1 and payload.startswith(b"http://ns.adobe.com/xap"):
            builder.add(node, "xmp", "XMP", "block", [[offset + 2, seglen - 2]], spec_ref="ISO 16684-1")
        if marker == 0xDA:
            builder.coverage.paint(marker_off + total, src.size - (marker_off + total), "opaque")
            # procura EOI a partir do SOS
            scan = marker_off + total
            data = src.size
            pos = scan
            while pos + 1 < src.size:
                window = src.read(pos, min(1024 * 1024, src.size - pos))
                found = window.find(b"\xff\xd9")
                if found >= 0:
                    data = pos + found
                    break
                pos += max(1, len(window) - 1)
            if data < src.size:
                builder.coverage.paint(scan, data - scan, "opaque")
                offset = data
                continue
            return
        offset = marker_off + total
