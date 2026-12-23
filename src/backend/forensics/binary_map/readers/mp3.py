"""Leitor MP3: ID3 e quadros, com série compacta."""

from __future__ import annotations

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

_BITRATE_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_RATE_V1 = [44100, 48000, 32000, 0]


def read_mp3(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "mp3", "MP3", "container", [[0, src.size]], status="opaque", paint=False, spec_ref="ISO 11172-3")
    offset = 0
    if src.read(0, 3) == b"ID3" and src.size >= 10:
        header = src.read(0, 10)
        size = ((header[6] & 0x7F) << 21) | ((header[7] & 0x7F) << 14) | ((header[8] & 0x7F) << 7) | (header[9] & 0x7F)
        total = 10 + size
        builder.add(root, "id3v2", "ID3v2", "struct", [[0, min(total, src.size)]], value=size, spec_ref="ID3v2", status="field" if total <= src.size else "invalid")
        offset = min(total, src.size)
    frame_start = None
    frame_count = 0
    stride = None
    constant = True
    while offset + 4 <= src.size:
        hdr = src.read(offset, 4)
        if hdr[0] != 0xFF or (hdr[1] & 0xE0) != 0xE0:
            break
        version = (hdr[1] >> 3) & 0x03
        layer = (hdr[1] >> 1) & 0x03
        bitrate_idx = (hdr[2] >> 4) & 0x0F
        rate_idx = (hdr[2] >> 2) & 0x03
        padding = (hdr[2] >> 1) & 0x01
        if version != 3 or layer != 1 or bitrate_idx in (0, 15) or rate_idx == 3:
            break
        bitrate = _BITRATE_V1_L3[bitrate_idx] * 1000
        rate = _RATE_V1[rate_idx]
        length = (144 * bitrate) // rate + padding
        if length < 4 or offset + length > src.size:
            builder.finding("GEN_SIZE", "medium", "Quadro MP3 truncado", [[offset, src.size - offset]])
            builder.coverage.paint(offset, src.size - offset, "invalid")
            offset = src.size
            break
        if frame_start is None:
            frame_start = offset
            stride = length
        elif stride != length:
            constant = False
        frame_count += 1
        builder.coverage.paint(offset, 4, "field")
        builder.coverage.paint(offset + 4, length - 4, "opaque")
        seconds = (frame_count - 1) * 1152 / rate
        if frame_count <= 3 or frame_count % 500 == 0:
            builder.mark_time(offset, seconds, "quadro MP3; 1152 amostras")
        offset += length
    if frame_count:
        audio_id = builder.add(
            root,
            "frames",
            f"Quadros ({frame_count})",
            "series",
            [[frame_start, offset - frame_start]],
            value=frame_count,
            status="opaque",
            spec_ref="ISO 11172-3",
            paint=False,
        )
        if constant and stride:
            builder.add_series(audio_id, "frame", frame_start, stride, frame_count, stride, "opaque")
        builder.mark_time(frame_start, 0.0, "quadro MP3")
    if offset < src.size:
        tail = src.read(offset, min(128, src.size - offset))
        if src.size - offset == 128 and tail.startswith(b"TAG"):
            builder.add(root, "id3v1", "ID3v1", "struct", [[offset, 128]], spec_ref="ID3v1")
        else:
            builder.coverage.paint(offset, src.size - offset, "unknown")
            builder.finding(
                "GEN_TRAILING",
                "medium",
                f"{src.size - offset} bytes após o último quadro reconhecido",
                [[offset, src.size - offset]],
                causes=["dados anexados", "quadro fora de sincronismo"],
            )
