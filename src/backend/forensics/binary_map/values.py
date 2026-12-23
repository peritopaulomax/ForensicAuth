"""Inspetor de valores a partir do cursor."""

from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone

from forensics.binary_map.source import ByteSource


def inspect_at(src: ByteSource, offset: int) -> dict:
    data = src.read(offset, 16)
    out = {"offset": offset, "bytes": data.hex(), "little": {}, "big": {}}
    if len(data) >= 1:
        out["u8"] = data[0]
        out["i8"] = struct.unpack("b", data[:1])[0]
    if len(data) >= 2:
        out["little"]["u16"] = struct.unpack_from("<H", data)[0]
        out["big"]["u16"] = struct.unpack_from(">H", data)[0]
        out["little"]["i16"] = struct.unpack_from("<h", data)[0]
        out["big"]["i16"] = struct.unpack_from(">h", data)[0]
    if len(data) >= 4:
        out["little"]["u32"] = struct.unpack_from("<I", data)[0]
        out["big"]["u32"] = struct.unpack_from(">I", data)[0]
        out["little"]["f32"] = struct.unpack_from("<f", data)[0]
        out["big"]["f32"] = struct.unpack_from(">f", data)[0]
        unix = out["little"]["u32"]
        if 0 <= unix <= 4102444800:
            out["unix_le"] = datetime.fromtimestamp(unix, timezone.utc).isoformat()
        mp4 = out["big"]["u32"]
        if mp4:
            out["mp4_be"] = (datetime(1904, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=mp4)).isoformat()
    if len(data) >= 8:
        out["little"]["u64"] = struct.unpack_from("<Q", data)[0]
        out["big"]["u64"] = struct.unpack_from(">Q", data)[0]
    if len(data) >= 4:
        out["fourcc"] = data[:4].decode("latin-1")
    out["bits"] = f"{data[0]:08b}" if data else ""
    return out


DATE_SCAN_BYTES = 64 * 1024 * 1024
DATE_SCAN_CANDIDATES = 1_048_576


def scan_dates(src: ByteSource, offset: int, length: int, start: datetime, end: datetime) -> dict:
    length = min(length, DATE_SCAN_BYTES, max(0, src.size - offset))
    hits = []
    examined = 0
    pos = offset
    stop = offset + length
    while pos + 4 <= stop and examined < DATE_SCAN_CANDIDATES and len(hits) < 10000:
        raw = src.read(pos, 4)
        examined += 1
        value = struct.unpack("<I", raw)[0]
        if 0 < value < 4102444800:
            stamp = datetime.fromtimestamp(value, timezone.utc)
            if start <= stamp <= end:
                hits.append({"offset": pos, "kind": "unix_le", "value": stamp.isoformat(), "candidate": True})
        pos += 1
    return {
        "hits": hits,
        "examined": examined,
        "partial": pos + 4 <= stop or examined >= DATE_SCAN_CANDIDATES,
        "cap_bytes": DATE_SCAN_BYTES,
        "cap_candidates": DATE_SCAN_CANDIDATES,
    }
