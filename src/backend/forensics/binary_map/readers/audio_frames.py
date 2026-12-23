"""Leitores de áudio em quadros soltos: AAC (ADTS), AMR e FLAC."""

from __future__ import annotations

import re
import struct
from array import array

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import MAX_REGIONS, Box, Walker, opened, plural, size_text, tag_of, text_of
from forensics.binary_map.source import ByteSource

MAX_ISLANDS = 1_000
CRC_LIMIT = 256 * 1024 * 1024


def id3_size(raw: bytes) -> int:
    """Tamanho total da etiqueta ID3v2 que começa em `raw`, ou 0. Usa os 10 primeiros bytes."""
    if len(raw) < 10 or raw[:3] != b"ID3" or raw[3] == 0xFF or raw[4] == 0xFF or max(raw[6:10]) > 127:
        return 0
    return 10 + _syncsafe(raw[6:10]) + (10 if raw[5] & 0x10 else 0)


def _syncsafe(raw: bytes) -> int:
    return raw[0] << 21 | raw[1] << 14 | raw[2] << 7 | raw[3]


class _Frames(Walker):
    """Quadros em sequência, com tempo. A partir de muitos quadros, só o item do quadro, sem campos."""

    count = 0
    time = 0.0

    def id3(self) -> None:
        """Etiqueta ID3v2 antes do áudio. É do MP3, mas vários programas a põem em FLAC e AAC."""
        root = self.root
        size = id3_size(self.d[:10])
        if not size:
            return
        stop = min(size, self.size)
        box = root.box("id3v2", "ID3v2", stop, category="metadata", help="Etiqueta do MP3, colocada por alguns programas também antes de FLAC e AAC.")
        box.tag("magic", "Assinatura", 3)
        major = self.d[box.pos]
        box.text("version", "Versão", 2, lambda raw: f"2.{raw[0]}.{raw[1]}")
        flags = box.num("flags", "Opções", "B")
        box.text("size", "Tamanho", 4, lambda raw: size_text(_syncsafe(raw)), "Inteiro de 28 bits, 7 por byte, sem o cabeçalho.")
        # Com dessincronização ou cabeçalho estendido, as posições internas mudam: fica como dado.
        while major in (3, 4) and not flags and box.pos + 10 <= box.end:
            raw = self.d[box.pos : box.pos + 10]
            if not re.fullmatch(rb"[A-Z][A-Z0-9]{3}", raw[:4]):
                break
            length = _syncsafe(raw[4:8]) if major == 4 else int.from_bytes(raw[4:8], "big")
            end = box.pos + 10 + length
            if end > box.end:
                break
            name = tag_of(raw[:4])
            field = box.box("id3_frame", name, end, category="metadata")
            field.tag("name", "Identificador")
            field.text("size", "Tamanho", 4, lambda _raw, n=length: size_text(n))
            field.num("flags", "Opções", "H", lambda v: f"0x{v:04X}", endian=">")
            shown = size_text(length)
            if b"c2pa" in self.d[field.pos : min(end, field.pos + 64)]:
                shown = f"Manifesto C2PA · {shown}"
            elif name.startswith("T") and 1 < length <= 4096:
                shown = _id3_text(self.d[field.pos : end])
            field.data("Conteúdo")
            field.close(shown)
        if box.pos < box.end:
            box.spare()
        box.close(size_text(stop))
        if size > self.size:
            box.note("GEN_SIZE", "medium", f"ID3v2 passa do fim: faltam {size_text(size - self.size)}", causes=["arquivo cortado", "tamanho alterado"])

    def frame(self, end: int, duration: float, fill, label: str = "Quadro") -> None:
        """`fill(box)` lê os campos e devolve o texto da linha."""
        root = self.root
        start = root.pos
        if not self.room():
            self.skip(root, end)
        else:
            many = self.count >= MAX_REGIONS
            before, self.quiet = self.quiet, many or self.quiet
            box = root.box("frame", f"{label} {self.count}", end, "bin_block", time=self.time, duration=duration)
            if self.detailed():
                shown = fill(box)
                box.data("Dados")
                box.close(f"{fmt.clock(self.time)} · {shown}")
            else:
                self.b.update(box.id, display=f"{fmt.clock(self.time)} · {size_text(end - start)}", status="opaque")
                self.paint(start, end, "opaque")
            self.quiet = before
            if many:
                self.paint(start, end, "opaque")
            self.unit(start, end, self.time, duration, box.id)
        self.count += 1
        self.time += duration

    def done(self, display: str, **summary) -> None:
        self.b.summary.update(frames=self.count, unit_label="quadros", duration_s=round(self.time, 6), **summary)
        self.finish(f"{display} · {plural(self.count, 'quadro', 'quadros')} · {fmt.clock(self.time)}")


def _id3_text(raw: bytes) -> str:
    encoding = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(raw[0], "latin-1")
    return text_of(raw[1:], encoding)


# AAC

_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)
_PROFILES = {0: "Main", 1: "LC", 2: "SSR", 3: "LTP"}


def _channels(value: int) -> str:
    return {0: "definidos nos dados", 1: "mono", 2: "estéreo", 7: "8 canais"}.get(value, f"{value} canais")


def adts(raw: bytes) -> dict | None:
    """Cabeçalho ADTS válido, ou None."""
    if len(raw) < 7 or raw[0] != 0xFF or raw[1] & 0xF6 != 0xF0:
        return None
    rate = (raw[2] >> 2) & 15
    size = ((raw[3] & 3) << 11) | (raw[4] << 3) | (raw[5] >> 5)
    head = 7 if raw[1] & 1 else 9
    if rate >= len(_RATES) or size < head:
        return None
    return {"head": head, "size": size, "rate": _RATES[rate], "profile": raw[2] >> 6, "channels": ((raw[2] & 1) << 2) | (raw[3] >> 6),
            "blocks": (raw[6] & 3) + 1, "version": 2 if raw[1] & 8 else 4}


def read_aac(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Aac(data, src.size, builder, "AAC", "ISO/IEC 13818-7 (ADTS)", ">").run()


class _Aac(_Frames):
    def run(self) -> None:
        root = self.root
        self.id3()
        first = None
        changes = 0
        islands = 0
        while root.pos < self.size:
            head = adts(self.d[root.pos : root.pos + 9])
            stop = root.pos + head["size"] if head else 0
            if not head or stop > self.size:
                if head and self.count:
                    root.note("GEN_SIZE", "medium", f"Último quadro cortado: faltam {size_text(stop - self.size)}", root.pos, self.size, ["arquivo cortado", "gravação interrompida"])
                    root.data("Quadro cortado", self.size)
                    break
                following = self.next(root.pos + 1) if islands < MAX_ISLANDS else self.size
                if following >= self.size:
                    break
                islands += 1
                self.stray(root, following, "entre quadros AAC", causes=["dados inseridos", "conteúdo corrompido ou sobrescrito"])
                continue
            kind = (head["profile"], head["rate"], head["channels"])
            if first is None:
                first = kind
            elif kind != first and changes < 100:
                changes += 1
                self.root.note("GEN_FIELD", "medium", f"Configuração muda no quadro {self.count}: {self.describe(kind)}", root.pos, root.pos + head["head"],
                               ["junção de áudios diferentes", "conteúdo corrompido"])
                first = kind
            self.frame(stop, 1024 * head["blocks"] / head["rate"], lambda box, h=head: self.fill(box, h))
        self.tail("do AAC")
        self.b.summary["channels"] = first[2] if first else None
        self.done(self.describe(first) if first else "sem quadros", input_rate=first[1] if first else None)

    @staticmethod
    def describe(kind) -> str:
        return f"{_PROFILES[kind[0]]} · {fmt.num(kind[1])} Hz · {_channels(kind[2])}"

    def next(self, pos: int) -> int:
        """Próximo quadro confirmado por outro logo depois dele."""
        while True:
            pos = self.d.find(b"\xff", pos)
            if pos < 0:
                return self.size
            head = adts(self.d[pos : pos + 9])
            if head:
                after = pos + head["size"]
                if after == self.size or adts(self.d[after : after + 9]):
                    return pos
            pos += 1

    @staticmethod
    def fill(box: Box, h: dict) -> str:
        box.tag("sync", "Sincronismo e versão", 2, lambda raw: f"{raw.hex().upper()} · MPEG-{h['version']}, {'sem' if h['head'] == 7 else 'com'} CRC")
        box.text("config", "Perfil, taxa e canais", 2, lambda _raw: f"{_PROFILES[h['profile']]}, {fmt.num(h['rate'])} Hz, {_channels(h['channels'])}", category="segment",
                 help="Os 2 últimos bits deste campo começam o tamanho do quadro.")
        box.text("length", "Tamanho e reservatório", 3, lambda raw: f"{size_text(h['size'])}, reservatório {((raw[1] & 31) << 6) | (raw[2] >> 2)}", category="segment")
        if h["head"] == 9:
            box.num("crc", "CRC", "H", lambda v: f"{v:04X}", category="crc")
        return size_text(h["size"])


# AMR

_NB = (12, 13, 15, 17, 19, 20, 26, 31, 5, 6, 5, 5, 0, 0, 0, 0)
_WB = (17, 23, 32, 36, 40, 46, 50, 58, 60, 5, 0, 0, 0, 0, 0, 0)
_NB_RATE = ("4,75", "5,15", "5,90", "6,70", "7,40", "7,95", "10,2", "12,2")
_WB_RATE = ("6,60", "8,85", "12,65", "14,25", "15,85", "18,25", "19,85", "23,05", "23,85")


def read_amr(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        wide = data[:9] == b"#!AMR-WB\n" or data[:15] == b"#!AMR-WB_MC1.0\n"
        _Amr(data, src.size, builder, "AMR-WB" if wide else "AMR", "RFC 4867", ">").run(wide)


class _Amr(_Frames):
    def run(self, wide: bool) -> None:
        root = self.root
        self.sizes, self.rates = (_WB, _WB_RATE) if wide else (_NB, _NB_RATE)
        magic = self.d[: self.d.find(b"\n", 0, 16) + 1]
        root.tag("magic", "Assinatura", len(magic), lambda raw: raw.decode("ascii").strip())
        channels = 1
        if b"_MC1.0" in magic:
            channels = (root.num("channels", "Canais", "I", lambda v: str(v & 15)) or 1) & 15 or 1
        modes: dict[int, int] = {}
        islands = 0
        while root.pos < self.size:
            kind = self.kind(root.pos)
            size = 1 + self.sizes[kind] if kind is not None else 0
            if kind is None:
                stop = self.next(root.pos + 1) if islands < MAX_ISLANDS else self.size
                if stop >= self.size:
                    break
                islands += 1
                self.stray(root, stop, "entre quadros AMR", causes=["dados inseridos", "conteúdo corrompido ou sobrescrito"])
                continue
            if root.pos + size > self.size:
                root.note("GEN_SIZE", "medium", f"Último quadro cortado: faltam {size_text(root.pos + size - self.size)}", root.pos, self.size, ["arquivo cortado", "gravação interrompida"])
                root.data("Quadro cortado", self.size)
                break
            modes[kind] = modes.get(kind, 0) + 1
            self.frame(root.pos + size, 0.02 / channels, lambda box, k=kind: self.fill(box, k))
        self.tail("do AMR")
        speech = {k: n for k, n in modes.items() if k < len(self.rates)}
        rates = f"{self.rates[max(speech, key=speech.get)]} kbit/s" if speech else "sem fala"
        if len(speech) > 1:
            rates += f" na maioria, {len(speech)} taxas"
        self.done(f"{'16.000' if wide else '8.000'} Hz · {rates}", channels=channels, input_rate=16000 if wide else 8000,
                  modes={self.mode(k): n for k, n in sorted(modes.items())})

    def kind(self, pos: int) -> int | None:
        """Tipo do quadro. Bits de preenchimento ligados ou tipo reservado não são quadro."""
        head = self.d[pos]
        kind = (head >> 3) & 15
        if head & 0x83 or (not self.sizes[kind] and kind != 15 and not (kind == 14 and self.rates is _WB_RATE)):
            return None
        return kind

    def next(self, pos: int) -> int:
        for start in range(pos, min(self.size, pos + (1 << 20))):
            at, good = start, 0
            while at < self.size and good < 6:
                kind = self.kind(at)
                if kind is None or kind > 9:
                    break
                at += 1 + self.sizes[kind]
                good += 1
            if good == 6 or (good >= 3 and at == self.size):
                return start
        return self.size

    def mode(self, kind: int) -> str:
        if kind < len(self.rates):
            return f"{self.rates[kind]} kbit/s"
        return "sem dados" if kind == 15 else "quadro perdido" if kind == 14 else "silêncio"

    def fill(self, box: Box, kind: int) -> str:
        shown = self.mode(kind)
        box.num("head", "Tipo e qualidade", "B", lambda v: f"0x{v:02X} · {shown}{'' if v & 4 else ', marcado como danificado'}")
        return shown


# FLAC

_FLAC_KINDS = {0: "STREAMINFO", 1: "PADDING", 2: "APPLICATION", 3: "SEEKTABLE", 4: "VORBIS_COMMENT", 5: "CUESHEET", 6: "PICTURE"}
_FLAC_HELP = {0: "Características do áudio e MD5 das amostras.", 1: "Reserva de espaço.", 2: "Dados de um programa.", 3: "Pontos para busca rápida.",
              4: "Etiquetas de texto.", 5: "Índice de CD.", 6: "Imagem de capa."}
_BLOCK = {1: 192, 2: 576, 3: 1152, 4: 2304, 5: 4608, **{n: 256 << (n - 8) for n in range(8, 16)}}
_FLAC_RATE = {1: 88200, 2: 176400, 3: 192000, 4: 8000, 5: 16000, 6: 22050, 7: 24000, 8: 32000, 9: 44100, 10: 48000, 11: 96000}
_SYNC = re.compile(rb"\xff[\xf8\xf9]")


def _crc_table(poly: int, bits: int, step: int) -> list[int]:
    top, mask = 1 << (bits - 1), (1 << bits) - 1
    out = []
    for value in range(1 << step):
        crc = value << (bits - step) if bits >= step else value
        for _ in range(step):
            crc = ((crc << 1) ^ poly if crc & top else crc << 1) & mask
        out.append(crc)
    return out


_CRC8 = _crc_table(0x07, 8, 8)
_CRC16: list[int] = []


def crc8(raw: bytes) -> int:
    crc = 0
    for byte in raw:
        crc = _CRC8[crc ^ byte]
    return crc


def crc16(raw: bytes) -> int:
    """CRC-16 0x8005 de 2 em 2 bytes."""
    if not _CRC16:
        _CRC16.extend(_crc_table(0x8005, 16, 16))
    table = _CRC16
    crc = 0
    even = len(raw) & ~1
    words = array("H", raw[:even])
    if struct.pack("=H", 1) == b"\x01\x00":
        words.byteswap()
    for word in words:
        crc = table[crc ^ word]
    if len(raw) & 1:
        crc = ((crc << 8) & 0xFFFF) ^ table[((crc >> 8) ^ raw[-1])]
    return crc


def read_flac(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Flac(data, src.size, builder, "FLAC", "RFC 9639", ">").run()


class _Flac(_Frames):
    def run(self) -> None:
        root = self.root
        self.info: dict = {}
        self.id3()
        base = root.pos
        root.tag("magic", "Assinatura")
        last = False
        while not last and root.pos + 4 <= self.size:
            start = root.pos
            word = struct.unpack(">I", self.d[start : start + 4])[0]
            last, kind, size = bool(word >> 31), (word >> 24) & 127, word & 0xFFFFFF
            stop = start + 4 + size
            name = _FLAC_KINDS.get(kind, f"Bloco {kind}")
            box = root.box("metadata", name, min(stop, self.size), help=_FLAC_HELP.get(kind, ""))
            box.num("kind", "Tipo", "B", lambda v, n=name: f"{v & 127} · {n}{', último' if v >> 7 else ''}")
            box.num("size", "Tamanho", "u24", size_text)
            shown = {0: self.stream, 2: self.application, 3: self.seek, 4: self.comments, 6: self.picture}.get(kind, lambda _b: "")(box)
            if kind == 1:
                shown = f"{size_text(size)}{', zerados' if box.spare() else ', com conteúdo'}"
            box.data("Dados")
            box.close(shown or size_text(size))
            if stop > self.size:
                box.note("GEN_SIZE", "medium", f"Bloco {name} passa do fim: faltam {size_text(stop - self.size)}", causes=["arquivo cortado", "tamanho alterado"])
                break
        self.audio()
        self.tail("do FLAC")
        i = self.info
        total = i.get("samples") or 0
        if total and self.read_samples != total and self.count:
            root.note("GEN_FIELD", "medium", f"STREAMINFO declara {fmt.num(total)} amostras por canal, e os quadros somam {fmt.num(self.read_samples)}",
                      base + 8, base + 42, ["áudio cortado ou acrescentado", "gravação interrompida"])
        shown = f"{fmt.num(i['rate'])} Hz · {i['bits']} bits · {_channels(i['channels'])}" if i else "sem STREAMINFO"
        self.done(shown, channels=i.get("channels"), input_rate=i.get("rate"))

    def stream(self, box: Box) -> str:
        box.num("min_block", "Menor bloco", "H", lambda v: f"{fmt.num(v)} amostras")
        box.num("max_block", "Maior bloco", "H", lambda v: f"{fmt.num(v)} amostras")
        self.info["min_frame"] = box.num("min_frame", "Menor quadro", "u24", lambda v: size_text(v) if v else "não informado") or 0
        box.num("max_frame", "Maior quadro", "u24", lambda v: size_text(v) if v else "não informado")

        def unpack(value: int) -> dict:
            return {"rate": value >> 44, "channels": ((value >> 41) & 7) + 1, "bits": ((value >> 36) & 31) + 1, "samples": value & ((1 << 36) - 1)}

        def show(value: int) -> str:
            v = unpack(value)
            return f"{fmt.num(v['rate'])} Hz, {_channels(v['channels'])}, {v['bits']} bits, {fmt.num(v['samples'])} amostras"

        value = box.num("format", "Taxa, canais, bits e amostras", "Q", show, "Quatro valores empacotados em 64 bits.")
        if value is not None:
            self.info.update(unpack(value))
        box.text("md5", "MD5 das amostras", 16, lambda raw: raw.hex() if raw.strip(b"\0") else "não informado",
                 "Calculado sobre o áudio descomprimido, quando o arquivo foi codificado.", category="crc")
        i = self.info
        return f"{fmt.num(i['rate'])} Hz · {i['bits']} bits · {_channels(i['channels'])}" if "rate" in i else ""

    @staticmethod
    def application(box: Box) -> str:
        raw = box.tag("application", "Programa")
        return tag_of(raw) if raw else ""

    def seek(self, box: Box) -> str:
        rate = self.info.get("rate") or 0
        total = (box.end - box.pos) // 18
        for i in range(min(total, 5000)):
            raw = self.d[box.pos : box.pos + 18]
            sample, offset, size = struct.unpack(">QQH", raw)
            text = "reservado" if sample == (1 << 64) - 1 else f"amostra {fmt.num(sample)}" + (f" ({fmt.clock(sample / rate)})" if rate else "") + f" · posição {fmt.num(offset)}"
            box.text("point", f"Ponto {i}", 18, lambda _raw, t=text: t, category="crc", help=f"Bloco de {size} amostras. A posição conta do primeiro quadro.")
        return plural(total, "ponto", "pontos")

    @staticmethod
    def comments(box: Box) -> str:
        size = box.num("vendor_size", "Tamanho do nome", "I", size_text, endian="<")
        vendor = box.text("vendor", "Programa", size or 0)
        count = box.num("count", "Quantidade", "I", endian="<") or 0
        for _ in range(min(count, 2000)):
            if box.pos + 4 > box.end:
                break
            size = struct.unpack("<I", box.w.d[box.pos : box.pos + 4])[0]
            stop = box.pos + 4 + size
            if stop > box.end:
                break
            name, _sep, value = box.w.d[box.pos + 4 : stop].decode("utf-8", "replace").partition("=")
            box.text("comment", name[:40] or "Etiqueta", 4 + size, lambda _raw, v=value: text_of(v.encode()))
        return f"{plural(count, 'etiqueta', 'etiquetas')} · {text_of(vendor or b'')}"

    @staticmethod
    def picture(box: Box) -> str:
        box.num("use", "Uso", "I", lambda v: {0: "0 · outro", 3: "3 · capa", 4: "4 · contracapa"}.get(v, str(v)))
        size = box.num("mime_size", "Tamanho do tipo", "I", size_text)
        mime = box.text("mime", "Tipo MIME", size or 0)
        size = box.num("text_size", "Tamanho da descrição", "I", size_text)
        box.text("text", "Descrição", size or 0)
        width = box.num("width", "Largura", "I", lambda v: f"{v} px")
        height = box.num("height", "Altura", "I", lambda v: f"{v} px")
        box.num("depth", "Bits por pixel", "I")
        box.num("colors", "Cores", "I")
        box.num("size", "Tamanho da imagem", "I", size_text)
        box.data("Imagem")
        return f"{text_of(mime or b'')} · {width} × {height}"

    def head(self, pos: int) -> dict | None:
        """Cabeçalho de quadro com CRC-8 correto, ou None."""
        raw = self.d[pos : pos + 16]
        if len(raw) < 6 or raw[0] != 0xFF or raw[1] & 0xFE != 0xF8 or raw[3] & 1:
            return None
        block, rate, channels, bits = raw[2] >> 4, raw[2] & 15, raw[3] >> 4, (raw[3] >> 1) & 7
        if not block or rate == 15 or channels > 10 or bits == 3:
            return None
        lead = raw[4]
        ones = 8 - (lead ^ 0xFF).bit_length()
        if ones in (1, 8):
            return None
        extra, number = max(0, ones - 1), lead & (0x7F >> ones)
        at = 5
        for byte in raw[at : at + extra]:
            if byte & 0xC0 != 0x80:
                return None
            number = (number << 6) | (byte & 63)
        at += extra
        size = _BLOCK.get(block, 0)
        if block in (6, 7):
            size = int.from_bytes(raw[at : at + block - 5], "big") + 1
            at += block - 5
        if rate in (12, 13, 14):
            wide = 1 if rate == 12 else 2
            value = int.from_bytes(raw[at : at + wide], "big")
            hertz = value * (1000 if rate == 12 else 1 if rate == 13 else 10)
            at += wide
        else:
            hertz = _FLAC_RATE.get(rate) or self.info.get("rate") or 0
        if at >= len(raw) or crc8(raw[:at]) != raw[at]:
            return None
        return {"size": at + 1, "samples": size, "rate": hertz, "number": number, "variable": raw[1] & 1, "channels": channels}

    def audio(self) -> None:
        root = self.root
        self.read_samples = 0
        least = max(self.info.get("min_frame") or 0, 8)
        check = self.size <= CRC_LIMIT
        wrong: list[list[int]] = []
        jumps = 0
        expected: int | None = None
        head = self.head(root.pos) if root.pos < self.size else None
        if head is None and root.pos < self.size:
            stop = self.find(root.pos, None)
            if stop < self.size:
                self.stray(root, stop, "antes do primeiro quadro", causes=["conteúdo corrompido ou sobrescrito"])
                head = self.head(stop)
        while head is not None:
            start = root.pos
            stop = self.find(start + max(least, head["size"] + 2), head)
            if stop >= self.size:
                stop = self.ending(start, head)
            good = not check or crc16(self.d[start : stop - 2]) == struct.unpack(">H", self.d[stop - 2 : stop])[0]
            if not good:
                wrong.append([start, stop - start])
            if expected is not None and head["number"] != expected:
                jumps += 1
                if jumps <= 100:
                    root.note("GEN_FIELD", "medium", f"Numeração salta de {fmt.num(expected)} para {fmt.num(head['number'])} no quadro {self.count}",
                              start, start + head["size"], ["quadros retirados ou inseridos", "junção de gravações"])
            expected = head["number"] + (head["samples"] if head["variable"] else 1)
            self.read_samples += head["samples"]
            self.frame(stop, head["samples"] / (head["rate"] or 1), lambda box, h=head, g=good: self.fill(box, h, g, check))
            head = self.head(root.pos) if root.pos < self.size else None
        if wrong:
            root.w.b.finding("GEN_CHECKSUM", "high", f"CRC de {plural(len(wrong), 'quadro', 'quadros')} FLAC não confere", wrong[:200],
                             causes=["conteúdo alterado depois da gravação", "arquivo cortado", "erro de cópia"])
        if not check:
            self.b.summary["crc_checked"] = False

    def find(self, pos: int, head: dict | None) -> int:
        """Próximo quadro: o de número seguinte, ou outro que feche o CRC-16 do atual."""
        if head is None:
            return next((m.start() for m in _SYNC.finditer(self.d, pos) if self.head(m.start())), self.size)
        start = self.root.pos
        follow = head["number"] + (head["samples"] if head["variable"] else 1)
        doubt = None
        for found in _SYNC.finditer(self.d, pos):
            at = found.start()
            if doubt is not None and at - start > 1 << 20:
                break
            other = self.head(at)
            if not other or other["variable"] != head["variable"]:
                continue
            if other["number"] == follow or crc16(self.d[start:at]) == 0:
                return at
            doubt = doubt or at
        return doubt or self.size

    def ending(self, start: int, head: dict) -> int:
        """Fim do último quadro: etiqueta ou sobra no fim do arquivo não faz parte dele."""
        end = self.size
        if end - start > 1 << 20:
            return end
        raw = self.d[start:end]
        if crc16(raw) == 0:
            return end
        if not _CRC16:
            crc16(b"")
        table, crc, stop = _CRC16, 0, end
        for i, byte in enumerate(raw):
            crc = ((crc << 8) & 0xFFFF) ^ table[(crc >> 8) ^ byte]
            # CRC sobre o quadro inteiro, com o próprio CRC, dá zero.
            if crc == 0 and i > head["size"] + 4:
                stop = start + i + 1
        return stop

    def fill(self, box: Box, h: dict, good: bool, checked: bool) -> str:
        joint = {8: "esquerda e diferença", 9: "direita e diferença", 10: "média e diferença"}.get(h["channels"], "canais independentes")
        box.text("head", "Cabeçalho", h["size"], lambda _raw: f"{'amostra' if h['variable'] else 'número'} {fmt.num(h['number'])}, {fmt.num(h['samples'])} amostras, {joint}",
                 category="segment", help="Termina com CRC-8, conferido.")
        box.data("Subquadros", box.end - 2)
        state = "confere" if good else "não confere"
        box.num("crc", "CRC-16", "H", lambda v: f"{v:04X}" + (f" · {state}" if checked else ""), category="crc" if good else "invalid", status="field" if good else "invalid")
        return size_text(box.end - box.start)
