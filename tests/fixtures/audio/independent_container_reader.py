"""Leitor de conferencia independente dos parsers de producao.

Nao importa nem copia codigo de forensics/ ou core/metadata/.
Usado apenas para montar e conferir o gabarito da spec 16.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any


# --- Ogg CRC (RFC 3533): poly 0x04C11DB7, init 0, no reflection, no final XOR ---

def _ogg_crc_table() -> list[int]:
    table = [0] * 256
    for i in range(256):
        r = i << 24
        for _ in range(8):
            if r & 0x80000000:
                r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                r = (r << 1) & 0xFFFFFFFF
        table[i] = r
    return table


_OGG_CRC_TABLE = _ogg_crc_table()


def ogg_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc = ((crc << 8) ^ _OGG_CRC_TABLE[((crc >> 24) ^ byte) & 0xFF]) & 0xFFFFFFFF
    return crc


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- MP3 ---

_MP3_VERSIONS = {0: "2.5", 2: "2", 3: "1"}
_MP3_LAYERS = {1: "III", 2: "II", 3: "I"}
_BR_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_BR_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_BR_V1_L2 = [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 0]
_BR_V2_L2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_BR_V1_L1 = [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448, 0]
_BR_V2_L1 = [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256, 0]
_SR = {
    "1": [44100, 48000, 32000, 0],
    "2": [22050, 24000, 16000, 0],
    "2.5": [11025, 12000, 8000, 0],
}


def _id3v2_size(data: bytes) -> int:
    if len(data) < 10 or data[:3] != b"ID3":
        return 0
    size = ((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) | ((data[8] & 0x7F) << 7) | (data[9] & 0x7F)
    footer = 10 if (data[5] & 0x10) else 0
    return 10 + size + footer


def parse_mp3_header(header: bytes) -> dict[str, Any] | None:
    if len(header) < 4:
        return None
    bits = struct.unpack(">I", header)[0]
    if (bits >> 21) != 0x7FF:
        return None
    version_bits = (bits >> 19) & 3
    layer_bits = (bits >> 17) & 3
    if version_bits == 1 or layer_bits == 0:
        return None
    version = _MP3_VERSIONS[version_bits]
    layer = _MP3_LAYERS[layer_bits]
    br_idx = (bits >> 12) & 15
    sr_idx = (bits >> 10) & 3
    padding = (bits >> 9) & 1
    channel_mode = (bits >> 6) & 3
    if version == "1":
        table = {"I": _BR_V1_L1, "II": _BR_V1_L2, "III": _BR_V1_L3}[layer]
    else:
        table = {"I": _BR_V2_L1, "II": _BR_V2_L2, "III": _BR_V2_L3}[layer]
    bitrate = table[br_idx]
    samplerate = _SR[version][sr_idx]
    if bitrate == 0 or samplerate == 0:
        return None
    if layer == "I":
        frame_size = (12 * bitrate * 1000 // samplerate + padding) * 4
        samples = 384
    elif layer == "II":
        frame_size = 144 * bitrate * 1000 // samplerate + padding
        samples = 1152
    else:
        coeff = 144 if version == "1" else 72
        frame_size = coeff * bitrate * 1000 // samplerate + padding
        samples = 1152 if version == "1" else 576
    channels = 1 if channel_mode == 3 else 2
    return {
        "version": version,
        "layer": layer,
        "bitrate": bitrate,
        "samplerate": samplerate,
        "padding": padding,
        "channel_mode": channel_mode,
        "channels": channels,
        "size": frame_size,
        "samples": samples,
        "protection": ((bits >> 16) & 1) == 0,
    }


def _looks_like_xing(frame: bytes, header: dict[str, Any]) -> str | None:
    if header["version"] == "1":
        side = 17 if header["channels"] == 1 else 32
    else:
        side = 9 if header["channels"] == 1 else 17
    start = 4 + side
    window = frame[start : start + 200]
    for tag in (b"Xing", b"Info", b"VBRI"):
        if tag in window or tag in frame[:80]:
            return tag.decode("ascii")
    return None


def _confirm_mp3_frame(data: bytes, offset: int, end: int) -> dict[str, Any] | None:
    header = parse_mp3_header(data[offset : offset + 4])
    if header is None:
        return None
    nxt = offset + header["size"]
    if nxt > end:
        return None
    if nxt == end:
        return header
    if data[nxt : nxt + 3] == b"ID3":
        return header
    nxt_header = parse_mp3_header(data[nxt : nxt + 4])
    if nxt_header is None:
        return None
    if nxt_header["version"] != header["version"] or nxt_header["layer"] != header["layer"]:
        # parameter change is still a valid following frame
        return header
    return header


def read_mp3(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    size = len(data)
    id3 = _id3v2_size(data)
    audio_end = size
    if size >= 128 and data[-128:-125] == b"TAG":
        audio_end = size - 128
    frames: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    offset = id3
    truncated = None
    xing_frames = 0
    duration = 0.0
    while offset + 4 <= audio_end:
        if data[offset : offset + 3] == b"ID3":
            tag = _id3v2_size(data[offset:])
            if tag:
                offset += tag
                continue
        header = _confirm_mp3_frame(data, offset, audio_end)
        if header is None:
            if offset + 4 > audio_end:
                break
            maybe = parse_mp3_header(data[offset : offset + 4])
            if maybe and offset + maybe["size"] > audio_end and offset < audio_end:
                present = audio_end - offset
                truncated = {
                    "offset": offset,
                    "expected": maybe["size"],
                    "present": present,
                }
                break
            # Header may still be intact while the next sync is missing: the gap
            # is then perceived where the following frame should start.
            search_from = offset
            perceived = offset
            if maybe and offset + maybe["size"] <= audio_end:
                perceived = offset + maybe["size"]
                search_from = perceived
            search = search_from
            found = None
            while search + 4 <= audio_end:
                cand = parse_mp3_header(data[search : search + 4])
                if _confirm_mp3_frame(data, search, audio_end) or (
                    cand and search + cand["size"] > audio_end
                ):
                    found = search
                    break
                search += 1
            gap_end = found if found is not None else audio_end
            gap_start = perceived if maybe else offset
            if gap_end > gap_start:
                gaps.append({"start": gap_start, "length": gap_end - gap_start})
            if found is None:
                offset = audio_end
                break
            offset = found
            continue
        frame_bytes = data[offset : offset + header["size"]]
        xing = _looks_like_xing(frame_bytes, header) if not frames else None
        rec = {"offset": offset, **header, "xing": xing}
        frames.append(rec)
        if xing:
            xing_frames += 1
        else:
            duration += header["samples"] / header["samplerate"]
        offset += header["size"]
    param_change = None
    audio_frames = [f for f in frames if not f.get("xing")]
    for prev, cur in zip(audio_frames, audio_frames[1:]):
        if (
            prev["version"] != cur["version"]
            or prev["layer"] != cur["layer"]
            or prev["samplerate"] != cur["samplerate"]
            or prev["channels"] != cur["channels"]
        ):
            param_change = {
                "offset": cur["offset"],
                "from": {
                    "version": prev["version"],
                    "layer": prev["layer"],
                    "samplerate": prev["samplerate"],
                    "channels": prev["channels"],
                    "bitrate": prev["bitrate"],
                },
                "to": {
                    "version": cur["version"],
                    "layer": cur["layer"],
                    "samplerate": cur["samplerate"],
                    "channels": cur["channels"],
                    "bitrate": cur["bitrate"],
                },
            }
            break
    return {
        "file_size": size,
        "id3v2_bytes": id3,
        "frame_count": len(frames),
        "xing_or_info_frames": xing_frames,
        "audio_frame_count": len(frames) - xing_frames,
        "duration_structural": round(duration, 6),
        "gaps": gaps,
        "truncated": truncated,
        "param_change": param_change,
        "first_frame_offset": frames[0]["offset"] if frames else None,
        "sha256": sha256_file(path),
    }


# --- Ogg/Opus ---

def _read_ogg_pages(data: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    pages: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    offset = 0
    size = len(data)
    while offset < size:
        if offset + 27 > size:
            if offset < size:
                gaps.append({"start": offset, "length": size - offset, "kind": "truncated"})
            break
        if data[offset : offset + 4] != b"OggS":
            nxt = data.find(b"OggS", offset + 1)
            end = nxt if nxt != -1 else size
            gaps.append({"start": offset, "length": end - offset, "kind": "gap"})
            if nxt == -1:
                break
            offset = nxt
            continue
        nsegs = data[offset + 26]
        header_len = 27 + nsegs
        if offset + header_len > size:
            gaps.append({"start": offset, "length": size - offset, "kind": "truncated"})
            break
        segments = list(data[offset + 27 : offset + header_len])
        body = sum(segments)
        page_end = offset + header_len + body
        if page_end > size:
            gaps.append({"start": offset, "length": size - offset, "kind": "truncated"})
            break
        page = data[offset:page_end]
        stored = struct.unpack("<I", page[22:26])[0]
        zeroed = page[:22] + b"\x00\x00\x00\x00" + page[26:]
        computed = ogg_crc(zeroed)
        granule = struct.unpack("<Q", page[6:14])[0]
        serial = struct.unpack("<I", page[14:18])[0]
        seq = struct.unpack("<I", page[18:22])[0]
        pages.append(
            {
                "offset": offset,
                "size": page_end - offset,
                "granule": granule if granule != 0xFFFFFFFFFFFFFFFF else -1,
                "serial": serial,
                "sequence": seq,
                "crc_stored": stored,
                "crc_computed": computed,
                "crc_ok": stored == computed,
                "header_type": page[5],
                "segments": segments,
                "body": page[header_len:],
            }
        )
        offset = page_end
    trailing = 0
    if pages:
        last_end = pages[-1]["offset"] + pages[-1]["size"]
        if last_end < size and not gaps:
            trailing = size - last_end
        elif last_end < size:
            covered = last_end + sum(g["length"] for g in gaps if g["start"] >= last_end)
            trailing = max(0, size - covered) if covered < size else 0
    elif size:
        trailing = size
    return pages, gaps, trailing


def _reassemble_packets(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    packets: list[dict[str, Any]] = []
    current = bytearray()
    ranges: list[list[int]] = []
    started = False
    for page in pages:
        body = page["body"]
        pos = 0
        continued = bool(page["header_type"] & 0x01)
        if continued and not started:
            # continued without start: still consume
            pass
        for seg in page["segments"]:
            chunk = body[pos : pos + seg]
            abs_start = page["offset"] + 27 + len(page["segments"]) + pos
            current.extend(chunk)
            if seg:
                ranges.append([abs_start, seg])
            started = True
            pos += seg
            if seg < 255:
                packets.append({"data": bytes(current), "ranges": ranges})
                current = bytearray()
                ranges = []
                started = False
    if current:
        packets.append({"data": bytes(current), "ranges": ranges, "incomplete": True})
    return packets


def _opus_packet_samples(packet: bytes) -> int:
    if not packet:
        return 0
    toc = packet[0]
    config = (toc >> 3) & 0x1F
    code = toc & 0x03
    # frame duration in samples at 48 kHz (RFC 6716)
    if config < 12:
        durations = [480, 960, 1920, 2880]
        frame = durations[config % 4]
    elif config < 16:
        frame = 480 if (config % 2 == 0) else 960
    else:
        durations = [120, 240, 480, 960]
        frame = durations[config % 4]
    if code == 0:
        frames = 1
    elif code in (1, 2):
        frames = 2
    else:
        if len(packet) < 2:
            return 0
        frames = packet[1] & 0x3F
    samples = frames * frame
    return min(samples, 5760)


def read_opus(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    pages, gaps, trailing = _read_ogg_pages(data)
    packets = _reassemble_packets(pages)
    audio_packets = []
    toc_counts: dict[str, int] = {}
    for pkt in packets:
        payload = pkt["data"]
        if payload.startswith(b"OpusHead") or payload.startswith(b"OpusTags"):
            continue
        if not payload:
            continue
        toc = payload[0]
        key = f"0x{toc:02X}"
        toc_counts[key] = toc_counts.get(key, 0) + 1
        audio_packets.append(
            {
                "toc": toc,
                "samples": _opus_packet_samples(payload),
                "ranges": pkt["ranges"],
            }
        )
    last_granule = None
    for page in reversed(pages):
        if page["granule"] not in (0, -1):
            last_granule = page["granule"]
            break
    pre_skip = 0
    if packets and packets[0]["data"].startswith(b"OpusHead") and len(packets[0]["data"]) >= 12:
        pre_skip = struct.unpack("<H", packets[0]["data"][10:12])[0]
    duration = None
    if last_granule is not None:
        duration = max(0, last_granule - pre_skip) / 48000.0
    crc_errors = [
        {"page_index": i, "offset": p["offset"], "stored": p["crc_stored"], "computed": p["crc_computed"]}
        for i, p in enumerate(pages)
        if not p["crc_ok"]
    ]
    return {
        "file_size": len(data),
        "page_count": len(pages),
        "packet_count": len(packets),
        "audio_packet_count": len(audio_packets),
        "toc_counts": toc_counts,
        "duration_seconds": None if duration is None else round(duration, 6),
        "pre_skip": pre_skip,
        "gaps": gaps,
        "trailing_bytes": trailing if trailing else (gaps[-1]["length"] if gaps and gaps[-1]["kind"] == "gap" and gaps[-1]["start"] + gaps[-1]["length"] == len(data) else 0),
        "crc_errors": crc_errors,
        "continued_pages": sum(1 for p in pages if p["header_type"] & 0x01),
        "sha256": sha256_file(path),
        "pages": [
            {
                "offset": p["offset"],
                "size": p["size"],
                "sequence": p["sequence"],
                "granule": p["granule"],
                "crc_ok": p["crc_ok"],
            }
            for p in pages
        ],
    }


# --- JPEG / ISOBMFF helpers for phase 4 fixtures ---

def read_jpeg(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    eoi = data.rfind(b"\xff\xd9")
    # first EOI after SOS is the structural end; search sequentially
    i = 2
    first_eoi = None
    while i < len(data) - 1:
        if data[i] == 0xFF and data[i + 1] == 0xD9:
            first_eoi = i
            break
        i += 1
    trailing = 0
    eoi_end = None
    if first_eoi is not None:
        eoi_end = first_eoi + 2
        trailing = len(data) - eoi_end
    return {
        "file_size": len(data),
        "first_eoi_offset": first_eoi,
        "trailing_after_eoi": trailing,
        "sha256": sha256_file(path),
        "last_eoi_offset": eoi,
        "eoi_end": eoi_end,
    }


def read_isobmff(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    size = len(data)
    offset = 0
    boxes = []
    unrecognized = []
    oversize = []
    while offset + 8 <= size:
        box_size, box_type = struct.unpack(">I4s", data[offset : offset + 8])
        header = 8
        if box_size == 1:
            if offset + 16 > size:
                unrecognized.append({"start": offset, "length": size - offset})
                break
            box_size = struct.unpack(">Q", data[offset + 8 : offset + 16])[0]
            header = 16
        elif box_size == 0:
            box_size = size - offset
        name = box_type.decode("latin-1", errors="replace")
        if box_size < header:
            unrecognized.append({"start": offset, "length": size - offset})
            break
        if offset + box_size > size:
            oversize.append({"offset": offset, "declared": box_size, "file_size": size})
            boxes.append({"type": name, "offset": offset, "size": box_size, "truncated": True})
            unrecognized.append({"start": offset, "length": size - offset})
            break
        boxes.append({"type": name, "offset": offset, "size": box_size, "truncated": False})
        offset += box_size
    if offset < size and not unrecognized:
        unrecognized.append({"start": offset, "length": size - offset})
    return {
        "file_size": size,
        "boxes": boxes,
        "unrecognized": unrecognized,
        "oversize": oversize,
        "sha256": sha256_file(path),
    }


def dump_golden(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
