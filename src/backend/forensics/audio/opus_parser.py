# -*- coding: utf-8 -*-
"""Parser estrutural Ogg/Opus (RFC 3533, RFC 6716, RFC 7845)."""

from __future__ import annotations

import mmap
import os
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

PARSER_VERSION = "2.0.0"
SCHEMA_VERSION = 2
ProgressCb = Optional[Callable[[int, str], None]]


def _ogg_crc_table() -> List[int]:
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
    """CRC Ogg: poly 0x04C11DB7, init 0, sem reflexao, sem XOR final."""
    crc = 0
    for byte in data:
        crc = ((crc << 8) ^ _OGG_CRC_TABLE[((crc >> 24) ^ byte) & 0xFF]) & 0xFFFFFFFF
    return crc


def _signed_granule(raw: int) -> int:
    return -1 if raw == 0xFFFFFFFFFFFFFFFF else raw


def load_opus_signatures() -> Dict[str, Any]:
    """Carrega a base versionada. Assinatura sem amostra permanece não validada."""
    try:
        from core.reference_data.paths import project_root

        root = project_root()
    except Exception:
        root = Path(__file__).resolve().parents[4]
    path = root / "reference_data" / "container_signatures" / "opus.yaml"
    if not path.is_file():
        return {"signatures_version": None, "signatures": []}
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    signatures = []
    for item in data.get("signatures") or []:
        sample_count = int(item.get("sample_count") or 0)
        documented = bool(item.get("validated")) and sample_count > 0 and item.get("responsible")
        signatures.append({**item, "validated": documented})
    return {
        "signatures_version": data.get("signatures_version"),
        "signatures": signatures,
        "path": "reference_data/container_signatures/opus.yaml",
    }


@dataclass
class OggPage:
    offset: int
    version: int
    header_type: int
    granule_position: int
    serial_number: int
    page_sequence: int
    checksum: int
    segments: List[int]
    data: bytes
    crc_computed: int = 0
    crc_ok: bool = True

    @property
    def is_bos(self) -> bool:
        return bool(self.header_type & 0x02)

    @property
    def is_eos(self) -> bool:
        return bool(self.header_type & 0x04)

    @property
    def is_continued(self) -> bool:
        return bool(self.header_type & 0x01)

    @property
    def total_size(self) -> int:
        body = len(self.data) if self.data else sum(self.segments)
        return 27 + len(self.segments) + body


@dataclass
class OpusIDHeader:
    version: int
    channels: int
    pre_skip: int
    input_sample_rate: int
    output_gain: int
    channel_mapping: int
    stream_count: Optional[int] = None
    coupled_count: Optional[int] = None
    channel_map: Optional[List[int]] = None

    def get_output_gain_db(self) -> float:
        return self.output_gain / 256.0

    def get_channel_description(self) -> str:
        if self.channels == 1:
            return "Mono"
        if self.channels == 2:
            return "Stereo"
        return f"{self.channels} canais"

    def get_sample_rate_description(self) -> str:
        if self.input_sample_rate == 0:
            return "48000 Hz (padrão)"
        return f"{self.input_sample_rate} Hz"


@dataclass
class OpusCommentHeader:
    vendor: str
    comments: Dict[str, str]
    comments_ordered: List[Dict[str, str]] = field(default_factory=list)


@dataclass
class OpusTOCByte:
    toc_value: int
    config: int
    stereo: bool
    frame_count_code: int

    def get_mode(self) -> str:
        if self.config < 12:
            return "SILK-only"
        if self.config < 16:
            return "Hybrid (SILK+CELT)"
        return "CELT-only"

    def get_bandwidth(self) -> str:
        config = self.config
        if 0 <= config <= 3:
            return "Narrowband (8 kHz)"
        if 4 <= config <= 7:
            return "Mediumband (12 kHz)"
        if 8 <= config <= 11:
            return "Wideband (16 kHz)"
        if 12 <= config <= 13:
            return "Super-wideband (24 kHz)"
        if 14 <= config <= 15:
            return "Fullband (48 kHz)"
        if 16 <= config <= 19:
            return "Narrowband (8 kHz)"
        if 20 <= config <= 23:
            return "Wideband (16 kHz)"
        if 24 <= config <= 27:
            return "Super-wideband (24 kHz)"
        if 28 <= config <= 31:
            return "Fullband (48 kHz)"
        return "Unknown"

    def get_frame_count(self) -> str:
        codes = {
            0: "1 frame",
            1: "2 frames (igual tamanho)",
            2: "2 frames (tamanhos diferentes)",
            3: "Código arbitrário (vários frames)",
        }
        return codes.get(self.frame_count_code, "Unknown")


def opus_packet_samples(packet: bytes) -> int:
    if not packet:
        return 0
    toc = packet[0]
    config = (toc >> 3) & 0x1F
    code = toc & 0x03
    if config < 12:
        frame = [480, 960, 1920, 2880][config % 4]
    elif config < 16:
        frame = 480 if (config % 2 == 0) else 960
    else:
        frame = [120, 240, 480, 960][config % 4]
    if code == 0:
        frames = 1
    elif code in (1, 2):
        frames = 2
    else:
        if len(packet) < 2:
            return 0
        frames = packet[1] & 0x3F
    return min(frames * frame, 5760)


class OggOpusAnalyzer:
    def __init__(self, filepath: str, progress_cb: ProgressCb = None):
        self.filepath = filepath
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Arquivo não encontrado: {filepath}")
        self.filename = os.path.basename(filepath)
        self.filesize = os.path.getsize(filepath)
        self.progress_cb = progress_cb
        self.pages: List[OggPage] = []
        self.id_header: Optional[OpusIDHeader] = None
        self.comment_header: Optional[OpusCommentHeader] = None
        self.toc_analysis: List[OpusTOCByte] = []
        self.packets: List[Dict[str, Any]] = []
        self.warnings: List[str] = []
        self.errors: List[str] = []
        self.findings_v2: List[Dict[str, Any]] = []
        self.regions: List[Dict[str, Any]] = []
        self.coverage: Dict[str, Any] = {}
        self.duration_seconds: Optional[float] = None
        self.first_toc: Optional[int] = None
        self.parser_version = PARSER_VERSION
        self.schema_version = SCHEMA_VERSION

    def _progress(self, offset: int, *, force: bool = False) -> None:
        if not self.progress_cb or not self.filesize:
            return
        now = time.monotonic()
        last_off = getattr(self, "_progress_offset", -1)
        last_t = getattr(self, "_progress_time", 0.0)
        if not force and offset - last_off < (1 << 16) and (now - last_t) < 0.25:
            return
        self._progress_offset = offset
        self._progress_time = now
        pct = min(99, int(100 * offset / self.filesize))
        self.progress_cb(pct, "Varrendo páginas Ogg")

    def _finding(
        self,
        code: str,
        severity: str,
        message: str,
        ranges: Optional[List[List[int]]] = None,
        nature: str = "fact",
        causes: Optional[List[str]] = None,
        validated: bool = True,
    ) -> None:
        item = {
            "code": code,
            "severity": severity,
            "nature": nature,
            "ranges": ranges or [],
            "message": message,
            "possible_causes": causes or [],
            "validated": validated,
        }
        self.findings_v2.append(item)
        if severity == "high":
            self.errors.append(message)
        elif severity in {"medium", "low"}:
            self.warnings.append(message)

    def parse_single_page(self, f) -> Optional[OggPage]:
        """Compatível com audio_probe: lê uma página na posição atual."""
        page, status, _ = self._read_page_at(f, f.tell() if hasattr(f, "tell") else 0, getattr(f, "seek", None) and None)
        if status == "eof":
            return None
        return page

    def _read_page_at(self, data, offset: int, _unused=None):
        if hasattr(data, "read") and hasattr(data, "seek") and not isinstance(data, (bytes, bytearray, memoryview, mmap.mmap)):
            # file-like fallback for audio_probe
            f = data
            start = f.tell()
            capture = f.read(4)
            if len(capture) < 4:
                return None, "eof", start
            if capture != b"OggS":
                return None, "invalid", start
            try:
                version = struct.unpack("B", f.read(1))[0]
                header_type = struct.unpack("B", f.read(1))[0]
                granule = _signed_granule(struct.unpack("<Q", f.read(8))[0])
                serial = struct.unpack("<I", f.read(4))[0]
                sequence = struct.unpack("<I", f.read(4))[0]
                checksum = struct.unpack("<I", f.read(4))[0]
                nsegs = struct.unpack("B", f.read(1))[0]
                segments = [struct.unpack("B", f.read(1))[0] for _ in range(nsegs)]
            except struct.error:
                return None, "truncated", start
            body_len = sum(segments)
            body = f.read(body_len)
            if len(body) < body_len:
                return None, "truncated", start
            page_bytes = (
                b"OggS"
                + struct.pack("<B", version)
                + struct.pack("<B", header_type)
                + struct.pack("<Q", granule & 0xFFFFFFFFFFFFFFFF)
                + struct.pack("<I", serial)
                + struct.pack("<I", sequence)
                + struct.pack("<I", 0)
                + struct.pack("<B", nsegs)
                + bytes(segments)
                + body
            )
            computed = ogg_crc(page_bytes)
            page = OggPage(
                offset=start,
                version=version,
                header_type=header_type,
                granule_position=granule,
                serial_number=serial,
                page_sequence=sequence,
                checksum=checksum,
                segments=segments,
                data=body,
                crc_computed=computed,
                crc_ok=computed == checksum,
            )
            return page, "ok", start

        buf = data
        size = len(buf)
        if offset >= size:
            return None, "eof", offset
        if offset + 27 > size:
            return None, "truncated", offset
        if buf[offset : offset + 4] != b"OggS":
            return None, "invalid", offset
        version = buf[offset + 4]
        header_type = buf[offset + 5]
        granule = _signed_granule(struct.unpack("<Q", buf[offset + 6 : offset + 14])[0])
        serial = struct.unpack("<I", buf[offset + 14 : offset + 18])[0]
        sequence = struct.unpack("<I", buf[offset + 18 : offset + 22])[0]
        checksum = struct.unpack("<I", buf[offset + 22 : offset + 26])[0]
        nsegs = buf[offset + 26]
        header_len = 27 + nsegs
        if offset + header_len > size:
            return None, "truncated", offset
        segments = list(buf[offset + 27 : offset + header_len])
        body_len = sum(segments)
        page_end = offset + header_len + body_len
        if page_end > size:
            return None, "truncated", offset
        page_bytes = bytearray(buf[offset:page_end])
        page_bytes[22:26] = b"\x00\x00\x00\x00"
        computed = ogg_crc(bytes(page_bytes))
        page = OggPage(
            offset=offset,
            version=version,
            header_type=header_type,
            granule_position=granule,
            serial_number=serial,
            page_sequence=sequence,
            checksum=checksum,
            segments=segments,
            data=b"",
            crc_computed=computed,
            crc_ok=computed == checksum,
        )
        return page, "ok", page_end

    def parse_all_pages(self, f=None) -> None:
        self.pages = []
        self.regions = []
        with open(self.filepath, "rb") as handle:
            if self.filesize == 0:
                self.coverage = {
                    "scanned_bytes": 0,
                    "recognized_bytes": 0,
                    "unrecognized_bytes": 0,
                    "complete": True,
                    "stop_reason": None,
                }
                return
            mm = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
            try:
                self._scan_mmap(mm)
            finally:
                mm.close()

    def _scan_mmap(self, mm: mmap.mmap) -> None:
        size = self.filesize
        offset = 0
        recognized = 0
        self._progress(0, force=True)
        while offset < size:
            self._progress(offset)
            page, status, end = self._read_page_at(mm, offset)
            if status == "ok" and page is not None:
                self.pages.append(page)
                kind = "ogg_pages"
                self.regions.append(
                    {"start": offset, "length": page.total_size, "kind": kind, "status": "recognized"}
                )
                recognized += page.total_size
                if not page.crc_ok:
                    self._finding(
                        "OGG_CRC",
                        "high",
                        f"CRC da página em {page.offset} não confere: gravado {page.checksum}, calculado {page.crc_computed}",
                        [[page.offset, page.total_size]],
                        causes=["byte alterado", "página regravada sem CRC", "corrupção"],
                    )
                offset = page.offset + page.total_size
                continue
            if status == "truncated":
                length = size - offset
                self.regions.append(
                    {"start": offset, "length": length, "kind": "truncated", "status": "unrecognized"}
                )
                self._finding(
                    "OGG_TRUNCATED",
                    "medium",
                    f"Página incompleta a partir do byte {offset}",
                    [[offset, length]],
                )
                offset = size
                break
            # invalid: gap until next OggS whose CRC matches, else next OggS with reservation
            nxt = mm.find(b"OggS", offset + 1)
            chosen = None
            chosen_end = None
            search = nxt
            while search != -1:
                cand, cand_status, cand_end = self._read_page_at(mm, search)
                if cand_status == "ok" and cand is not None and cand.crc_ok:
                    chosen, chosen_end = cand, cand_end
                    break
                if cand_status == "ok" and cand is not None and chosen is None:
                    chosen, chosen_end = cand, cand_end
                search = mm.find(b"OggS", search + 1)
            gap_end = chosen.offset if chosen is not None else size
            if gap_end > offset:
                kind = "trailing" if chosen is None and self.pages else "gap"
                code = "OGG_TRAILING" if kind == "trailing" else "OGG_GAP"
                self.regions.append(
                    {"start": offset, "length": gap_end - offset, "kind": kind, "status": "unrecognized"}
                )
                self._finding(
                    code,
                    "high",
                    f"{gap_end - offset} bytes não reconhecidos a partir de {offset}",
                    [[offset, gap_end - offset]],
                    causes=["dados anexados", "inserção", "corrupção", "formato proprietário"],
                )
            if chosen is None:
                offset = size
                break
            offset = chosen.offset
        self._finalize_regions(recognized)

    def _finalize_regions(self, recognized: int) -> None:
        # merge adjacent recognized pages into one region for the contract sample style
        merged: List[Dict[str, Any]] = []
        for region in self.regions:
            if (
                merged
                and region["status"] == merged[-1]["status"]
                and region["kind"] == merged[-1]["kind"]
                and merged[-1]["start"] + merged[-1]["length"] == region["start"]
            ):
                merged[-1]["length"] += region["length"]
            else:
                merged.append(dict(region))
        if not merged and self.filesize:
            merged = [{"start": 0, "length": self.filesize, "kind": "unrecognized", "status": "unrecognized"}]
        self.regions = merged
        scanned = sum(r["length"] for r in self.regions)
        unrecognized = sum(r["length"] for r in self.regions if r["status"] != "recognized")
        self.coverage = {
            "scanned_bytes": scanned,
            "recognized_bytes": recognized,
            "unrecognized_bytes": unrecognized,
            "complete": scanned == self.filesize,
            "stop_reason": None if scanned == self.filesize else "varredura incompleta",
        }

    def _bytes_from_ranges(self, mm, ranges: List[List[int]], limit: Optional[int] = None) -> bytes:
        out = bytearray()
        for start, length in ranges:
            take = length if limit is None else min(length, max(0, limit - len(out)))
            if take <= 0:
                break
            out.extend(mm[start : start + take])
            if limit is not None and len(out) >= limit:
                break
        return bytes(out)

    def _reassemble_packets(self) -> None:
        self.packets = []
        ranges: List[List[int]] = []
        open_packet = False
        handle = None
        mm = None
        try:
            if self.filesize:
                handle = open(self.filepath, "rb")
                mm = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
            for page in self.pages:
                body_off = page.offset + 27 + len(page.segments)
                pos = 0
                if page.is_continued and not open_packet and ranges:
                    open_packet = True
                for seg in page.segments:
                    abs_start = body_off + pos
                    if seg:
                        ranges.append([abs_start, seg])
                    open_packet = True
                    pos += seg
                    if seg < 255:
                        if mm is not None and len(self.packets) < 2:
                            payload = self._bytes_from_ranges(mm, ranges)
                        elif mm is not None:
                            payload = self._bytes_from_ranges(mm, ranges, 8)
                        else:
                            payload = b""
                        self.packets.append({"data": payload, "ranges": ranges})
                        ranges = []
                        open_packet = False
        finally:
            if mm is not None:
                mm.close()
            if handle is not None:
                handle.close()
        if ranges:
            self.packets.append({"data": b"", "ranges": ranges, "incomplete": True})
            self._finding(
                "OGG_TRUNCATED",
                "medium",
                "Pacote incompleto no fim do fluxo",
                ranges,
            )
        prev_continues = False
        for i, page in enumerate(self.pages):
            if page.is_continued != prev_continues:
                self._finding(
                    "OGG_CONT_FLAG",
                    "medium",
                    f"Flag de continuação da página {i} não condiz com os segmentos anteriores",
                    [[page.offset, page.total_size]],
                )
            prev_continues = bool(page.segments) and page.segments[-1] == 255

    def parse_id_header(self) -> Optional[OpusIDHeader]:
        if not self.packets and self.pages:
            self._reassemble_packets()
        if not self.packets:
            if self.pages and self.pages[0].data:
                payload = self.pages[0].data
            elif self.pages:
                self._reassemble_packets()
                payload = self.packets[0]["data"] if self.packets else b""
            else:
                self.errors.append("Nenhuma página Ogg encontrada")
                return None
        else:
            payload = self.packets[0]["data"]
        if not self.pages[0].is_bos:
            self.errors.append("Primeira página não tem flag BOS")
        if not payload.startswith(b"OpusHead") or len(payload) < 19:
            self.errors.append("Primeiro pacote não contém OpusHead válido")
            return None
        version = payload[8]
        channels = payload[9]
        pre_skip = struct.unpack("<H", payload[10:12])[0]
        input_sample_rate = struct.unpack("<I", payload[12:16])[0]
        output_gain = struct.unpack("<h", payload[16:18])[0]
        channel_mapping = payload[18]
        self.id_header = OpusIDHeader(
            version=version,
            channels=channels,
            pre_skip=pre_skip,
            input_sample_rate=input_sample_rate,
            output_gain=output_gain,
            channel_mapping=channel_mapping,
        )
        if channel_mapping == 0:
            if channels not in (1, 2):
                self._finding(
                    "OPUS_MAPPING",
                    "medium",
                    f"Família de mapeamento 0 com {channels} canais",
                    self.packets[0].get("ranges") if self.packets else [],
                )
        elif channel_mapping in (1, 255):
            needed = 21 + channels
            if len(payload) < needed:
                self._finding(
                    "OPUS_MAPPING",
                    "medium",
                    "Tabela de mapeamento de canais incompleta",
                    self.packets[0].get("ranges") if self.packets else [],
                )
            else:
                stream_count = payload[19]
                coupled_count = payload[20]
                channel_map = list(payload[21 : 21 + channels])
                self.id_header.stream_count = stream_count
                self.id_header.coupled_count = coupled_count
                self.id_header.channel_map = channel_map
                coded = stream_count + coupled_count
                invalid = (
                    stream_count < 1
                    or coupled_count > stream_count
                    or any(item != 255 and item >= coded for item in channel_map)
                )
                if invalid:
                    self._finding(
                        "OPUS_MAPPING",
                        "medium",
                        "Tabela de mapeamento de canais inconsistente",
                        self.packets[0].get("ranges") if self.packets else [],
                    )
        else:
            self._finding(
                "OPUS_MAPPING",
                "info",
                f"Família de mapeamento {channel_mapping} reservada; tabela adicional não definida pela RFC 7845",
                self.packets[0].get("ranges") if self.packets else [],
            )
        return self.id_header

    def parse_comment_header(self) -> Optional[OpusCommentHeader]:
        if len(self.packets) < 2:
            self.errors.append("Pacote OpusTags não encontrado")
            return None
        payload = self.packets[1]["data"]
        if not payload.startswith(b"OpusTags"):
            self.errors.append("Segundo pacote não contém OpusTags")
            return None
        offset = 8
        if offset + 4 > len(payload):
            self.errors.append("OpusTags: vendor string truncada")
            return None
        vendor_length = struct.unpack("<I", payload[offset : offset + 4])[0]
        offset += 4
        if vendor_length > 1_000_000 or offset + vendor_length > len(payload):
            self.errors.append("OpusTags: vendor string truncada")
            return None
        vendor = payload[offset : offset + vendor_length].decode("utf-8", errors="replace")
        offset += vendor_length
        if offset + 4 > len(payload):
            self.errors.append("OpusTags: contador de comentários truncado")
            return None
        count = struct.unpack("<I", payload[offset : offset + 4])[0]
        offset += 4
        comments: Dict[str, str] = {}
        ordered: List[Dict[str, str]] = []
        for i in range(min(count, 10000)):
            if offset + 4 > len(payload):
                self.warnings.append(f"OpusTags: comentário {i+1} truncado")
                break
            length = struct.unpack("<I", payload[offset : offset + 4])[0]
            offset += 4
            if length > 1_000_000 or offset + length > len(payload):
                self.warnings.append(f"OpusTags: comentário {i+1} truncado")
                break
            text = payload[offset : offset + length].decode("utf-8", errors="replace")
            offset += length
            if "=" in text:
                tag, value = text.split("=", 1)
                ordered.append({"tag": tag, "value": value})
                comments[tag.upper()] = value
            else:
                ordered.append({"tag": f"_UNKNOWN_{i}", "value": text})
                comments[f"_UNKNOWN_{i}"] = text
        self.comment_header = OpusCommentHeader(vendor=vendor, comments=comments, comments_ordered=ordered)
        return self.comment_header

    def analyze_serial_number(self) -> Dict[str, Any]:
        if not self.pages:
            return {}
        serial = self.pages[0].serial_number
        result = {
            "serial_number": serial,
            "serial_hex": f"0x{serial:08X}",
            "platform_signature": None,
            "confidence": "insuficiente",
            "validated": False,
            "note": "Assinatura não validada; valor isolado não eleva confiança.",
        }
        base = load_opus_signatures()
        matched = None
        for item in base.get("signatures") or []:
            features = item.get("features") or {}
            if features.get("serial_number") == serial:
                matched = item
                break
        if matched and not matched.get("validated"):
            result["platform_signature"] = (
                f"compatível com {matched.get('platform')} (não validada)"
            )
        elif matched:
            result["platform_signature"] = f"compatível com {matched.get('platform')}"
            result["validated"] = True
        elif serial == 0:
            result["platform_signature"] = "compatível com WhatsApp Android (não validada)"
        elif serial == 100:
            result["platform_signature"] = "compatível com WhatsApp iOS (não validada)"
        else:
            result["platform_signature"] = "serial sem correspondência validada"
        result["signatures_version"] = base.get("signatures_version")
        return result

    def validate_structure(self) -> None:
        if not self.pages:
            return
        current_serial = self.pages[0].serial_number
        expected_seq = self.pages[0].page_sequence
        for i, page in enumerate(self.pages):
            if page.serial_number != current_serial:
                self._finding(
                    "OGG_SERIAL",
                    "high",
                    f"Novo fluxo lógico: serial {current_serial:08X} -> {page.serial_number:08X} na página {i}",
                    [[page.offset, page.total_size]],
                    causes=["arquivo encadeado", "concatenação"],
                )
                current_serial = page.serial_number
                expected_seq = page.page_sequence
            if page.page_sequence != expected_seq:
                self._finding(
                    "OGG_SEQ",
                    "high",
                    f"Quebra de sequência na página {i}: esperado {expected_seq}, encontrado {page.page_sequence}",
                    [[page.offset, page.total_size]],
                )
            expected_seq = page.page_sequence + 1
        prev_granule = -1
        for i, page in enumerate(self.pages):
            if page.granule_position == -1:
                continue
            if prev_granule != -1 and page.granule_position < prev_granule and page.serial_number == self.pages[i - 1].serial_number:
                self._finding(
                    "OPUS_GRANULE_BACK",
                    "high",
                    f"Granule recua na página {i}: {prev_granule} -> {page.granule_position}",
                    [[page.offset, page.total_size]],
                )
            prev_granule = page.granule_position
        eos_count = sum(1 for p in self.pages if p.is_eos)
        if eos_count == 0:
            self._finding(
                "OPUS_NO_EOS",
                "info",
                "Fluxo sem marca de fim (EOS)",
                [],
                causes=["gravação interrompida"],
            )

    def analyze_audio_packets(self) -> None:
        self.toc_analysis = []
        audio_index = 0
        prev_mode = None
        for pkt in self.packets:
            payload = pkt["data"]
            if payload.startswith(b"OpusHead") or payload.startswith(b"OpusTags"):
                continue
            if not payload:
                continue
            toc_byte = payload[0]
            toc = OpusTOCByte(
                toc_value=toc_byte,
                config=(toc_byte >> 3) & 0x1F,
                stereo=bool((toc_byte >> 2) & 0x01),
                frame_count_code=toc_byte & 0x03,
            )
            self.toc_analysis.append(toc)
            if audio_index == 0:
                self.first_toc = toc_byte
                prev_mode = (toc.get_mode(), toc.get_bandwidth())
            else:
                mode = (toc.get_mode(), toc.get_bandwidth())
                if mode != prev_mode:
                    self.findings_v2.append(
                        {
                            "code": "OPUS_MODE_CHANGE",
                            "severity": "info",
                            "nature": "fact",
                            "ranges": pkt.get("ranges") or [],
                            "message": f"Mudança de modo/largura de banda para {mode[0]} / {mode[1]}",
                            "possible_causes": ["adaptação legítima do codificador"],
                            "validated": True,
                        }
                    )
                    prev_mode = mode
            audio_index += 1

    def calculate_duration(self) -> Optional[float]:
        if not self.pages:
            return None
        last_granule = None
        for page in reversed(self.pages):
            if page.granule_position not in (0, -1):
                last_granule = page.granule_position
                break
        if last_granule is None:
            return None
        pre_skip = self.id_header.pre_skip if self.id_header else 0
        self.duration_seconds = max(0, last_granule - pre_skip) / 48000.0
        return self.duration_seconds

    def identify_origin(self) -> Dict[str, Any]:
        origin = {
            "vendor": self.comment_header.vendor if self.comment_header else None,
            "encoder_type": "Desconhecido",
            "likely_source": "Desconhecido",
            "confidence": "insuficiente",
            "platform_hint": None,
            "favorable": [],
            "contrary": [],
            "reference": "reference_data/container_signatures/opus.yaml",
            "validated": False,
        }
        vendor = (origin["vendor"] or "").lower()
        serial = self.pages[0].serial_number if self.pages else None
        pre_skip = self.id_header.pre_skip if self.id_header else None
        base = load_opus_signatures()
        origin["signatures_version"] = base.get("signatures_version")
        for item in base.get("signatures") or []:
            features = item.get("features") or {}
            mark = "" if item.get("validated") else " (não validado)"
            if features.get("vendor_contains") and features["vendor_contains"] in vendor:
                origin["favorable"].append(f"vendor contém {features['vendor_contains']}{mark}")
                origin["encoder_type"] = str(item.get("platform") or "WhatsApp")
            if "pre_skip" in features and pre_skip == features.get("pre_skip"):
                origin["favorable"].append(f"pre-skip {pre_skip}{mark}")
            if "serial_number" in features and serial == features.get("serial_number"):
                origin["favorable"].append(f"serial {serial}{mark}")
        if not base.get("signatures"):
            if "whatsapp" in vendor:
                origin["favorable"].append("vendor contém whatsapp")
                origin["encoder_type"] = "WhatsApp"
            if pre_skip == 104:
                origin["favorable"].append("pre-skip 104 (não validado)")
            if serial == 0:
                origin["favorable"].append("serial 0 (não validado)")
            if serial == 100:
                origin["favorable"].append("serial 100 (não validado)")
        if origin["favorable"]:
            origin["confidence"] = "compatível"
            origin["likely_source"] = "compatível com origem declarada; assinatura não validada"
            origin["platform_hint"] = "compatível com; confiança insuficiente sem amostra documentada"
        origin["contrary"].append("assinaturas de plataforma ainda não validadas com amostras")
        return origin

    def generate_report(self) -> str:
        lines = []
        lines.append("=" * 80)
        lines.append("RELATÓRIO - ANÁLISE DE ARQUIVO OGG/OPUS")
        lines.append("=" * 80)
        lines.append(f"Arquivo: {self.filename}")
        lines.append(f"Tamanho: {self.filesize:,} bytes")
        lines.append(f"Versão do parser: {self.parser_version}")
        lines.append(f"Páginas Ogg: {len(self.pages)}")
        if self.duration_seconds is not None:
            lines.append(f"Duração: {self.duration_seconds:.2f} s")
        cov = self.coverage or {}
        lines.append(
            f"Cobertura: examinados {cov.get('scanned_bytes', 0)} / {self.filesize} bytes; "
            f"reconhecidos {cov.get('recognized_bytes', 0)}; "
            f"não reconhecidos {cov.get('unrecognized_bytes', 0)}"
        )
        if self.id_header:
            lines.append(
                f"OpusHead: {self.id_header.channels} canal(is), pre-skip {self.id_header.pre_skip}, "
                f"{self.id_header.get_sample_rate_description()}"
            )
            if self.id_header.channel_mapping:
                lines.append(
                    f"Mapeamento: família {self.id_header.channel_mapping}, "
                    f"fluxos {self.id_header.stream_count}, acoplados {self.id_header.coupled_count}, "
                    f"tabela {self.id_header.channel_map}"
                )
        if self.comment_header:
            lines.append(f"Vendor: {self.comment_header.vendor}")
            for item in self.comment_header.comments_ordered:
                lines.append(f"  {item['tag']} = {item['value']}")
        origin = self.identify_origin()
        lines.append(f"Origem: {origin['confidence']} — {origin.get('platform_hint') or origin['likely_source']}")
        if self.toc_analysis:
            first = self.toc_analysis[0]
            lines.append(
                f"TOC inicial: 0x{first.toc_value:02X} {first.get_mode()} {first.get_bandwidth()}"
            )
            lines.append(f"Pacotes de áudio: {len(self.toc_analysis)}")
        for finding in self.findings_v2:
            lines.append(f"[{finding['severity']}] {finding['code']}: {finding['message']}")
        lines.append("")
        lines.append("[CONCLUSÃO]")
        if not cov.get("complete"):
            pct = (100.0 * cov.get("scanned_bytes", 0) / self.filesize) if self.filesize else 0.0
            lines.append(
                f"Análise parcial: {pct:.1f}% do arquivo examinado. Não é possível concluir sobre o restante."
            )
        elif any(f["severity"] == "high" for f in self.findings_v2):
            lines.append("Há fatos estruturais de severidade alta. Isso não conclui fraude por si.")
        else:
            lines.append(
                "Todos os bytes foram examinados. Nenhuma das verificações listadas encontrou inconsistência. "
                "Isso não exclui edição prévia."
            )
        return "\n".join(lines)

    def analyze(self) -> str:
        self.warnings = []
        self.errors = []
        self.findings_v2 = []
        self.parse_all_pages()
        self._reassemble_packets()
        self.parse_id_header()
        self.parse_comment_header()
        self.validate_structure()
        self.analyze_audio_packets()
        self.calculate_duration()
        if self.progress_cb:
            self.progress_cb(100, "Parser Opus concluído")
        return self.generate_report()
