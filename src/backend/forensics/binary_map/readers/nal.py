"""Varredura de NAL AVC/HEVC dentro de carga já localizada. Não decodifica imagem."""

from __future__ import annotations

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource


def scan_annex_b(src: ByteSource, builder: MapBuilder, parent: int, start: int, length: int, *, hevc: bool) -> None:
    end = min(src.size, start + length)
    offset = start
    found = 0
    window_limit = min(length, 8 * 1024 * 1024)
    data = src.read(start, window_limit)
    i = 0
    while i + 4 < len(data) and found < 200:
        if data[i:i + 3] == b"\x00\x00\x01" or data[i:i + 4] == b"\x00\x00\x00\x01":
            sc = 4 if data[i:i + 4] == b"\x00\x00\x00\x01" else 3
            nal_at = start + i
            hdr = data[i + sc] if i + sc < len(data) else 0
            if hevc:
                nal_type = (hdr >> 1) & 0x3F
                label = f"NAL HEVC tipo {nal_type}"
                bits = {"forbidden": (hdr >> 7) & 1, "type": nal_type}
            else:
                nal_type = hdr & 0x1F
                label = f"NAL AVC tipo {nal_type}"
                bits = {"forbidden": (hdr >> 7) & 1, "type": nal_type}
            builder.add(
                parent,
                f"nal_{found}",
                label,
                "nal",
                [[nal_at, sc + 1]],
                value=nal_type,
                bits=bits,
                spec_ref="ITU-T H.265" if hevc else "ITU-T H.264",
                paint=False,
            )
            found += 1
            i += sc + 1
        else:
            i += 1
    if length > window_limit:
        builder.partial = True
        builder.stop_reason = "varredura NAL limitada aos primeiros 8 MB da carga"
    del offset, end
