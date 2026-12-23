# -*- coding: utf-8 -*-
"""Extracted from Analise MP3.ipynb"""

# --- Cell 0 ---
import mmap
import os
import struct
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple


def mpeg_crc16(data: bytes) -> int:
    """CRC-16 MPEG: poly 0x8005, init 0xFFFF, sem reflexao."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x8005) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc

PARSER_VERSION = "2.0.0"
SCHEMA_VERSION = 2
FRAME_SAMPLE_LIMIT = 32
ProgressCb = Optional[Callable[[int, str], None]]


@dataclass
class FrameInfo:
    """Informações extraídas de um frame MP3"""
    offset: int
    version: str
    layer: str
    bitrate: int
    samplerate: int
    channel: str
    size: int
    padding: int
    protection: bool


class FrameLog:
    """Contagens agregadas. Não guarda um objeto por quadro."""

    def __init__(self) -> None:
        self.count = 0
        self.sample: List[FrameInfo] = []
        self.example_by_version: Dict[str, FrameInfo] = {}
        self.bitrates: set[int] = set()
        self.versions: set[str] = set()
        self.samplerates: set[int] = set()
        self.channels: set[str] = set()
        self.channel_counts: set[int] = set()

    def add(self, frame: FrameInfo) -> None:
        self.count += 1
        if len(self.sample) < FRAME_SAMPLE_LIMIT:
            self.sample.append(frame)
        self.example_by_version.setdefault(frame.version, frame)
        self.bitrates.add(frame.bitrate)
        self.versions.add(frame.version)
        self.samplerates.add(frame.samplerate)
        self.channels.add(frame.channel)
        self.channel_counts.add(1 if frame.channel == "Mono" else 2)

    def __len__(self) -> int:
        return self.count

    def __bool__(self) -> bool:
        return self.count > 0

    def __getitem__(self, key):
        if isinstance(key, slice):
            start, stop, step = key.indices(len(self.sample))
            if step != 1 or (key.stop is not None and key.stop > len(self.sample) and self.count > len(self.sample)):
                raise IndexError("somente a amostra retida dos quadros está disponível")
            return self.sample[key]
        if key < 0:
            key += self.count
        if 0 <= key < len(self.sample):
            return self.sample[key]
        raise IndexError("quadro fora da amostra retida")


def _merge_region(regions: List[Dict[str, Any]], region: Dict[str, Any]) -> None:
    if (
        regions
        and region["status"] == regions[-1]["status"]
        and region["kind"] == regions[-1]["kind"]
        and regions[-1]["start"] + regions[-1]["length"] == region["start"]
    ):
        regions[-1]["length"] += region["length"]
        return
    regions.append(dict(region))


class MP3Analyzer:
    """Analisador forense de arquivos MP3"""
    
    # Tabelas de decodificação MPEG
    VERSIONS = {0: "2.5", 2: "2", 3: "1"}
    LAYERS = {1: "III", 2: "II", 3: "I"}
    
    # Bitrates em kbps para MPEG-1 Layer III
    BITRATES_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 
                      160, 192, 224, 256, 320, 0]
    BITRATES_V1_L2 = [0, 32, 48, 56, 64, 80, 96, 112, 128, 160,
                      192, 224, 256, 320, 384, 0]
    BITRATES_V1_L1 = [0, 32, 64, 96, 128, 160, 192, 224, 256, 288,
                      320, 352, 384, 416, 448, 0]
    
    # Bitrates para MPEG-2/2.5 Layer III
    BITRATES_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 
                      96, 112, 128, 144, 160, 0]
    BITRATES_V2_L2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80,
                      96, 112, 128, 144, 160, 0]
    BITRATES_V2_L1 = [0, 32, 48, 56, 64, 80, 96, 112, 128, 144,
                      160, 176, 192, 224, 256, 0]
    
    # Sample rates para MPEG-1
    SAMPLERATES_V1 = [44100, 48000, 32000, 0]
    
    # Sample rates para MPEG-2
    SAMPLERATES_V2 = [22050, 24000, 16000, 0]
    
    # Sample rates para MPEG-2.5
    SAMPLERATES_V25 = [11025, 12000, 8000, 0]
    
    # Modos de canal
    CHANNELS = {
        0: "Stereo",
        1: "Joint Stereo",
        2: "Dual Channel",
        3: "Mono"
    }
    
    # Gêneros ID3v1
    GENRES = [
        "Blues", "Classic Rock", "Country", "Dance", "Disco", "Funk", "Grunge",
        "Hip-Hop", "Jazz", "Metal", "New Age", "Oldies", "Other", "Pop", "R&B",
        "Rap", "Reggae", "Rock", "Techno", "Industrial", "Alternative", "Ska",
        "Death Metal", "Pranks", "Soundtrack", "Euro-Techno", "Ambient",
        "Trip-Hop", "Vocal", "Jazz+Funk", "Fusion", "Trance", "Classical",
        "Instrumental", "Acid", "House", "Game", "Sound Clip", "Gospel", "Noise",
        "AlternRock", "Bass", "Soul", "Punk", "Space", "Meditative",
        "Instrumental Pop", "Instrumental Rock", "Ethnic", "Gothic", "Darkwave",
        "Techno-Industrial", "Electronic", "Pop-Folk", "Eurodance", "Dream",
        "Southern Rock", "Comedy", "Cult", "Gangsta", "Top 40", "Christian Rap",
        "Pop/Funk", "Jungle", "Native American", "Cabaret", "New Wave",
        "Psychadelic", "Rave", "Showtunes", "Trailer", "Lo-Fi", "Tribal",
        "Acid Punk", "Acid Jazz", "Polka", "Retro", "Musical", "Rock & Roll",
        "Hard Rock"
    ]
    
    def __init__(self, filepath: str, progress_cb: ProgressCb = None):
        """
        Inicializa o analisador
        
        Args:
            filepath: Caminho para o arquivo MP3
        """
        self.filepath = filepath
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Arquivo não encontrado: {filepath}")
        
        self.filename = os.path.basename(filepath)
        self.filesize = os.path.getsize(filepath)
        self.progress_cb = progress_cb
        self.frames = FrameLog()
        self._audio_frame_count = 0
        self._audio_bytes = 0
        self.id3v1: Optional[Dict] = None
        self.id3v2: Optional[Dict] = None
        self.vbr_header: Optional[Dict] = None
        self.audio_start = 0
        self.audio_end = 0
        self.findings_v2: List[Dict[str, Any]] = []
        self.regions: List[Dict[str, Any]] = []
        self.coverage: Dict[str, Any] = {}
        self.gaps: List[Dict[str, Any]] = []
        self.truncated: Optional[Dict[str, Any]] = None
        self.duration_structural: Optional[float] = None
        self.duration_adjusted: Optional[float] = None
        self.apev2: Optional[Dict[str, Any]] = None
        self.lyrics3: Optional[Dict[str, Any]] = None
        self.id3v2_trailing: Optional[Dict[str, Any]] = None
        self.parser_version = PARSER_VERSION
        self.schema_version = SCHEMA_VERSION
        self._progress_offset = -1
        self._progress_time = 0.0

    def _progress(self, offset: int, *, force: bool = False) -> None:
        if not self.progress_cb or not self.filesize:
            return
        now = time.monotonic()
        if not force and offset - self._progress_offset < (1 << 16) and (now - self._progress_time) < 0.25:
            return
        self._progress_offset = offset
        self._progress_time = now
        pct = min(99, int(100 * offset / self.filesize))
        self.progress_cb(pct, "Varrendo quadros MP3")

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
        self.findings_v2.append(
            {
                "code": code,
                "severity": severity,
                "nature": nature,
                "ranges": ranges or [],
                "message": message,
                "possible_causes": causes or [],
                "validated": validated,
            }
        )
    
    def analyze(self) -> str:
        """
        Realiza análise completa do arquivo
        
        Returns:
            Relatório formatado em texto
        """
        self.findings_v2 = []
        self.frames = FrameLog()
        self._audio_frame_count = 0
        self._audio_bytes = 0
        self.duration_structural = None
        self.gaps = []
        self.truncated = None
        self.duration_adjusted = None
        self.apev2 = None
        self.lyrics3 = None
        self.id3v2_trailing = None
        with open(self.filepath, 'rb') as f:
            self.parse_id3v2(f)
            self.parse_id3v1(f)
            self.parse_frames(f)
        if self.progress_cb:
            self.progress_cb(100, "Parser MP3 concluído")
        return self.generate_report()
    
    def parse_frame_header(self, data: bytes) -> Optional[Dict]:
        """
        Decodifica header de frame MP3 (4 bytes)
        
        Args:
            data: 4 bytes do header
            
        Returns:
            Dicionário com campos decodificados ou None se inválido
        """
        if len(data) < 4:
            return None
        
        # Converter para inteiro de 32 bits (big-endian)
        h = struct.unpack('>I', data)[0]
        
        # Verificar sync word (11 bits mais significativos = 1)
        if (h >> 21) != 0x7FF:
            return None
        
        # Extrair campos bit a bit
        version_bits = (h >> 19) & 3
        layer_bits = (h >> 17) & 3
        protection_bit = (h >> 16) & 1
        bitrate_idx = (h >> 12) & 15
        samplerate_idx = (h >> 10) & 3
        padding_bit = (h >> 9) & 1
        private_bit = (h >> 8) & 1
        channel_mode = (h >> 6) & 3
        mode_extension = (h >> 4) & 3
        copyright_bit = (h >> 3) & 1
        original_bit = (h >> 2) & 1
        emphasis = h & 3
        
        # Validar versão e layer
        if version_bits == 1 or layer_bits == 0:
            return None
        
        version = self.VERSIONS.get(version_bits, "Unknown")
        layer = self.LAYERS.get(layer_bits, "Unknown")
        
        # Selecionar tabelas corretas (Layers I, II e III)
        tables = {
            ("1", "I"): self.BITRATES_V1_L1,
            ("1", "II"): self.BITRATES_V1_L2,
            ("1", "III"): self.BITRATES_V1_L3,
            ("2", "I"): self.BITRATES_V2_L1,
            ("2", "II"): self.BITRATES_V2_L2,
            ("2", "III"): self.BITRATES_V2_L3,
            ("2.5", "I"): self.BITRATES_V2_L1,
            ("2.5", "II"): self.BITRATES_V2_L2,
            ("2.5", "III"): self.BITRATES_V2_L3,
        }
        bitrate_table = tables.get((version, layer))
        if version == "1":
            samplerate_table = self.SAMPLERATES_V1
        elif version == "2":
            samplerate_table = self.SAMPLERATES_V2
        else:
            samplerate_table = self.SAMPLERATES_V25
        
        if not bitrate_table:
            return None
        
        bitrate = bitrate_table[bitrate_idx]
        samplerate = samplerate_table[samplerate_idx]
        
        # Validar bitrate e samplerate
        if bitrate == 0 or samplerate == 0:
            return None
        
        # Calcular tamanho do frame
        if layer == "III":
            # Layer III
            if version == "1":
                frame_size = int(144 * bitrate * 1000 / samplerate) + padding_bit
            else:
                frame_size = int(72 * bitrate * 1000 / samplerate) + padding_bit
        elif layer == "II":
            # Layer II
            frame_size = int(144 * bitrate * 1000 / samplerate) + padding_bit
        else:
            # Layer I
            frame_size = int(12 * bitrate * 1000 / samplerate + padding_bit) * 4
        
        return {
            'version': version,
            'layer': layer,
            'protection': protection_bit == 0,
            'bitrate': bitrate,
            'samplerate': samplerate,
            'padding': padding_bit,
            'channel': self.CHANNELS[channel_mode],
            'size': frame_size,
            'mode_extension': mode_extension,
            'copyright': copyright_bit == 1,
            'original': original_bit == 1
        }
    
    def _id3v2_tag_size(self, mm: mmap.mmap, offset: int) -> int:
        if offset + 10 > self.filesize or mm[offset : offset + 3] != b"ID3":
            return 0
        size = ((mm[offset + 6] & 0x7F) << 21) | ((mm[offset + 7] & 0x7F) << 14) | ((mm[offset + 8] & 0x7F) << 7) | (mm[offset + 9] & 0x7F)
        footer = 10 if (mm[offset + 5] & 0x10) else 0
        total = 10 + size + footer
        if offset + total > self.filesize:
            return 0
        return total

    def _samples_per_frame(self, frame: FrameInfo) -> int:
        if frame.layer == "I":
            return 384
        if frame.layer == "II":
            return 1152
        return 1152 if frame.version == "1" else 576

    def _header_at(self, mm: mmap.mmap, offset: int) -> Optional[Dict]:
        if offset + 4 > self.filesize:
            return None
        return self.parse_frame_header(bytes(mm[offset : offset + 4]))

    def _confirm_sequence(self, mm: mmap.mmap, offset: int, end: int, needed: int = 3) -> bool:
        pos = offset
        first = None
        count = 0
        while count < needed and pos + 4 <= end:
            header = self._header_at(mm, pos)
            if header is None:
                return False
            nxt = pos + header["size"]
            if nxt > end:
                return count > 0 and pos < end
            if first is None:
                first = header
            elif header["version"] != first["version"] or header["layer"] != first["layer"]:
                return False
            pos = nxt
            count += 1
            if pos == end:
                return True
        return count >= needed or (count > 0 and pos == end)

    def _next_confirmed(self, mm: mmap.mmap, start: int, end: int) -> Optional[int]:
        search = start
        while search + 4 <= end:
            ff = mm.find(b"\xff", search, end)
            if ff == -1:
                return None
            if self._header_at(mm, ff) and self._confirm_sequence(mm, ff, end, 3):
                return ff
            header = self._header_at(mm, ff)
            if header and ff + header["size"] > end and ff < end:
                return ff
            search = ff + 1
        return None

    def _looks_like_vbr(self, frame_bytes: bytes, header: Dict) -> Optional[str]:
        if header["version"] == "1":
            side = 17 if header["channel"] == "Mono" else 32
        else:
            side = 9 if header["channel"] == "Mono" else 17
        window = frame_bytes[4 + side : 4 + side + 200]
        for tag in (b"Xing", b"Info", b"VBRI"):
            if tag in window:
                return tag.decode("ascii")
        return None

    def _side_info_size(self, header: Dict) -> int:
        if header["version"] == "1":
            return 17 if header["channel"] == "Mono" else 32
        return 9 if header["channel"] == "Mono" else 17

    def _check_frame_crc(self, mm: mmap.mmap, offset: int, header: Dict) -> None:
        if not header.get("protection"):
            return
        if header.get("layer") != "III":
            return
        side = self._side_info_size(header)
        crc_at = offset + 4
        covered_end = crc_at + 2 + side
        if covered_end > self.filesize or offset + header["size"] > self.filesize:
            return
        stored = struct.unpack(">H", mm[crc_at : crc_at + 2])[0]
        covered = bytes(mm[offset + 2 : offset + 4]) + bytes(mm[crc_at + 2 : covered_end])
        computed = mpeg_crc16(covered)
        if stored != computed:
            self._finding(
                "MP3_CRC_FRAME",
                "medium",
                f"CRC do quadro em {offset} não confere: gravado {stored}, calculado {computed}",
                [[offset, header["size"]]],
                causes=["byte alterado", "quadro regravado sem CRC", "corrupção"],
            )

    def _ape_tag_at_end(self, mm: mmap.mmap, end: int) -> Optional[Dict[str, Any]]:
        if end < 32:
            return None
        footer = bytes(mm[end - 32 : end])
        if footer[:8] != b"APETAGEX":
            return None
        tag_size = struct.unpack("<I", footer[12:16])[0]
        flags = struct.unpack("<I", footer[20:24])[0]
        header_present = bool(flags & 0x80000000)
        total = tag_size + (32 if header_present else 0)
        if total < 32 or total > end:
            return None
        start = end - total
        if header_present and bytes(mm[start : start + 8]) != b"APETAGEX":
            return None
        return {"start": start, "length": total, "kind": "apev2"}

    def _ape_tag_at_start(self, mm: mmap.mmap, start: int, end: int) -> Optional[Dict[str, Any]]:
        if start + 32 > end or bytes(mm[start : start + 8]) != b"APETAGEX":
            return None
        header = bytes(mm[start : start + 32])
        tag_size = struct.unpack("<I", header[12:16])[0]
        flags = struct.unpack("<I", header[20:24])[0]
        if not (flags & 0x20000000):
            return None
        total = 32 + tag_size
        if start + total > end:
            return None
        return {"start": start, "length": total, "kind": "apev2"}

    def _lyrics3_at_end(self, mm: mmap.mmap, end: int) -> Optional[Dict[str, Any]]:
        if end >= 15 and bytes(mm[end - 9 : end]) == b"LYRICS200":
            size_field = bytes(mm[end - 15 : end - 9])
            if size_field.isdigit():
                size = int(size_field)
                total = size + 15
                start = end - total
                if start >= 0 and bytes(mm[start : start + 11]) == b"LYRICSBEGIN":
                    return {"start": start, "length": total, "kind": "lyrics3"}
        if end >= 20 and bytes(mm[end - 9 : end]) == b"LYRICSEND":
            window_start = max(0, end - 5120)
            found = mm.rfind(b"LYRICSBEGIN", window_start, end)
            if found != -1:
                return {"start": found, "length": end - found, "kind": "lyrics3"}
        return None

    def _id3v2_ending_at(self, mm: mmap.mmap, end: int) -> Optional[Dict[str, Any]]:
        search_from = max(0, end - (1 << 20))
        pos = mm.rfind(b"ID3", search_from, end)
        while pos != -1:
            total = self._id3v2_tag_size(mm, pos)
            if total and pos + total == end:
                return {"start": pos, "length": total, "kind": "id3v2"}
            pos = mm.rfind(b"ID3", search_from, pos)
        return None

    def parse_frames(self, f) -> None:
        """Percorre toda a região de áudio, registrando lacunas e truncamento."""
        if self.filesize == 0:
            self.coverage = {
                "scanned_bytes": 0,
                "recognized_bytes": 0,
                "unrecognized_bytes": 0,
                "complete": True,
                "stop_reason": None,
            }
            return
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            self._scan_frames(mm)
        finally:
            mm.close()

    def _release_mapped_prefix(self, mm: mmap.mmap, upto: int) -> None:
        page = mmap.PAGESIZE
        end = (max(0, upto) // page) * page
        start = getattr(self, "_mapped_released", 0)
        if end <= start or not hasattr(mm, "madvise"):
            return
        try:
            mm.madvise(mmap.MADV_DONTNEED, start, end - start)
        except (OSError, ValueError, OverflowError):
            return
        self._mapped_released = end

    def _scan_frames(self, mm: mmap.mmap) -> None:
        regions: List[Dict[str, Any]] = []
        recognized = 0
        offset = 0
        self._mapped_released = 0
        self.duration_structural = 0.0
        if self.id3v2:
            size = int(self.id3v2["size"])
            regions.append({"start": 0, "length": size, "kind": "id3v2", "status": "recognized"})
            recognized += size
            offset = size
        start_ape = self._ape_tag_at_start(mm, offset, self.filesize)
        if start_ape:
            regions.append({**start_ape, "status": "recognized"})
            recognized += start_ape["length"]
            offset += start_ape["length"]
            self.apev2 = start_ape
        self.audio_start = offset
        audio_end = self.filesize
        if self.id3v1:
            audio_end = self.filesize - 128
            regions.append({"start": audio_end, "length": 128, "kind": "id3v1", "status": "recognized"})
            recognized += 128
        while audio_end > offset:
            trailing = (
                self._ape_tag_at_end(mm, audio_end)
                or self._lyrics3_at_end(mm, audio_end)
                or self._id3v2_ending_at(mm, audio_end)
            )
            if not trailing or trailing["start"] < offset:
                break
            regions.append({**trailing, "status": "recognized"})
            recognized += trailing["length"]
            if trailing["kind"] == "apev2":
                self.apev2 = trailing
            elif trailing["kind"] == "lyrics3":
                self.lyrics3 = trailing
            else:
                self.id3v2_trailing = trailing
            audio_end = trailing["start"]
        self._progress(offset, force=True)
        first_audio_seen = False
        prev_params = None
        audio_regions: List[Dict[str, Any]] = []
        while offset < audio_end:
            self._progress(offset)
            if offset - self._mapped_released >= (8 << 20):
                self._release_mapped_prefix(mm, offset - (1 << 20))
            tag_size = self._id3v2_tag_size(mm, offset)
            if tag_size:
                _merge_region(audio_regions, {"start": offset, "length": tag_size, "kind": "id3v2", "status": "recognized"})
                recognized += tag_size
                if offset > self.audio_start:
                    self._finding(
                        "MP3_ID3_MIDSTREAM",
                        "high",
                        f"Tag ID3v2 no meio do áudio em {offset}, {tag_size} bytes",
                        [[offset, tag_size]],
                        causes=["concatenação", "reedição"],
                    )
                offset += tag_size
                continue
            header = self._header_at(mm, offset)
            confirmed = False
            if header is not None:
                nxt = offset + header["size"]
                if nxt == audio_end:
                    confirmed = True
                elif nxt < audio_end:
                    if self._id3v2_tag_size(mm, nxt):
                        confirmed = True
                    else:
                        nxt_header = self._header_at(mm, nxt)
                        confirmed = bool(
                            nxt_header
                            and nxt_header["version"] == header["version"]
                            and nxt_header["layer"] == header["layer"]
                        )
            if header and offset + header["size"] > audio_end:
                present = audio_end - offset
                self.truncated = {"offset": offset, "expected": header["size"], "present": present}
                _merge_region(audio_regions, {"start": offset, "length": present, "kind": "truncated", "status": "unrecognized"})
                self._finding(
                    "MP3_TRUNCATED",
                    "medium",
                    f"Último quadro incompleto em {offset}: esperados {header['size']} bytes, presentes {present}",
                    [[offset, present]],
                )
                offset = audio_end
                break
            if confirmed and header is not None:
                frame = FrameInfo(
                    offset=offset,
                    version=header["version"],
                    layer=header["layer"],
                    bitrate=header["bitrate"],
                    samplerate=header["samplerate"],
                    channel=header["channel"],
                    size=header["size"],
                    padding=header["padding"],
                    protection=header["protection"],
                )
                side = self._side_info_size(header)
                window_end = min(header["size"], 4 + side + 200)
                frame_bytes = bytes(mm[offset : offset + window_end])
                vbr_kind = self._looks_like_vbr(frame_bytes, header)
                is_xing = bool(vbr_kind) and not self.frames
                if vbr_kind and self.frames:
                    self._finding(
                        "MP3_XING_MIDSTREAM",
                        "high",
                        f"Cabeçalho {vbr_kind} no meio do fluxo em {offset}",
                        [[offset, header["size"]]],
                    )
                if is_xing:
                    self.detect_vbr_header_bytes(frame_bytes, header)
                    frame_kind = "xing"
                else:
                    frame_kind = "mp3_frame"
                    first_audio_seen = True
                    self._check_frame_crc(mm, offset, header)
                    self.duration_structural = (self.duration_structural or 0.0) + (
                        self._samples_per_frame(frame) / frame.samplerate
                    )
                    self._audio_frame_count += 1
                    self._audio_bytes += frame.size
                self.frames.add(frame)
                _merge_region(
                    audio_regions,
                    {"start": offset, "length": header["size"], "kind": frame_kind, "status": "recognized"},
                )
                recognized += header["size"]
                params = (frame.version, frame.layer, frame.samplerate, 1 if frame.channel == "Mono" else 2)
                if prev_params and params != prev_params and not is_xing:
                    self._finding(
                        "MP3_PARAM_CHANGE",
                        "high",
                        f"Mudança de parâmetros em {offset}: {prev_params} -> {params}",
                        [[offset, header["size"]]],
                        causes=["concatenação", "reedição"],
                    )
                if not is_xing:
                    prev_params = params
                offset += header["size"]
                continue
            search_from = offset
            perceived = offset
            if header and offset + header["size"] <= audio_end:
                perceived = offset + header["size"]
                search_from = perceived
                if perceived > offset:
                    _merge_region(
                        audio_regions,
                        {
                            "start": offset,
                            "length": perceived - offset,
                            "kind": "unconfirmed_frame",
                            "status": "unrecognized",
                        },
                    )
            found = self._next_confirmed(mm, search_from, audio_end)
            gap_end = found if found is not None else audio_end
            gap_start = perceived if header else offset
            if gap_end > gap_start:
                length = gap_end - gap_start
                self.gaps.append({"start": gap_start, "length": length})
                _merge_region(audio_regions, {"start": gap_start, "length": length, "kind": "gap", "status": "unrecognized"})
                self._finding(
                    "MP3_GAP",
                    "high",
                    f"Lacuna percebida em {gap_start}, {length} bytes não reconhecidos",
                    [[gap_start, length]],
                    causes=["inserção", "corrupção", "dados estranhos"],
                )
            if found is None:
                if gap_end < audio_end:
                    pass
                offset = audio_end
                break
            offset = found
        self.audio_end = offset
        if self.audio_end < audio_end and not self.truncated:
            leftover = audio_end - self.audio_end
            if leftover:
                _merge_region(
                    audio_regions,
                    {"start": self.audio_end, "length": leftover, "kind": "trailing", "status": "unrecognized"},
                )
        regions.extend(audio_regions)
        merged: List[Dict[str, Any]] = []
        for region in sorted(regions, key=lambda item: item["start"]):
            if (
                merged
                and region["status"] == merged[-1]["status"]
                and region["kind"] == merged[-1]["kind"]
                and merged[-1]["start"] + merged[-1]["length"] == region["start"]
            ):
                merged[-1]["length"] += region["length"]
            else:
                merged.append(dict(region))
        self.regions = merged
        scanned = sum(item["length"] for item in self.regions)
        unrecognized = sum(item["length"] for item in self.regions if item["status"] != "recognized")
        self.coverage = {
            "scanned_bytes": scanned,
            "recognized_bytes": recognized,
            "unrecognized_bytes": unrecognized,
            "complete": scanned == self.filesize,
            "stop_reason": None if scanned == self.filesize else "varredura incompleta",
        }
        self._compute_duration_and_xing()

    def _compute_duration_and_xing(self) -> None:
        duration = self.duration_structural or 0.0
        audio_frames = self._audio_frame_count
        audio_bytes = self._audio_bytes
        self.duration_structural = duration
        self.duration_adjusted = None
        if self.vbr_header and self.frames:
            delay = self.vbr_header.get("encoder_delay")
            padding = self.vbr_header.get("encoder_padding")
            rate = self.frames[0].samplerate
            if isinstance(delay, int) and isinstance(padding, int) and rate:
                samples = duration * rate
                adjusted_samples = samples - delay - padding
                if adjusted_samples >= 0:
                    self.duration_adjusted = adjusted_samples / rate
        if self.vbr_header:
            declared_frames = self.vbr_header.get("frames")
            declared_bytes = self.vbr_header.get("bytes")
            if declared_frames is not None and declared_frames != audio_frames:
                self._finding(
                    "MP3_XING_COUNT",
                    "medium",
                    f"Total declarado no Xing/Info ({declared_frames}) difere do encontrado ({audio_frames})",
                    [],
                )
            audio_region = self.filesize - (self.id3v2["size"] if self.id3v2 else 0) - (128 if self.id3v1 else 0)
            if declared_bytes is not None and declared_bytes != audio_region and declared_bytes != audio_bytes + (self.frames[0].size if self.frames else 0):
                self._finding(
                    "MP3_XING_BYTES",
                    "medium",
                    f"Bytes declarados no Xing/Info ({declared_bytes}) diferem dos encontrados",
                    [],
                )
        bitrates = self.frames.bitrates
        if len(bitrates) > 1:
            self._finding(
                "MP3_BITRATE_VARIES",
                "info",
                "Há mais de um bitrate; isso é informativo e não indica edição por si",
                [],
            )

    def detect_vbr_header(self, f, first_frame: Dict) -> None:
        current_pos = f.tell()
        frame_bytes = f.read(first_frame["size"])
        f.seek(current_pos)
        self.detect_vbr_header_bytes(frame_bytes, first_frame)

    def detect_vbr_header_bytes(self, frame_bytes: bytes, first_frame: Dict) -> None:
        if first_frame["version"] == "1":
            side_info_size = 17 if first_frame["channel"] == "Mono" else 32
        else:
            side_info_size = 9 if first_frame["channel"] == "Mono" else 17
        vbr_data = frame_bytes[4 + side_info_size : 4 + side_info_size + 200]
        xing_offset = vbr_data.find(b"Xing")
        info_offset = vbr_data.find(b"Info")
        vbri_offset = vbr_data.find(b"VBRI")
        if xing_offset != -1:
            self.parse_xing_header(vbr_data[xing_offset:], "Xing")
        elif info_offset != -1:
            self.parse_xing_header(vbr_data[info_offset:], "Info")
        elif vbri_offset != -1:
            self.parse_vbri_header(vbr_data[vbri_offset:])
    
    def parse_xing_header(self, data: bytes, header_type: str) -> None:
        """
        Decodifica header Xing/Info
        
        Args:
            data: Dados começando com 'Xing' ou 'Info'
            header_type: 'Xing' ou 'Info'
        """
        if len(data) < 12:
            return
        
        flags = struct.unpack('>I', data[4:8])[0]
        
        self.vbr_header = {
            'type': header_type,
            'is_vbr': header_type == 'Xing'
        }
        
        offset = 8
        
        # Frames (se flag bit 0 está setado)
        if flags & 0x0001:
            if len(data) >= offset + 4:
                frames = struct.unpack('>I', data[offset:offset+4])[0]
                self.vbr_header['frames'] = frames
                offset += 4
        
        # Bytes (se flag bit 1 está setado)
        if flags & 0x0002:
            if len(data) >= offset + 4:
                bytes_size = struct.unpack('>I', data[offset:offset+4])[0]
                self.vbr_header['bytes'] = bytes_size
                offset += 4
        
        # TOC (se flag bit 2 está setado)
        if flags & 0x0004:
            offset += 100  # TOC tem 100 bytes
        
        # Quality (se flag bit 3 está setado)
        if flags & 0x0008:
            if len(data) >= offset + 4:
                quality = struct.unpack('>I', data[offset:offset+4])[0]
                self.vbr_header['quality'] = quality
                offset += 4
        
        # Procurar LAME tag e campos de atraso, preenchimento e CRC
        if len(data) >= offset + 9:
            lame_data = data[offset:offset + 36]
            encoder_name = lame_data[:9]
            if encoder_name[:4] == b"LAME" or b"LAME" in encoder_name:
                try:
                    self.vbr_header["encoder"] = encoder_name.decode("ascii", errors="ignore").strip()
                except (UnicodeDecodeError, ValueError):
                    self.vbr_header["encoder"] = None
                if len(lame_data) >= 24:
                    packed = lame_data[21:24]
                    self.vbr_header["encoder_delay"] = (packed[0] << 4) | (packed[1] >> 4)
                    self.vbr_header["encoder_padding"] = ((packed[1] & 0x0F) << 8) | packed[2]
                if len(lame_data) >= 34:
                    self.vbr_header["music_length"] = struct.unpack(">I", lame_data[28:32])[0]
                    self.vbr_header["music_crc"] = struct.unpack(">H", lame_data[32:34])[0]
                if len(lame_data) >= 36:
                    self.vbr_header["info_crc"] = struct.unpack(">H", lame_data[34:36])[0]
    
    def parse_vbri_header(self, data: bytes) -> None:
        """
        Decodifica header VBRI
        
        Args:
            data: Dados começando com 'VBRI'
        """
        if len(data) < 26:
            return
        
        version = struct.unpack('>H', data[4:6])[0]
        delay = struct.unpack('>H', data[6:8])[0]
        quality = struct.unpack('>H', data[8:10])[0]
        bytes_size = struct.unpack('>I', data[10:14])[0]
        frames = struct.unpack('>I', data[14:18])[0]
        
        self.vbr_header = {
            'type': 'VBRI',
            'is_vbr': True,
            'version': version,
            'delay': delay,
            'quality': quality,
            'bytes': bytes_size,
            'frames': frames,
            'encoder': 'Fraunhofer (VBRI)'
        }
    
    def parse_id3v2(self, f) -> None:
        """
        Extrai tag ID3v2 do início do arquivo
        
        Args:
            f: File object
        """
        f.seek(0)
        header = f.read(10)
        
        if header[:3] != b'ID3':
            return
        
        version_major = header[3]
        version_minor = header[4]
        flags = header[5]
        
        # Decodificar synchsafe integer (4 bytes, 7 bits cada)
        size_bytes = header[6:10]
        size = (
            (size_bytes[0] << 21) |
            (size_bytes[1] << 14) |
            (size_bytes[2] << 7) |
            size_bytes[3]
        )
        
        footer = 10 if (flags & 0x10) else 0
        id3_data = f.read(size)
        if flags & 0x80:
            id3_data = self._deunsync(id3_data)
        body = id3_data
        if flags & 0x40 and len(body) >= 4:
            if version_major >= 4:
                ext = ((body[0] & 0x7F) << 21) | ((body[1] & 0x7F) << 14) | ((body[2] & 0x7F) << 7) | (body[3] & 0x7F)
                body = body[ext:]
            else:
                ext = struct.unpack(">I", body[:4])[0]
                body = body[4 + ext :]
        ordered = self.parse_id3v2_frames(body, f"{version_major}.{version_minor}")
        frames = {}
        for item in ordered:
            frames[item["id"]] = item
        self.id3v2 = {
            'version': f"{version_major}.{version_minor}",
            'flags': flags,
            'size': size + 10 + footer,
            'frames': frames,
            'frames_ordered': ordered,
            'unsync': bool(flags & 0x80),
            'extended_header': bool(flags & 0x40),
            'footer': bool(footer),
        }

    def _deunsync(self, data: bytes) -> bytes:
        out = bytearray()
        i = 0
        while i < len(data):
            out.append(data[i])
            if data[i] == 0xFF and i + 1 < len(data) and data[i + 1] == 0x00:
                i += 2
                continue
            i += 1
        return bytes(out)
    
    def parse_id3v2_frames(self, data: bytes, version: str) -> List[Dict[str, Any]]:
        """Extrai frames ID3 em lista ordenada, preservando repeticoes."""
        ordered: List[Dict[str, Any]] = []
        pos = 0
        major = version.split(".")[0]
        frame_id_size = 4 if version >= "2.3" else 3
        frame_size_bytes = 4 if version >= "2.3" else 3
        frame_flags_size = 2 if version >= "2.3" else 0
        header_len = frame_id_size + frame_size_bytes + frame_flags_size

        while pos + header_len <= len(data):
            frame_id_bytes = data[pos:pos + frame_id_size]
            if not frame_id_bytes or frame_id_bytes[0] == 0:
                break
            try:
                frame_id = frame_id_bytes.decode("ascii")
            except UnicodeDecodeError:
                break
            if not frame_id.isalnum():
                break
            cursor = pos + frame_id_size
            size_bytes = data[cursor:cursor + frame_size_bytes]
            if version >= "2.4":
                frame_size = (
                    (size_bytes[0] << 21) |
                    (size_bytes[1] << 14) |
                    (size_bytes[2] << 7) |
                    size_bytes[3]
                )
            elif frame_size_bytes == 4:
                frame_size = struct.unpack(">I", size_bytes)[0]
            else:
                frame_size = struct.unpack(">I", b"\x00" + size_bytes)[0]
            cursor += frame_size_bytes
            frame_flags = data[cursor:cursor + frame_flags_size] if frame_flags_size else b""
            cursor += frame_flags_size
            if frame_size < 0 or cursor + frame_size > len(data):
                ordered.append(
                    {
                        "id": frame_id,
                        "size": frame_size,
                        "offset": pos,
                        "flags": frame_flags.hex(),
                        "text": None,
                        "reason": "frame truncado",
                        "data": data[cursor:],
                    }
                )
                break
            frame_data = data[cursor:cursor + frame_size]
            pos = cursor + frame_size
            compressed = encrypted = False
            if version >= "2.4" and len(frame_flags) == 2:
                compressed = bool(frame_flags[1] & 0x08)
                encrypted = bool(frame_flags[1] & 0x04)
                if frame_flags[1] & 0x02:
                    frame_data = self._deunsync(frame_data)
                if frame_flags[1] & 0x01 and len(frame_data) >= 4:
                    frame_data = frame_data[4:]
            elif version >= "2.3" and len(frame_flags) == 2:
                compressed = bool(frame_flags[1] & 0x80)
                encrypted = bool(frame_flags[1] & 0x40)
            item: Dict[str, Any] = {
                "id": frame_id,
                "size": frame_size,
                "offset": pos - frame_size - header_len,
                "flags": frame_flags.hex(),
                "repeat": sum(1 for prev in ordered if prev["id"] == frame_id),
            }
            if compressed or encrypted:
                item["data"] = frame_data
                item["reason"] = "compressao" if compressed else "criptografia"
                item["text"] = None
            elif frame_id.startswith("T"):
                item["text"] = self.decode_text_frame(frame_data)
            elif frame_id in {"COMM", "COM"}:
                item["text"] = self.decode_comm_frame(frame_data)
            elif frame_id in {"PRIV", "PRI"}:
                owner, priv_data = self.decode_priv_frame(frame_data)
                item["owner"] = owner
                item["data"] = priv_data
            else:
                item["data"] = frame_data
            ordered.append(item)
        return ordered
    
    def decode_text_frame(self, data: bytes) -> str:
        """
        Decodifica frame de texto considerando encoding byte
        
        Args:
            data: Dados do frame
            
        Returns:
            Texto decodificado
        """
        if len(data) == 0:
            return ""
        
        encoding = data[0]
        text_data = data[1:]
        
        try:
            if encoding == 0:  # ISO-8859-1
                return text_data.decode('iso-8859-1').rstrip('\x00')
            elif encoding == 1:  # UTF-16 with BOM
                return text_data.decode('utf-16').rstrip('\x00')
            elif encoding == 2:  # UTF-16BE
                return text_data.decode('utf-16-be').rstrip('\x00')
            elif encoding == 3:  # UTF-8
                return text_data.decode('utf-8').rstrip('\x00')
        except (UnicodeDecodeError, ValueError):
            return f"<binary: {len(text_data)} bytes>"
        
        return ""
    
    def decode_comm_frame(self, data: bytes) -> str:
        """
        Decodifica frame COMM (comentário)
        
        Args:
            data: Dados do frame
            
        Returns:
            Comentário decodificado
        """
        if len(data) < 4:
            return ""
        
        encoding = data[0]
        language = data[1:4].decode('ascii', errors='ignore')
        rest = data[4:]
        if encoding in (1, 2):
            desc_end = None
            start = 0
            if encoding == 1 and rest.startswith((b"\xff\xfe", b"\xfe\xff")):
                start = 2
            for idx in range(start, len(rest) - 1, 2):
                if rest[idx:idx + 2] == b"\x00\x00":
                    desc_end = idx
                    break
            if desc_end is None:
                return ""
            comment_data = rest[desc_end + 2 :]
        else:
            desc_end = rest.find(b"\x00")
            if desc_end == -1:
                return ""
            comment_data = rest[desc_end + 1 :]
        try:
            if encoding == 0:
                return comment_data.decode('iso-8859-1').rstrip("\x00")
            if encoding == 1:
                return comment_data.decode('utf-16').rstrip("\x00")
            if encoding == 2:
                return comment_data.decode('utf-16-be').rstrip("\x00")
            if encoding == 3:
                return comment_data.decode('utf-8').rstrip("\x00")
        except (UnicodeDecodeError, ValueError):
            return f"<binary: {len(comment_data)} bytes>"
        return ""
    
    def decode_priv_frame(self, data: bytes) -> Tuple[str, bytes]:
        """
        Decodifica frame PRIV
        
        Args:
            data: Dados do frame
            
        Returns:
            Tupla (owner_id, private_data)
        """
        null_pos = data.find(b'\x00')
        if null_pos == -1:
            return "", data
        
        owner = data[:null_pos].decode('ascii', errors='ignore')
        priv_data = data[null_pos+1:]
        
        return owner, priv_data
    
    def parse_id3v1(self, f) -> None:
        """
        Extrai tag ID3v1 do final do arquivo
        
        Args:
            f: File object
        """
        # ID3v1 está nos últimos 128 bytes
        if self.filesize < 128:
            return
        
        f.seek(self.filesize - 128)
        tag_data = f.read(128)
        
        if tag_data[:3] != b'TAG':
            return
        
        # Extrair campos
        title = tag_data[3:33].decode('iso-8859-1', errors='ignore').strip('\x00 ')
        artist = tag_data[33:63].decode('iso-8859-1', errors='ignore').strip('\x00 ')
        album = tag_data[63:93].decode('iso-8859-1', errors='ignore').strip('\x00 ')
        year = tag_data[93:97].decode('iso-8859-1', errors='ignore').strip('\x00 ')
        comment = tag_data[97:127].decode('iso-8859-1', errors='ignore').strip('\x00 ')
        genre_byte = tag_data[127]
        
        # ID3v1.1: se byte 125 é 0 e 126 não é 0, então 126 é track number
        track = None
        if tag_data[125] == 0 and tag_data[126] != 0:
            track = tag_data[126]
            comment = tag_data[97:125].decode('iso-8859-1', errors='ignore').strip('\x00 ')
        
        genre = self.GENRES[genre_byte] if genre_byte < len(self.GENRES) else f"Unknown ({genre_byte})"
        
        self.id3v1 = {
            'title': title,
            'artist': artist,
            'album': album,
            'year': year,
            'comment': comment,
            'track': track,
            'genre': genre
        }
    
    def generate_report(self) -> str:
        """
        Gera relatório completo da análise
        
        Returns:
            Relatório formatado
        """
        lines = []
        
        # Cabeçalho
        lines.append("=" * 80)
        lines.append("RELATÓRIO DE ANÁLISE FORENSE - ARQUIVO MP3")
        lines.append("=" * 80)
        lines.append(f"Arquivo: {os.path.basename(self.filepath)}")
        lines.append(f"Tamanho: {self.filesize:,} bytes ({self.filesize/1024/1024:.2f} MB)")
        lines.append("")
        
        # ID3v2
        if self.id3v2:
            lines.append("-" * 80)
            lines.append(f"[ID3v2] Versão {self.id3v2['version']}, {self.id3v2['size']:,} bytes")
            lines.append("-" * 80)
            
            frames = self.id3v2['frames']
            ordered = self.id3v2.get("frames_ordered") or []
            
            # Frames comuns
            common_frames = {
                'TIT2': 'Título',
                'TPE1': 'Artista',
                'TALB': 'Álbum',
                'TRCK': 'Faixa',
                'TYER': 'Ano',
                'TCON': 'Gênero'
            }
            
            for frame_id, name in common_frames.items():
                values = [item.get("text") for item in ordered if item.get("id") == frame_id and item.get("text")]
                if values:
                    lines.append(f"  {name:12}: {' | '.join(values)}")
                elif frame_id in frames:
                    lines.append(f"  {name:12}: {frames[frame_id].get('text')}")
            
            # Frames forenses
            lines.append("")
            lines.append("  [INFORMAÇÕES FORENSES]")
            
            forensic_frames = {
                'TENC': 'Encoder',
                'TSSE': 'Software',
                'COMM': 'Comentário',
                'TXXX': 'User Defined'
            }
            
            for frame_id, name in forensic_frames.items():
                if frame_id in frames:
                    value = frames[frame_id].get('text', '')
                    lines.append(f"  *** {name:12}: {value}")
            
            # Frame PRIV
            if 'PRIV' in frames:
                priv = frames['PRIV']
                owner = priv.get('owner', 'Unknown')
                data_size = len(priv.get('data', b''))
                lines.append(f"  *** PRIV Owner   : {owner}")
                lines.append(f"      PRIV Data    : {data_size} bytes")
            
            lines.append("")
        
        # Frames MP3
        if self.frames:
            lines.append("-" * 80)
            lines.append(f"[FRAMES MP3] {len(self.frames)} frames analisados")
            lines.append("-" * 80)
            
            first = self.frames[0]
            lines.append(f"  Versão MPEG     : {first.version}")
            lines.append(f"  Layer           : {first.layer}")
            lines.append(f"  Taxa Amostragem: {first.samplerate} Hz")
            lines.append(f"  Modo Canal      : {first.channel}")
            
            # Detectar VBR
            bitrates = sorted(self.frames.bitrates)
            
            if len(bitrates) > 1:
                lines.append("  Bitrate         : variável (informativo; não é indício de edição por si)")
                lines.append(f"      Bitrates encontrados: {bitrates} kbps")
            else:
                lines.append(f"  Bitrate         : {bitrates[0]} kbps (CBR)")
            
            # VBR Header
            if self.vbr_header:
                lines.append("")
                lines.append(f"  [VBR HEADER] Tipo: {self.vbr_header['type']}")
                if 'frames' in self.vbr_header:
                    lines.append(f"  Total Frames    : {self.vbr_header['frames']:,}")
                if 'bytes' in self.vbr_header:
                    lines.append(f"  Total Bytes     : {self.vbr_header['bytes']:,}")
                if 'encoder' in self.vbr_header:
                    lines.append(f"  *** Encoder     : {self.vbr_header['encoder']}")
                if "encoder_delay" in self.vbr_header:
                    lines.append(f"  Atraso LAME     : {self.vbr_header['encoder_delay']} amostras")
                    lines.append(f"  Preenchimento   : {self.vbr_header.get('encoder_padding')} amostras")
                if "music_crc" in self.vbr_header:
                    lines.append(f"  CRC LAME música : {self.vbr_header['music_crc']}")
                if "info_crc" in self.vbr_header:
                    lines.append(f"  CRC LAME Info   : {self.vbr_header['info_crc']}")
            
            # Calcular duração
            duration = self.duration_structural if self.duration_structural is not None else 0.0
            lines.append("")
            lines.append(f"  Duração estrutural: {duration:.2f} segundos ({duration/60:.2f} minutos)")
            if self.duration_adjusted is not None:
                lines.append(
                    f"  Duração ajustada: {self.duration_adjusted:.2f} segundos "
                    f"({self.duration_adjusted/60:.2f} minutos)"
                )
            cov = self.coverage or {}
            lines.append(
                f"  Cobertura: examinados {cov.get('scanned_bytes', 0)} / {self.filesize} bytes; "
                f"não reconhecidos {cov.get('unrecognized_bytes', 0)}"
            )
            for finding in self.findings_v2:
                lines.append(f"  [{finding['severity']}] {finding['code']}: {finding['message']}")
            
            # Análise de consistência
            lines.append("")
            lines.append("  [ANÁLISE DE CONSISTÊNCIA]")
            
            # Verificar mudanças de parâmetros
            versions = self.frames.versions
            samplerates = self.frames.samplerates
            channels = self.frames.channels
            
            if len(versions) > 1:
                lines.append(f"  *** ALERTA: Múltiplas versões MPEG detectadas: {versions}")
            
            if len(samplerates) > 1:
                lines.append(f"  *** ALERTA: Múltiplas taxas de amostragem: {samplerates} Hz")
            
            channel_counts = self.frames.channel_counts
            if len(channel_counts) > 1:
                lines.append(f"  Mudança no número de canais: {sorted(channel_counts)}")

            if not (self.coverage or {}).get("complete"):
                pct = (100.0 * (self.coverage or {}).get("scanned_bytes", 0) / self.filesize) if self.filesize else 0.0
                lines.append(
                    f"  Análise parcial: {pct:.1f}% do arquivo examinado. Não é possível concluir sobre o restante."
                )
            
            lines.append("")
        
        if self.apev2:
            lines.append("-" * 80)
            lines.append(f"[APEv2] Tag em {self.apev2['start']}, {self.apev2['length']} bytes")
            lines.append("")
        if self.lyrics3:
            lines.append("-" * 80)
            lines.append(f"[Lyrics3] Tag em {self.lyrics3['start']}, {self.lyrics3['length']} bytes")
            lines.append("")
        if self.id3v2_trailing:
            lines.append("-" * 80)
            lines.append(
                f"[ID3v2 no fim] Tag em {self.id3v2_trailing['start']}, {self.id3v2_trailing['length']} bytes"
            )
            lines.append("")

        # ID3v1
        if self.id3v1:
            lines.append("-" * 80)
            lines.append("[ID3v1] Tag encontrada (128 bytes no final)")
            lines.append("-" * 80)
            lines.append(f"  Título          : {self.id3v1['title']}")
            lines.append(f"  Artista         : {self.id3v1['artist']}")
            lines.append(f"  Álbum           : {self.id3v1['album']}")
            lines.append(f"  Ano             : {self.id3v1['year']}")
            if self.id3v1['track']:
                lines.append(f"  Faixa           : {self.id3v1['track']}")
            lines.append(f"  Gênero          : {self.id3v1['genre']}")
            if self.id3v1['comment']:
                lines.append(f"  Comentário      : {self.id3v1['comment']}")
            lines.append("")
        
        # Conclusão
        lines.append("=" * 80)
        lines.append("CONCLUSÃO DA ANÁLISE")
        lines.append("=" * 80)
        
        # Determinar tipo
        encoding_type = ""
        bitrates = list(self.frames.bitrates) if self.frames else []
        if self.vbr_header and self.vbr_header.get('is_vbr'):
            encoding_type = "VBR (Variable Bitrate)"
        elif len(bitrates) > 1:
            encoding_type = "Bitrate variável sem cabeçalho Xing/VBRI (informativo)"
        else:
            encoding_type = "CBR (Constant Bitrate)"
        
        lines.append(f"Tipo de Codificação: {encoding_type}")
        
        # Identificar encoder
        encoder = "Desconhecido"
        if self.vbr_header and 'encoder' in self.vbr_header:
            encoder = self.vbr_header['encoder']
        elif self.id3v2 and 'TENC' in self.id3v2['frames']:
            encoder = self.id3v2['frames']['TENC']['text']
        elif self.id3v2 and 'TSSE' in self.id3v2['frames']:
            encoder = self.id3v2['frames']['TSSE']['text']
        
        lines.append(f"Encoder Identificado: {encoder}")
        
        # Alertas
        alerts = []
        versions = set(self.frames.versions) if self.frames else set()
        samplerates = set(self.frames.samplerates) if self.frames else set()
        
        if len(versions) > 1 or len(samplerates) > 1:
            alerts.append("Mudança de versão MPEG ou taxa de amostragem no trecho lido")

        high = [item for item in self.findings_v2 if item["severity"] in {"high", "medium"}]
        if not (self.coverage or {}).get("complete"):
            pct = (100.0 * (self.coverage or {}).get("scanned_bytes", 0) / self.filesize) if self.filesize else 0.0
            lines.append("")
            lines.append(
                f"Análise parcial: {pct:.1f}% do arquivo examinado. Não é possível concluir sobre o restante."
            )
        elif high or alerts:
            lines.append("")
            lines.append("FATOS:")
            items = [item["message"] for item in high] or alerts
            for i, alert in enumerate(items, 1):
                lines.append(f"  {i}. {alert}")
        else:
            lines.append("")
            lines.append(
                "Todos os bytes foram examinados. Nenhuma das verificações listadas encontrou inconsistência. "
                "Isso não exclui edição prévia."
            )
        
        lines.append("")
        lines.append("=" * 80)
        
        return "\n".join(lines)

if __name__ == "__main__":
    # Exemplo de uso local; substitua pelo caminho do arquivo de interesse.
    NOME_DO_ARQUIVO = "exemplo.mp3"
    try:
        analyzer = MP3Analyzer(NOME_DO_ARQUIVO)
        report = analyzer.analyze()
        print(report)
    except FileNotFoundError:
        print(f'\n[ERRO] Arquivo não encontrado: "{NOME_DO_ARQUIVO}"')
        print("Verifique o nome do arquivo e o caminho informado.")
    except Exception as e:
        print(f'\n[ERRO INESPERADO] Ocorreu um problema durante a análise: {e}')
