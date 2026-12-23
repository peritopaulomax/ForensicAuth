"""Inspetor de valores a partir do cursor."""

from __future__ import annotations

import math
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
        out["little"]["f32"] = _finite(struct.unpack_from("<f", data)[0])
        out["big"]["f32"] = _finite(struct.unpack_from(">f", data)[0])
        unix = out["little"]["u32"]
        if 0 <= unix <= 4102444800:
            out["unix_le"] = datetime.fromtimestamp(unix, timezone.utc).isoformat()
        mp4 = out["big"]["u32"]
        if mp4:
            out["mp4_be"] = (datetime(1904, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=mp4)).isoformat()
        out["dos_le"] = dos_date(out["little"]["u32"])
        out["dos_be"] = dos_date(out["big"]["u32"])
    if len(data) >= 8:
        out["filetime_le"] = filetime(struct.unpack_from("<Q", data)[0])
        out["filetime_be"] = filetime(struct.unpack_from(">Q", data)[0])
        out["little"]["u64"] = struct.unpack_from("<Q", data)[0]
        out["big"]["u64"] = struct.unpack_from(">Q", data)[0]
    if len(data) >= 3:
        out["little"]["u24"] = int.from_bytes(data[:3], "little")
        out["big"]["u24"] = int.from_bytes(data[:3], "big")
    if len(data) >= 4:
        out["fourcc"] = data[:4].decode("latin-1")
    if len(data) >= 8:
        out["little"]["f64"] = _finite(struct.unpack_from("<d", data)[0])
        out["big"]["f64"] = _finite(struct.unpack_from(">d", data)[0])
    if len(data) >= 16:
        out["guid_le"] = data[:16].hex()
    out["leb128"] = _leb128(data)
    out["exp_golomb"] = _exp_golomb(data)
    out["syncsafe"] = _syncsafe(data)
    out["bits"] = f"{data[0]:08b}" if data else ""
    return out


def dos_date(value: int) -> str | None:
    """Data do MS-DOS e do ZIP: data nos 16 bits altos, hora nos baixos, sem fuso, em passos de 2 s."""
    day, clock = value >> 16, value & 0xFFFF
    try:
        return datetime((day >> 9) + 1980, day >> 5 & 15, day & 31, clock >> 11, clock >> 5 & 63, (clock & 31) * 2).isoformat()
    except ValueError:
        return None


def filetime(value: int) -> str | None:
    """Data do Windows: unidades de 100 ns desde 1601, em UTC."""
    try:
        return (datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=value // 10)).isoformat() if value else None
    except OverflowError:
        return None


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _leb128(data: bytes) -> int | None:
    value = 0
    shift = 0
    for byte in data[:10]:
        value |= (byte & 0x7F) << shift
        if byte & 0x80 == 0:
            return value
        shift += 7
    return None


def _exp_golomb(data: bytes) -> int | None:
    bits = "".join(f"{byte:08b}" for byte in data[:8])
    zeros = 0
    for bit in bits:
        if bit == "1":
            break
        zeros += 1
    else:
        return None
    width = zeros + 1
    if len(bits) < zeros + width:
        return None
    return int(bits[zeros:zeros + width], 2) - 1


def _syncsafe(data: bytes) -> int | None:
    if len(data) < 4 or any(byte & 0x80 for byte in data[:4]):
        return None
    return (data[0] << 21) | (data[1] << 14) | (data[2] << 7) | data[3]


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
