"""Leitor de RIFF: WAV (inclui BWF e RF64), AVI (inclui OpenDML) e os blocos de outros tipos, como WebP.

O arquivo é uma sequência de blocos: identificador de 4 letras, tamanho e dados. LIST e RIFF contêm
outros blocos. Não decodifica áudio nem vídeo.
"""

from __future__ import annotations

import mmap
import re
import struct
import uuid

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import Box, Walker
from forensics.binary_map.readers.tiff import Tiff
from forensics.binary_map.source import ByteSource

MAX_DETAIL = 240_000
MAX_NODES = 400_000
MAX_ENTRIES = 60_000
MAX_SECONDS = 20_000
MAX_REGIONS = 20_000
MAX_RESYNC = 1_000
MAX_TEXT = 300
MAX_DEPTH = 12
UNSET = 0xFFFFFFFF

_FOURCC = re.compile(rb"[A-Za-z0-9_ .\-]{4}")
_BLOCK = re.compile(rb"\d\d(?:dc|db|wb|pc|tx|sb|iv|__)|ix\d\d")
_RESYNC = re.compile(rb"\d\d(?:dc|db|wb|pc)|ix\d\d|idx1|LIST|JUNK")
_MEDIA = {b"dc": "vids", b"db": "vids", b"iv": "vids", b"__": "vids", b"wb": "auds", b"tx": "txts", b"sb": "txts"}

FORMATS = {
    0x0001: "PCM", 0x0002: "ADPCM Microsoft", 0x0003: "PCM em ponto flutuante", 0x0006: "A-law", 0x0007: "µ-law",
    0x0011: "ADPCM IMA", 0x0031: "GSM 6.10", 0x0040: "G.721 ADPCM", 0x0045: "G.726 ADPCM", 0x0050: "MPEG camada I/II",
    0x0055: "MP3", 0x0092: "AC-3 S/PDIF", 0x00FF: "AAC", 0x0160: "WMA 1", 0x0161: "WMA 2", 0x0162: "WMA Pro",
    0x1610: "AAC HE", 0x2000: "AC-3", 0x2001: "DTS", 0x674F: "Vorbis", 0xF1AC: "FLAC", 0xFFFE: "Extensível",
}
_LINEAR = {0x0001, 0x0003, 0x0006, 0x0007}
_GUID_TAIL = bytes.fromhex("000000001000800000aa00389b71")

INFO = {
    "INAM": "Título", "IART": "Artista", "ICRD": "Data de criação", "ISFT": "Programa", "ICMT": "Comentário",
    "ICOP": "Direitos autorais", "IGNR": "Gênero", "IPRD": "Álbum ou produto", "ITRK": "Faixa", "IPRT": "Faixa",
    "IENG": "Engenheiro", "ITCH": "Técnico", "ISRC": "Fonte", "ISBJ": "Assunto", "IKEY": "Palavras-chave",
    "IDIT": "Data de digitalização", "ISMP": "Código de tempo", "IMED": "Mídia", "ISRF": "Forma da fonte",
    "IARL": "Local do arquivo", "ICMS": "Contratante", "ILNG": "Idioma", "IMIT": "Informações adicionais",
}
HELP = {
    "fmt": "Diz como as amostras estão gravadas.",
    "data": "Amostras de áudio.",
    "fact": "Quantidade de amostras por canal, usada em áudio comprimido.",
    "bext": "Extensão Broadcast Wave: origem, data e hora da gravação.",
    "iXML": "Metadados de gravação em XML.",
    "C2PA": "Manifesto C2PA: declaração assinada sobre a origem e as edições do arquivo.",
    "axml": "Metadados em XML.",
    "_PMX": "Metadados XMP.",
    "XMP": "Metadados XMP.",
    "EXIF": "Metadados Exif.",
    "id3": "Etiqueta ID3, a mesma do MP3.",
    "ID3": "Etiqueta ID3, a mesma do MP3.",
    "cue": "Marcadores de posição no áudio.",
    "smpl": "Dados para instrumentos e repetição em laço.",
    "inst": "Parâmetros de instrumento.",
    "PEAK": "Pico de cada canal.",
    "ds64": "Tamanhos de 64 bits, para arquivos acima de 4 GB.",
    "JUNK": "Reserva de espaço. Leitores ignoram o conteúdo.",
    "PAD": "Reserva de espaço. Leitores ignoram o conteúdo.",
    "FLLR": "Reserva de espaço. Leitores ignoram o conteúdo.",
    "avih": "Cabeçalho principal do AVI.",
    "strh": "Cabeçalho do fluxo.",
    "strf": "Formato do fluxo.",
    "strn": "Nome do fluxo.",
    "strd": "Dados extras do fluxo, em geral do equipamento ou do codec.",
    "indx": "Índice OpenDML do fluxo.",
    "vprp": "Propriedades do vídeo.",
    "dmlh": "Total de quadros do arquivo OpenDML.",
    "idx1": "Índice: tipo, posição e tamanho de cada bloco de movi.",
}
LISTS = {
    "hdrl": "cabeçalhos", "strl": "fluxo", "odml": "extensão OpenDML", "INFO": "informações",
    "movi": "quadros e áudio", "adtl": "textos dos marcadores", "rec": "grupo de blocos",
}
_SPARE = {"JUNK", "PAD", "FLLR", "FAKE", "filr", "junk"}
_WEBP_FLAGS = ((0x02, "animação"), (0x04, "XMP"), (0x08, "Exif"), (0x10, "transparência"), (0x20, "perfil ICC"))
_AVI_FLAGS = ((0x10, "tem índice"), (0x20, "exige índice"), (0x100, "intercalado"), (0x800, "índice confiável"),
              (0x10000, "arquivo de captura"), (0x20000, "protegido por direitos"))


def _plural(total: int, one: str, many: str) -> str:
    return f"{fmt.num(total)} {one if total == 1 else many}"


def _bytes(total: int) -> str:
    return _plural(total, "byte", "bytes")


def _text(raw: bytes) -> str:
    raw = raw.split(b"\0", 1)[0]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else f"{text[:MAX_TEXT]}…"


def _tag(raw: bytes) -> str:
    """FourCC legível; código sem letras aparece em hexadecimal."""
    return raw.decode("ascii").rstrip() if all(31 < b < 127 for b in raw) and raw.strip() else "0x" + raw.hex().upper()


class _Host(Box):
    """Permite ao leitor de TIFF trabalhar dentro de um bloco RIFF."""

    def __init__(self, riff: "_Riff", parent: int, start: int, end: int):
        walker = Walker.__new__(Walker)
        walker.d, walker.size, walker.b, walker.spec, walker.endian = riff.d, riff.size, riff.b, "TIFF 6.0", "<"
        walker.quiet, walker.detail_from, walker.over, walker.rest = True, None, 0, None
        super().__init__(walker, walker.add(parent, "tiff", "TIFF interno", "bin_list", start, end, category="page"), start, end)


class _Stream:
    def __init__(self, node: int):
        self.node = node
        self.kind = ""
        self.scale = self.rate = self.start = self.length = 0
        self.length_at: tuple[int, int] | None = None
        self.per_second = 0
        self.blocks = 0
        self.bytes = 0

    @property
    def step(self) -> float:
        return self.scale / self.rate if self.scale and self.rate else 0.0


class _Riff:
    def __init__(self, data, size: int, builder: MapBuilder, kind: str, label: str):
        self.d, self.size, self.b, self.kind = data, size, builder, kind
        self.e = ">" if data[:4] == b"RIFX" else "<"
        self.spec = {"wav": "RIFF/WAVE", "avi": "RIFF/AVI", "riff": "RIFF"}[kind]
        self.root = builder.add(None, kind, label, "document", [[0, size]], paint=False, category="page", spec_ref=self.spec)
        self.big: dict[str, int] = {}
        self.unset: list[tuple[str, int]] = []
        self.short: list[tuple[str, int, int]] = []
        self.format: dict | None = None
        self.datas: list[tuple[int, int, int]] = []
        self.formats = 0
        self.fact: tuple[int, int, int] | None = None
        self.streams: list[_Stream] = []
        self.avih: dict | None = None
        self.total_opendml: int | None = None
        # Blocos de movi: posição, identificador, tamanho e nó.
        self.blocks: list[tuple[int, bytes, int, int | None]] = []
        self.movi: int | None = None
        self.index: list[tuple[int, bytes, int, int, int]] = []
        self.index_node: int | None = None
        self.index_range = (0, 0)
        self.segments = 0
        self.resyncs = 0
        self.detail_from: int | None = None
        # Trechos não detalhados do bloco em leitura; o terceiro valor diz se já foram pintados.
        self.media: list[tuple[int, int, int]] = []
        self.canvas: tuple[int, int] | None = None
        self.clock = 0.0
        self.frames = 0

    # Nós

    def add(self, parent, name, label, type_name, start, end, **kw) -> int:
        kw.setdefault("spec_ref", self.spec)
        return self.b.add(parent, name, label, type_name, [[start, end - start]], paint=False, **kw)

    def frame(self, node: int, start: int, end: int, kids: list[tuple[int, int]]) -> None:
        out = []
        cursor = start
        for lo, hi in [*sorted(kids), (end, end)]:
            if lo > cursor:
                out.append([cursor, lo - cursor])
            cursor = max(cursor, hi)
        if kids and out:
            self.b.frames[node] = out

    def paint(self, start: int, end: int, status: str = "field") -> None:
        self.b.coverage.paint(start, end - start, status)

    def u32(self, pos: int) -> int:
        return struct.unpack_from(self.e + "I", self.d, pos)[0]

    def fields(self, parent: int, pos: int, end: int, spec: list[tuple], kids: list[tuple[int, int]]) -> tuple[dict, int]:
        """Lê campos em sequência. Cada item: (chave, rótulo, tipo, texto, ajuda). Para no fim do bloco."""
        values: dict = {}
        for key, label, code, *rest in spec:
            size = int(code[:-1]) if code[-1] == "s" else struct.calcsize("<" + code)
            if pos + size > end:
                break
            shown = rest[0] if rest else None
            note = rest[1] if len(rest) > 1 else ""
            if code[-1] == "s":
                value = self.d[pos : pos + size]
                display = shown(value) if shown else _text(value)
                type_name, category = "bin_text", "header"
                if size == 4:
                    type_name, category = "bin_id", "codec"
            else:
                found = struct.unpack_from(self.e + code, self.d, pos)
                value = found[0] if len(found) == 1 else found
                display = shown(value) if callable(shown) else fmt.num(value) if len(found) == 1 else " ".join(map(str, found))
                type_name, category = "bin_number", "segment"
            values[key] = value
            self.add(parent, key, label, type_name, pos, pos + size, display=display, help=note, category=category)
            kids.append((pos, pos + size))
            pos += size
        return values, pos

    def rest(self, parent: int, pos: int, end: int, kids, label="Dados extras", opaque=True, **kw) -> None:
        if pos >= end:
            return
        kw.setdefault("display", _bytes(end - pos))
        self.add(parent, "rest", label, "bin_data", pos, end, status="opaque" if opaque else "field", **kw)
        kids.append((pos, end))
        if opaque:
            self.media.append((pos, end, 0))

    # Percurso

    def sized(self, name: str, pos: int, size: int, limit: int, container: bool) -> int:
        """Fim real do conteúdo que começa em `pos`, tratando tamanho não preenchido e arquivo cortado."""
        if size == UNSET and name in self.big:
            size = self.big[name]
        room = limit - pos
        follows = room >= 8 and _FOURCC.fullmatch(self.d[pos : pos + 4]) and self.u32(pos + 4) <= room - 8
        if size == UNSET or (size == 0 and room > 8 and (container or name == "data") and not (follows and not container)):
            self.unset.append((name, pos))
            return limit
        if size > room:
            self.short.append((name, pos, size - room))
            return limit
        return pos + size

    def known(self, pos: int, limit: int) -> bool:
        """Parece começo de bloco: 4 letras e um tamanho que cabe."""
        return pos + 8 <= limit and bool(_FOURCC.fullmatch(self.d[pos : pos + 4])) and self.u32(pos + 4) <= limit - pos - 8

    def run(self) -> None:
        pos = 0
        kids: list[tuple[int, int]] = []
        while pos + 12 <= self.size and self.d[pos : pos + 4] in (b"RIFF", b"RIFX", b"RF64", b"BW64"):
            magic = self.d[pos : pos + 4].decode()
            form = _tag(self.d[pos + 8 : pos + 12])
            if magic in ("RF64", "BW64") and self.d[pos + 12 : pos + 16] == b"ds64" and pos + 36 <= self.size:
                whole, data = struct.unpack_from("<QQ", self.d, pos + 20)
                self.big = {magic: whole, "data": data}
            end = self.sized(magic, pos + 8, self.u32(pos + 4), self.size, True)
            end = max(end, pos + 12)
            self.segments += 1
            node = self.add(self.root, "riff", f"{magic} {form}", "bin_list", pos, end, category="page",
                            help="Bloco principal: contém todos os outros.")
            inner: list[tuple[int, int]] = []
            self.fields(node, pos, pos + 12, [
                ("magic", "Assinatura", "4s", _tag),
                ("size", "Tamanho", "I", self.size_text, "Bytes depois deste campo."),
                ("form", "Tipo", "4s", _tag),
            ], inner)
            self.paint(pos, pos + 12)
            total = self.walk(node, form, pos + 12, end, inner, 1)
            self.b.update(node, display=_plural(total, "bloco", "blocos"))
            self.frame(node, pos, end, inner)
            kids.append((pos, end))
            pos = end
            if pos < self.size and (end - kids[-1][0]) % 2 and self.d[pos : pos + 1] == b"\0" and not self.known(pos, self.size):
                self.paint(pos, pos + 1, "padding")
                pos += 1
        if pos < self.size:
            self.add(self.root, "tail", "Bytes depois do fim declarado", "unknown", pos, self.size, status="unknown",
                     display=_bytes(self.size - pos))
            self.paint(pos, self.size, "unknown")
            self.b.finding("GEN_TRAILING", "medium", f"{fmt.num(self.size - pos)} bytes depois do fim declarado no cabeçalho RIFF",
                           [[pos, self.size - pos]],
                           causes=["dados anexados", "gravação continuada sem corrigir o tamanho", "etiqueta de outro programa"])
            kids.append((pos, self.size))
        self.frame(self.root, 0, self.size, kids)

    @staticmethod
    def size_text(value: int) -> str:
        return "não preenchido" if value == UNSET else _bytes(value)

    def walk(self, parent: int, form: str, pos: int, end: int, kids: list[tuple[int, int]], depth: int) -> int:
        count = 0
        while pos < end:
            if not self.d[pos : pos + 4].strip(b"\0") or end - pos < 8 or not _FOURCC.fullmatch(self.d[pos : pos + 4]):
                pos = self.gap(parent, form, pos, end, kids)
                continue
            count += 1
            raw = self.d[pos : pos + 4]
            if form in ("movi", "rec") and _BLOCK.fullmatch(raw):
                stop = self.block(parent, pos, end, kids)
            else:
                stop = self.chunk(parent, form, pos, end, depth)
                kids.append((pos, stop))
            pos = stop
        return count

    def gap(self, parent: int, form: str, pos: int, end: int, kids) -> int:
        """Bytes que não formam bloco: zeros, ou trecho ilegível até o próximo bloco de movi."""
        stop = end
        if form in ("movi", "rec") and self.resyncs < MAX_RESYNC:
            for found in _RESYNC.finditer(self.d, pos + 1, end):
                if self.known(found.start(), end):
                    stop = found.start()
                    break
        self.resyncs += 1
        zeros = stop - pos <= 1 << 24 and not self.d[pos:stop].strip(b"\0")
        if zeros:
            self.add(parent, "zeros", "Preenchimento com zeros", "bin_data", pos, stop, status="padding", display=_bytes(stop - pos))
            self.paint(pos, stop, "padding")
        else:
            node = self.add(parent, "gap", "Trecho fora dos blocos", "unknown", pos, stop, status="unknown", display=_bytes(stop - pos))
            self.paint(pos, stop, "unknown")
            self.b.finding("GEN_UNKNOWN", "medium", f"{fmt.num(stop - pos)} bytes que não formam um bloco RIFF", [[pos, stop - pos]],
                           node_id=node, causes=["tamanho errado no bloco anterior", "conteúdo corrompido ou sobrescrito"])
        kids.append((pos, stop))
        return stop

    def padded(self, name: str, stop: int, end: int, size: int, node: int) -> int:
        """Bloco de tamanho ímpar leva um byte de alinhamento."""
        if not size % 2 or stop >= end:
            return stop
        if self.d[stop] != 0 and self.known(stop, end) and not self.known(stop + 1, end):
            self.b.finding("GEN_SIZE", "low", f"Bloco {name} de tamanho ímpar sem o byte de alinhamento", [[max(0, stop - 1), 1]],
                           node_id=node, causes=["programa gerador com defeito"])
            return stop
        return stop + 1

    def chunk(self, parent: int, form: str, pos: int, end: int, depth: int) -> int:
        raw = self.d[pos : pos + 4]
        name = _tag(raw)
        size = self.u32(pos + 4)
        body = pos + 8
        if raw == b"LIST" and size != 0 and size < 4:
            raw = b"list"
        container = raw == b"LIST"
        stop = self.sized(_tag(self.d[body : body + 4]) if container else name, body, size, end, container)
        kids: list[tuple[int, int]] = []
        mark = len(self.media)
        if container:
            inner = _tag(self.d[body : body + 4]) if body + 4 <= stop else ""
            node = self.add(parent, "list", f"LIST {inner}".rstrip(), "bin_list", pos, stop, category="page",
                            help=f"Lista de {LISTS[inner]}." if inner in LISTS else "Lista de blocos.")
            self.fields(node, pos, stop, [("id", "Identificador", "4s", _tag), ("size", "Tamanho", "I", self.size_text),
                                          ("form", "Tipo", "4s", _tag)], kids)
            self.paint(pos, min(stop, body + 4))
            if inner == "strl":
                self.streams.append(_Stream(node))
            if inner == "movi" and self.movi is None:
                self.movi = body
            if depth >= MAX_DEPTH:
                self.rest(node, body + 4, stop, kids)
                self.paint(body + 4, stop, "opaque")
                total = 0
            else:
                total = self.walk(node, inner, body + 4, stop, kids, depth + 1)
            shown = _plural(total, "bloco", "blocos")
            if inner == "strl":
                shown = self.stream_text(self.streams[-1], len(self.streams) - 1) or shown
            self.b.update(node, display=shown)
            after = self.padded(name, stop, end, size, node)
        else:
            node = self.add(parent, "chunk", name, "bin_chunk", pos, stop, category="page", help=HELP.get(name, ""))
            self.fields(node, pos, stop, [("id", "Identificador", "4s", _tag), ("size", "Tamanho", "I", self.size_text)], kids)
            display = self.body(node, name, form, body, stop, kids)
            self.b.update(node, display=display or _bytes(stop - body))
            after = self.padded(name, stop, end, size, node)
            cursor = pos
            for lo, hi, painted in sorted(self.media[mark:]):
                if lo < cursor:
                    continue
                self.paint(cursor, lo)
                if not painted:
                    self.paint(lo, hi, "opaque")
                cursor = hi
            self.paint(cursor, stop)
        if after > stop:
            self.add(node, "pad", "Byte de alinhamento", "bin_data", stop, after, status="padding", display=f"{self.d[stop]:02X}")
            self.paint(stop, after, "padding")
            kids.append((stop, after))
            self.b.update(node, ranges=[[pos, after - pos]])
        self.frame(node, pos, after, kids)
        return after

    # Conteúdo de cada bloco

    def body(self, node: int, name: str, form: str, pos: int, end: int, kids) -> str:
        if pos >= end:
            return "vazio"
        if name in _SPARE:
            zeros = end - pos <= 1 << 24 and not self.d[pos:end].strip(b"\0")
            self.rest(node, pos, end, kids, "Reserva zerada" if zeros else "Conteúdo da reserva")
            return f"{_bytes(end - pos)}, {'zerados' if zeros else 'com conteúdo'}"
        if form == "INFO":
            shown = _text(self.d[pos:end])
            self.b.update(node, label=f"{name} ({INFO[name]})" if name in INFO else name)
            self.rest(node, pos, end, kids, "Texto", opaque=False, display=shown, category="header")
            return shown
        reader = {
            "fmt": self.fmt, "fact": self.fact_, "data": self.data, "bext": self.bext, "cue": self.cue, "smpl": self.smpl,
            "inst": self.inst, "ds64": self.ds64, "labl": self.note, "note": self.note, "ltxt": self.ltxt, "avih": self.avih_,
            "strh": self.strh, "strf": self.strf, "dmlh": self.dmlh, "indx": self.indx, "idx1": self.idx1,
        }.get(name)
        if self.kind == "riff":
            reader = {"VP8X": self.vp8x, "VP8": self.vp8, "VP8L": self.vp8l, "ANIM": self.anim, "ANMF": self.anmf, "ALPH": self.alph, "EXIF": self.exif}.get(name)
        if reader:
            return reader(node, pos, end, kids)
        if name in ("iXML", "axml", "_PMX", "XMP", "strn"):
            shown = _text(self.d[pos : min(end, pos + 4096)])
            self.rest(node, pos, end, kids, "Texto", opaque=False, display=shown, category="header")
            return shown if name == "strn" else _bytes(end - pos)
        self.rest(node, pos, end, kids, "Dados")
        return _bytes(end - pos)

    def fmt(self, node, pos, end, kids) -> str:
        self.formats += 1
        found, text = self.wave_format(node, pos, end, kids)
        if self.format is None:
            self.format = {**found, "node": node, "range": [pos, end - pos]}
        return text

    def wave_format(self, node, pos, end, kids) -> tuple[dict, str]:
        v, at = self.fields(node, pos, end, [
            ("tag", "Formato", "H", lambda x: f"{x} · {FORMATS.get(x, 'não catalogado')}"),
            ("channels", "Canais", "H"),
            ("rate", "Taxa de amostragem", "I", lambda x: f"{fmt.num(x)} Hz"),
            ("per_second", "Bytes por segundo", "I"),
            ("align", "Bytes por bloco", "H", None, "Uma amostra de todos os canais, em PCM."),
            ("bits", "Bits por amostra", "H"),
            ("extra", "Tamanho da extensão", "H", _bytes),
        ], kids)
        code = v.get("tag")
        if code == 0xFFFE:
            more, at = self.fields(node, at, end, [
                ("valid", "Bits válidos", "H"),
                ("mask", "Posição dos canais", "I", lambda x: f"0x{x:X}"),
                ("sub", "Subformato", "16s", self.guid, "Formato real das amostras."),
            ], kids)
            sub = more.get("sub", b"")
            if sub[2:] == _GUID_TAIL:
                code = struct.unpack("<H", sub[:2])[0]
        self.rest(node, at, end, kids)
        v["code"] = code
        parts = [FORMATS.get(code, f"formato {code}")]
        if v.get("bits"):
            parts.append(f"{v['bits']} bits")
        if v.get("rate"):
            parts.append(f"{fmt.num(v['rate'])} Hz")
        if v.get("channels"):
            parts.append({1: "mono", 2: "estéreo"}.get(v["channels"], f"{v['channels']} canais"))
        return v, " · ".join(parts)

    @staticmethod
    def guid(raw: bytes) -> str:
        if raw[2:] == _GUID_TAIL:
            code = struct.unpack("<H", raw[:2])[0]
            return f"{code} · {FORMATS.get(code, 'não catalogado')}"
        return str(uuid.UUID(bytes_le=raw)).upper()

    def fact_(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [("samples", "Amostras por canal", "I")], kids)
        self.rest(node, at, end, kids)
        if "samples" not in v:
            return ""
        self.fact = (v["samples"], pos, node)
        return _plural(v["samples"], "amostra", "amostras")

    def data(self, node, pos, end, kids) -> str:
        if self.kind != "wav":
            self.rest(node, pos, end, kids, "Dados")
            return ""
        self.datas.append((node, pos, end))
        f = self.format or {}
        speed = f.get("per_second") or 0
        align = f.get("align") or 1
        if not speed:
            self.rest(node, pos, end, kids, "Amostras")
            return _bytes(end - pos)
        seconds = (end - pos) / speed
        total = int(-(-(end - pos) // speed))
        if f.get("code") in _LINEAR and speed % align == 0 and 1 < total <= MAX_SECONDS:
            for i in range(total):
                lo, hi = pos + i * speed, min(end, pos + (i + 1) * speed)
                self.add(node, "second", f"{fmt.clock(i)} a {fmt.clock((hi - pos) / speed)}", "bin_data", lo, hi, status="opaque",
                         display=_bytes(hi - lo), time=float(i), duration=(hi - lo) / speed)
                kids.append((lo, hi))
            self.media.append((pos, end, 0))
        else:
            self.rest(node, pos, end, kids, "Amostras", time=0.0, duration=seconds)
        return f"{fmt.clock(seconds)} · {_bytes(end - pos)}"

    def bext(self, node, pos, end, kids) -> str:
        rate = (self.format or {}).get("rate")

        def since(value: int) -> str:
            return f"{fmt.num(value)} amostras" + (f" · {self.long_clock(value / rate)} desde a meia-noite" if rate else "")

        def level(value: int) -> str:
            return "não informado" if value == 0x7FFF else fmt.dec(value / 100)

        # Os campos de volume só existem a partir da versão 2; antes, são reservados.
        version = struct.unpack_from(self.e + "H", self.d, pos + 346)[0] if pos + 348 <= end else 0
        loudness = [
            ("loudness", "Volume integrado", "h", level),
            ("loudness_range", "Faixa de volume", "h", level),
            ("peak", "Pico verdadeiro", "h", level),
            ("momentary", "Volume momentâneo máximo", "h", level),
            ("short_term", "Volume de curto prazo máximo", "h", level),
        ] if version >= 2 else []
        v, at = self.fields(node, pos, end, [
            ("description", "Descrição", "256s"),
            ("originator", "Originador", "32s"),
            ("reference", "Referência", "32s"),
            ("date", "Data", "10s"),
            ("hour", "Hora", "8s"),
            ("time_reference", "Referência de tempo", "Q", since, "Posição da primeira amostra desde a meia-noite."),
            ("version", "Versão", "H"),
            ("umid", "UMID", "64s", lambda x: x.hex().upper() if x.strip(b"\0") else "vazio"),
            *loudness,
            ("reserved", "Reservado", "180s" if loudness else "190s", lambda x: "com conteúdo" if x.strip(b"\0") else "zerado"),
        ], kids)
        if at < end:
            self.rest(node, at, end, kids, "Histórico de codificação", opaque=False, display=_text(self.d[at:end]), category="header")
        parts = [_text(v.get(key, b"")) for key in ("originator", "date", "hour")]
        return " · ".join(x for x in parts if x)

    @staticmethod
    def long_clock(seconds: float) -> str:
        whole = int(seconds)
        return f"{whole // 3600:02d}:{whole % 3600 // 60:02d}:{seconds - whole // 60 * 60:05.2f}".replace(".", ",")

    def cue(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [("count", "Quantidade", "I")], kids)
        rate = (self.format or {}).get("rate")
        for i in range(min(v.get("count", 0), (end - at) // 24, 5_000)):
            number, _position, where, _start, _block, sample = struct.unpack_from(self.e + "II4sIII", self.d, at)
            point = self.add(node, "cue", f"Marcador {number}", "bin_chunk", at, at + 24, category="page",
                             display=f"amostra {fmt.num(sample)}" + (f" · {fmt.clock(sample / rate)}" if rate else ""))
            inner: list[tuple[int, int]] = []
            self.fields(point, at, at + 24, [("id", "Número", "I"), ("position", "Ordem", "I"), ("chunk", "Bloco", "4s", _tag),
                                             ("chunk_start", "Início do bloco", "I"), ("block", "Início do trecho", "I"),
                                             ("sample", "Amostra", "I")], inner)
            kids.append((at, at + 24))
            at += 24
        self.rest(node, at, end, kids)
        return _plural(v.get("count", 0), "marcador", "marcadores")

    def note(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [("cue", "Marcador", "I")], kids)
        shown = _text(self.d[at:end])
        self.rest(node, at, end, kids, "Texto", opaque=False, display=shown, category="header")
        return f"marcador {v['cue']}: {shown}" if "cue" in v else ""

    def ltxt(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("cue", "Marcador", "I"), ("length", "Duração em amostras", "I"), ("purpose", "Finalidade", "4s", _tag),
            ("country", "País", "H"), ("language", "Idioma", "H"), ("dialect", "Dialeto", "H"), ("page", "Página de código", "H"),
        ], kids)
        self.rest(node, at, end, kids, "Texto", opaque=False, display=_text(self.d[at:end]), category="header")
        return f"marcador {v['cue']}: {_plural(v.get('length', 0), 'amostra', 'amostras')}" if "cue" in v else ""

    def smpl(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("maker", "Fabricante", "I"), ("product", "Produto", "I"), ("period", "Período da amostra (ns)", "I"),
            ("note", "Nota MIDI", "I"), ("fraction", "Ajuste fino", "I"), ("smpte", "Formato SMPTE", "I"),
            ("offset", "Deslocamento SMPTE", "I"), ("loops", "Laços", "I"), ("extra", "Dados extras", "I", _bytes),
        ], kids)
        self.rest(node, at, end, kids, "Laços e extras")
        return _plural(v.get("loops", 0), "laço", "laços")

    def inst(self, node, pos, end, kids) -> str:
        _v, at = self.fields(node, pos, end, [
            ("note", "Nota base", "B"), ("tune", "Afinação", "b"), ("gain", "Ganho (dB)", "b"), ("low", "Nota mais baixa", "B"),
            ("high", "Nota mais alta", "B"), ("soft", "Intensidade mínima", "B"), ("hard", "Intensidade máxima", "B"),
        ], kids)
        self.rest(node, at, end, kids)
        return ""

    def ds64(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("riff", "Tamanho do RIFF", "Q", _bytes), ("data", "Tamanho de data", "Q", _bytes),
            ("samples", "Amostras por canal", "Q"), ("table", "Itens na tabela", "I"),
        ], kids)
        self.rest(node, at, end, kids)
        return f"data de {_bytes(v['data'])}" if "data" in v else ""

    # WebP

    def vp8x(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("flags", "Opções", "I", lambda x: f"0x{x & 255:02X}" + "".join(f" · {text}" for bit, text in _WEBP_FLAGS if x & bit)),
            ("width", "Largura", "3s", lambda x: f"{int.from_bytes(x, 'little') + 1} px"),
            ("height", "Altura", "3s", lambda x: f"{int.from_bytes(x, 'little') + 1} px"),
        ], kids)
        self.rest(node, at, end, kids)
        if "height" not in v:
            return ""
        self.canvas = tuple(int.from_bytes(v[key], "little") + 1 for key in ("width", "height"))
        return f"{self.canvas[0]} × {self.canvas[1]}"

    def vp8(self, node, pos, end, kids) -> str:
        """Quadro com perdas: 3 bytes de opções, marca 9D 01 2A e dimensões."""
        v, at = self.fields(node, pos, end, [
            ("tag", "Opções do quadro", "3s", lambda x: f"{'quadro-chave' if not x[0] & 1 else 'quadro dependente'}, versão {(x[0] >> 1) & 7}, primeira partição de {_bytes(int.from_bytes(x, 'little') >> 5)}"),
            ("start", "Marca de início", "3s", lambda x: x.hex(" ").upper()),
            ("width", "Largura", "H", lambda x: f"{x & 0x3FFF} px"),
            ("height", "Altura", "H", lambda x: f"{x & 0x3FFF} px"),
        ], kids)
        self.rest(node, at, end, kids, "Imagem comprimida")
        if "height" not in v:
            return ""
        size = (v["width"] & 0x3FFF, v["height"] & 0x3FFF)
        self.canvas = self.canvas or size
        if v["start"] != b"\x9d\x01\x2a":
            self.b.finding("GEN_FIELD", "medium", "Quadro WebP sem a marca de início 9D 01 2A", [[pos + 3, 3]], node_id=node, causes=["conteúdo corrompido"])
        return f"com perdas · {size[0]} × {size[1]}"

    def vp8l(self, node, pos, end, kids) -> str:
        def unpack(x: int) -> tuple[int, int]:
            return (x & 0x3FFF) + 1, ((x >> 14) & 0x3FFF) + 1

        v, at = self.fields(node, pos, end, [
            ("start", "Marca de início", "B", lambda x: f"{x:02X}"),
            ("size", "Dimensões e transparência", "I", lambda x: "{} × {}".format(*unpack(x)) + (", com transparência" if x >> 28 & 1 else "")),
        ], kids)
        self.rest(node, at, end, kids, "Imagem comprimida")
        if "size" not in v:
            return ""
        self.canvas = self.canvas or unpack(v["size"])
        return "sem perdas · {} × {}".format(*unpack(v["size"]))

    def anim(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("background", "Cor de fundo", "I", lambda x: f"{x:08X}"),
            ("loops", "Repetições", "H", lambda x: "sem fim" if not x else fmt.num(x)),
        ], kids)
        self.rest(node, at, end, kids)
        return ("repete sem fim" if not v["loops"] else f"repete {_plural(v['loops'], 'vez', 'vezes')}") if "loops" in v else ""

    def anmf(self, node, pos, end, kids) -> str:
        """Quadro de animação: posição, tamanho, duração e os blocos da imagem."""
        def three(add: int, scale: int = 1):
            return lambda x: f"{(int.from_bytes(x, 'little') + add) * scale} px"

        v, at = self.fields(node, pos, end, [
            ("x", "Esquerda", "3s", three(0, 2)), ("y", "Topo", "3s", three(0, 2)),
            ("width", "Largura", "3s", three(1)), ("height", "Altura", "3s", three(1)),
            ("time", "Duração", "3s", lambda x: f"{fmt.num(int.from_bytes(x, 'little'))} ms"),
            ("flags", "Opções", "B", lambda x: f"0x{x:02X}{'' if x & 2 else ' · mistura com o anterior'}{' · limpa a área depois' if x & 1 else ''}"),
        ], kids)
        if "flags" not in v:
            return ""
        duration = int.from_bytes(v["time"], "little") / 1000
        self.b.update(node, label=f"ANMF {self.frames}", time=self.clock, duration=duration)
        self.b.add_unit(at, end - at, self.clock, duration, node, "quadro")
        shown = f"{fmt.clock(self.clock)} · {int.from_bytes(v['width'], 'little') + 1} × {int.from_bytes(v['height'], 'little') + 1}"
        self.walk(node, "ANMF", at, end, kids, 3)
        # Os blocos internos já pintaram a própria parte.
        self.media.append((at, end, 1))
        self.clock += duration
        self.frames += 1
        return shown

    def alph(self, node, pos, end, kids) -> str:
        _v, at = self.fields(node, pos, end, [("flags", "Opções", "B", lambda x: f"0x{x:02X} · {'comprimida' if x & 3 else 'sem compressão'}")], kids)
        self.rest(node, at, end, kids, "Transparência")
        return ""

    def exif(self, node, pos, end, kids) -> str:
        """O conteúdo é um TIFF inteiro."""
        start = pos + 6 if self.d[pos : pos + 6] == b"Exif\0\0" else pos
        if self.d[start : start + 2] not in (b"II", b"MM"):
            self.rest(node, pos, end, kids, "Dados")
            return ""
        host = _Host(self, node, start, end)
        Tiff(host, start, end).run()
        host.close(f"TIFF de {_bytes(end - start)}")
        kids.append((start, end))
        return "Exif"

    # AVI

    def avih_(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("step", "Microssegundos por quadro", "I", lambda x: fmt.num(x) + (f" · {fmt.dec(1e6 / x, 3)} quadros/s" if x else "")),
            ("speed", "Máximo de bytes por segundo", "I"),
            ("grain", "Alinhamento", "I"),
            ("flags", "Opções", "I", lambda x: f"0x{x:X}" + "".join(f" · {text}" for bit, text in _AVI_FLAGS if x & bit)),
            ("frames", "Total de quadros", "I"),
            ("initial", "Quadros iniciais", "I"),
            ("streams", "Fluxos", "I"),
            ("buffer", "Buffer sugerido", "I", _bytes),
            ("width", "Largura", "I", lambda x: f"{x} px"),
            ("height", "Altura", "I", lambda x: f"{x} px"),
            ("reserved", "Reservado", "16s", lambda x: "com conteúdo" if x.strip(b"\0") else "zerado"),
        ], kids)
        self.rest(node, at, end, kids)
        self.avih = {**v, "node": node, "pos": pos}
        if "height" not in v:
            return ""
        return f"{v['width']} × {v['height']} · {_plural(v['frames'], 'quadro', 'quadros')}"

    def strh(self, node, pos, end, kids) -> str:
        names = {"vids": "vídeo", "auds": "áudio", "txts": "texto", "mids": "MIDI", "iavs": "DV intercalado"}
        v, at = self.fields(node, pos, end, [
            ("kind", "Tipo", "4s", lambda x: f"{_tag(x)} · {names.get(_tag(x), 'não catalogado')}"),
            ("codec", "Codec", "4s", _tag),
            ("flags", "Opções", "I", lambda x: f"0x{x:X}"),
            ("priority", "Prioridade", "H"),
            ("language", "Idioma", "H"),
            ("initial", "Quadros iniciais", "I"),
            ("scale", "Escala", "I", None, "Taxa dividida por escala dá os quadros ou amostras por segundo."),
            ("rate", "Taxa", "I"),
            ("start", "Início", "I"),
            ("length", "Duração", "I", None, "Em quadros no vídeo; em amostras ou blocos no áudio."),
            ("buffer", "Buffer sugerido", "I", _bytes),
            ("quality", "Qualidade", "I", lambda x: "padrão" if x == UNSET else fmt.num(x)),
            ("sample", "Tamanho da amostra", "I", lambda x: "variável" if not x else _bytes(x)),
            ("area", "Área", "4h", None, "Esquerda, topo, direita e base."),
        ], kids)
        self.rest(node, at, end, kids)
        kind = _tag(v["kind"]) if "kind" in v else ""
        if self.streams:
            s = self.streams[-1]
            s.kind = kind
            s.scale, s.rate, s.start, s.length = (v.get(key, 0) for key in ("scale", "rate", "start", "length"))
            if "length" in v:
                s.length_at = (pos + 32, node)
        parts = [names.get(kind, kind)]
        if kind == "vids" and v.get("codec", b"\0").strip(b"\0"):
            parts.append(_tag(v["codec"]))
        if kind == "vids" and v.get("scale") and v.get("rate"):
            parts.append(f"{fmt.dec(v['rate'] / v['scale'], 3)} quadros/s")
        return " · ".join(x for x in parts if x)

    def strf(self, node, pos, end, kids) -> str:
        stream = self.streams[-1] if self.streams else None
        if stream and stream.kind == "auds":
            found, text = self.wave_format(node, pos, end, kids)
            stream.per_second = found.get("per_second") or 0
            return text
        if not stream or stream.kind not in ("vids", "iavs"):
            self.rest(node, pos, end, kids, "Dados")
            return ""
        v, at = self.fields(node, pos, end, [
            ("head", "Tamanho do cabeçalho", "I", _bytes),
            ("width", "Largura", "i", lambda x: f"{x} px"),
            ("height", "Altura", "i", lambda x: f"{x} px"),
            ("planes", "Planos", "H"),
            ("bits", "Bits por pixel", "H"),
            ("codec", "Compressão", "4s", lambda x: "sem compressão" if x == b"\0\0\0\0" else _tag(x)),
            ("image", "Tamanho da imagem", "I", _bytes),
            ("x", "Pixels por metro na horizontal", "i"),
            ("y", "Pixels por metro na vertical", "i"),
            ("colors", "Cores usadas", "I"),
            ("important", "Cores importantes", "I"),
        ], kids)
        self.rest(node, at, end, kids)
        if "codec" not in v:
            return ""
        codec = "sem compressão" if v["codec"] == b"\0\0\0\0" else _tag(v["codec"])
        return f"{v['width']} × {abs(v['height'])} · {codec} · {v['bits']} bits"

    def dmlh(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [("frames", "Total de quadros", "I")], kids)
        self.rest(node, at, end, kids)
        self.total_opendml = v.get("frames")
        return _plural(v["frames"], "quadro", "quadros") if v else ""

    def indx(self, node, pos, end, kids) -> str:
        v, at = self.fields(node, pos, end, [
            ("longs", "Palavras por entrada", "H"),
            ("sub", "Subtipo", "B"),
            ("kind", "Tipo de índice", "B", lambda x: {0: "índice de índices", 1: "índice de blocos"}.get(x, str(x))),
            ("count", "Entradas em uso", "I"),
            ("chunk", "Bloco indexado", "4s", _tag),
        ], kids)
        used = min(end, at + 12 + v.get("count", 0) * v.get("longs", 0) * 4)
        self.rest(node, at, min(end, at + 12), kids, "Base e reservado")
        self.rest(node, at + 12, used, kids, "Entradas")
        self.rest(node, max(used, at + 12), end, kids, "Espaço não usado")
        return _plural(v.get("count", 0), "entrada", "entradas")

    def stream_text(self, s: _Stream, number: int) -> str:
        kind = {"vids": "vídeo", "auds": "áudio", "txts": "texto"}.get(s.kind, s.kind)
        return f"fluxo {number} · {kind}" if kind else ""

    def block(self, parent: int, pos: int, end: int, kids) -> int:
        """Bloco de movi: um quadro de vídeo ou um trecho de áudio."""
        raw = self.d[pos : pos + 4]
        size = self.u32(pos + 4)
        body = pos + 8
        name = raw.decode()
        stop = body + size
        if size == UNSET or stop > end:
            if body + min(size, 1 << 30) < self.size and _RESYNC.search(self.d, body, min(end, body + (1 << 24))):
                # Tamanho impossível no meio do arquivo: o bloco vai até o próximo que faz sentido.
                stop = next((m.start() for m in _RESYNC.finditer(self.d, body, end) if self.known(m.start(), end)), end)
                self.b.finding("GEN_SIZE", "medium", f"Bloco {name} declara {fmt.num(size)} bytes, mais do que cabe", [[pos, 8]],
                               causes=["tamanho corrompido", "gravação interrompida"])
            else:
                self.short.append((name, body, stop - end))
                stop = end
        if raw[:2] == b"ix":
            node = self.add(parent, "ix", name, "bin_chunk", pos, stop, category="page", help="Índice OpenDML deste trecho.")
            inner: list[tuple[int, int]] = []
            mark = len(self.media)
            self.fields(node, pos, stop, [("id", "Identificador", "4s", _tag), ("size", "Tamanho", "I", _bytes)], inner)
            self.b.update(node, display=self.indx(node, body, stop, inner))
            self.frame(node, pos, stop, inner)
            del self.media[mark:]
            self.paint(pos, stop, "opaque")
            after = stop + (size % 2 if stop + size % 2 <= end else 0)
            kids.append((pos, stop))
            return after
        number = int(raw[:2])
        s = self.streams[number] if number < len(self.streams) else None
        media = s.kind if s and s.kind else _MEDIA.get(raw[2:], "")
        order = s.blocks if s else len(self.blocks)
        time = duration = None
        if s:
            if media == "vids" and s.step:
                time, duration = (s.start + order) * s.step, s.step
            elif media == "auds" and s.per_second:
                time, duration = s.bytes / s.per_second, (stop - body) / s.per_second
            s.blocks += 1
            s.bytes += stop - body
        same = sum(1 for other in self.streams if other.kind == media) > 1
        word = {"vids": "Quadro", "auds": "Áudio", "txts": "Texto"}.get(media, name)
        shown = _bytes(stop - body) if stop > body else "vazio: repete o quadro anterior" if media == "vids" else "vazio"
        if time is not None:
            shown = f"{fmt.clock(time)} · {shown}"
        after = stop + (1 if size % 2 and stop < end else 0)
        node = None
        if len(self.b.nodes) < MAX_NODES:
            node = self.add(parent, name, f"{word} do fluxo {number}, {order}" if same else f"{word} {order}", "bin_block", pos, after,
                            display=shown, status="opaque", category="payload", time=time, duration=duration)
            target = node
            if len(self.b.nodes) < MAX_DETAIL:
                self.add(node, "id", "Identificador", "bin_id", pos, pos + 4, display=name, category="codec")
                self.add(node, "size", "Tamanho", "bin_number", pos + 4, body, display=_bytes(size), category="segment")
                if stop > body:
                    target = self.add(node, "data", "Dados", "bin_data", body, stop, display=_bytes(stop - body), status="opaque")
                if after > stop:
                    self.add(node, "pad", "Byte de alinhamento", "bin_data", stop, after, display=f"{self.d[stop]:02X}", status="padding")
            if media == "vids" and time is not None and stop > body:
                self.b.add_unit(body, stop - body, time, duration, target, "quadro")
            kids.append((pos, after))
        elif self.detail_from is None:
            self.detail_from = pos
        self.blocks.append((pos, raw, size, node))
        if len(self.blocks) <= MAX_REGIONS:
            self.paint(pos, body)
            self.paint(body, after, "opaque")
        else:
            self.paint(pos, after, "opaque")
        return after

    def idx1(self, node, pos, end, kids) -> str:
        count = (end - pos) // 16
        self.index_node, self.index_range = node, (pos, end)
        for i in range(count):
            at = pos + i * 16
            raw, flags, where, size = struct.unpack_from(self.e + "4sIII", self.d, at)
            self.index.append((at, raw, flags, where, size))
            if i < MAX_ENTRIES and len(self.b.nodes) < MAX_NODES:
                self.add(node, "entry", f"Entrada {i}", "bin_entry", at, at + 16, category="crc",
                         display=f"{_tag(raw)} · posição {fmt.num(where)} · {_bytes(size)}" + (" · chave" if flags & 0x10 else ""))
                kids.append((at, at + 16))
        shown = min(count, MAX_ENTRIES)
        self.rest(node, pos + shown * 16, end, kids, "Demais entradas")
        return _plural(count, "entrada", "entradas")

    # Conferências

    def finish(self) -> None:
        b = self.b
        if self.kind == "riff":
            size = "{} × {}".format(*self.canvas) if self.canvas else _bytes(self.size)
            if self.frames:
                size += f" · {_plural(self.frames, 'quadro', 'quadros')} · {fmt.clock(self.clock)}"
                b.summary.update(frames=self.frames, unit_label="quadros", duration_s=round(self.clock, 3))
            b.update(self.root, display=size)
        if self.unset:
            names = ", ".join(dict.fromkeys(name for name, _pos in self.unset))
            b.finding("GEN_SIZE", "medium", f"Tamanho não preenchido em {names}", [[pos - 4, 4] for _name, pos in self.unset],
                      causes=["gravação interrompida antes de fechar o arquivo", "gravação contínua, sem voltar ao início"])
        if self.short:
            names = ", ".join(dict.fromkeys(name for name, _pos, _missing in self.short))
            missing = max(missing for _name, _pos, missing in self.short)
            b.finding("GEN_SIZE", "medium", f"O arquivo acaba antes do tamanho declarado em {names}: faltam {_bytes(missing)}",
                      [[pos - 4, 4] for _name, pos, _missing in self.short],
                      causes=["arquivo cortado", "gravação interrompida", "tamanho alterado"])
        if self.detail_from is not None:
            b.partial = True
            b.stop_reason = f"Blocos a partir do byte {fmt.num(self.detail_from)} não aparecem na árvore"
            b.update(self.root, status="opaque")
        if self.kind == "wav":
            self.finish_wav()
        elif self.kind == "avi":
            self.finish_avi()

    def finish_wav(self) -> None:
        b, f = self.b, self.format
        if f is None:
            b.finding("GEN_SIZE", "medium", "WAV sem o bloco fmt, que descreve as amostras", [[0, min(12, self.size)]],
                      causes=["arquivo cortado", "cabeçalho alterado"])
            return
        size = sum(end - pos for _node, pos, end in self.datas)
        speed, align, bits, channels, rate = (f.get(k) or 0 for k in ("per_second", "align", "bits", "channels", "rate"))
        if f.get("code") in _LINEAR and bits and channels:
            block = channels * ((bits + 7) // 8)
            if align != block or speed != rate * block:
                b.finding("GEN_FIELD", "medium",
                          f"Campos de fmt não combinam: {channels} canal(is), {bits} bits e {fmt.num(rate)} Hz pedem {block} bytes por bloco "
                          f"e {fmt.num(rate * block)} por segundo; o arquivo declara {align} e {fmt.num(speed)}",
                          [f["range"]], node_id=f["node"], causes=["cabeçalho editado", "programa gerador com defeito"])
            elif not self.unset and not self.short:
                for node, pos, end in self.datas:
                    if (end - pos) % block:
                        b.finding("GEN_SIZE", "low", f"data tem {fmt.num(end - pos)} bytes, que não completam a última amostra de {block} bytes",
                                  [[end - (end - pos) % block, (end - pos) % block]], node_id=node,
                                  causes=["corte fora do limite da amostra", "programa gerador com defeito"])
                if self.fact and self.fact[0] != size // block:
                    b.finding("GEN_FIELD", "low", f"fact declara {fmt.num(self.fact[0])} amostras por canal, e data contém {fmt.num(size // block)}",
                              [[self.fact[1], 4]], node_id=self.fact[2],
                              causes=["áudio cortado ou estendido sem corrigir o cabeçalho", "programa gerador com defeito"])
        for total, name in ((self.formats, "fmt"), (len(self.datas), "data")):
            if total > 1:
                b.finding("GEN_OVERLAP", "medium", f"WAV com {total} blocos {name}; o normal é um",
                          [[pos - 8, 8] for _node, pos, _end in self.datas] if name == "data" else [f["range"]],
                          causes=["junção de arquivos", "programa gerador com defeito"])
        if not self.datas:
            b.finding("GEN_SIZE", "medium", "WAV sem o bloco data, onde ficam as amostras", [[0, min(12, self.size)]], causes=["arquivo cortado"])
        shown = b.node(f["node"])["display"]
        # Em áudio comprimido, a taxa média é aproximada; fact dá a contagem exata.
        exact = self.fact[0] / rate if self.fact and rate and f.get("code") not in _LINEAR else None
        if exact or speed:
            seconds = exact or size / speed
            shown += f" · {fmt.clock(seconds)}"
            b.summary["duration_s"] = round(seconds, 6)
        b.summary["channels"] = channels
        b.summary["input_rate"] = rate
        b.update(self.root, display=shown)

    def finish_avi(self) -> None:
        b = self.b
        video = next((s for s in self.streams if s.kind == "vids"), None)
        frames = video.blocks if video else 0
        b.summary.update(frames=frames, unit_label="quadro")
        if self.movi is None:
            b.finding("GEN_SIZE", "medium", "AVI sem a lista movi, onde ficam os quadros", [[0, min(12, self.size)]], causes=["arquivo cortado"])
        if video and video.step:
            b.summary["duration_s"] = round(frames * video.step, 6)
        size = f"{self.avih['width']} × {self.avih['height']} · " if self.avih and "height" in self.avih else ""
        length = f" · {fmt.clock(frames * video.step)}" if video and video.step else ""
        b.update(self.root, display=f"{size}{_plural(frames, 'quadro', 'quadros')}{length}")
        for number, s in enumerate(self.streams):
            if s.kind != "vids" or s.length_at is None or self.movi is None or s.length == s.blocks:
                continue
            at, node = s.length_at
            b.finding("GEN_FIELD", "low" if abs(s.length - s.blocks) == 1 else "medium",
                      f"O cabeçalho do fluxo {number} declara {_plural(s.length, 'quadro', 'quadros')}, e o arquivo contém {fmt.num(s.blocks)}",
                      [[at, 4]], node_id=node,
                      causes=["gravação interrompida", "quadros retirados ou acrescentados sem corrigir o cabeçalho", "programa gerador com defeito"])
        self.check_index()

    def check_index(self) -> None:
        """Confere idx1 com os blocos realmente presentes em movi."""
        b = self.b
        entries = [entry for entry in self.index if entry[1][:2].isdigit()]
        if not entries or self.movi is None:
            return
        # O índice cobre só o primeiro RIFF. A posição pode contar de movi ou do início do arquivo.
        limit = self.index_range[0]
        real = {pos: (raw, size, node) for pos, raw, size, node in self.blocks if pos < limit}
        base = max((self.movi, 0), key=lambda start: sum(1 for entry in entries[:50] if start + entry[3] in real))
        seen = set()
        wrong = []
        for at, raw, flags, where, size in entries:
            found = real.get(base + where)
            if found is None or found[0] != raw or found[1] != size:
                if size:
                    wrong.append(at)
                continue
            seen.add(base + where)
            if flags & 0x10 and found[2] is not None and raw[2:] in (b"dc", b"db"):
                b.update(found[2], display=f"{b.node(found[2])['display']} · quadro-chave")
        if wrong:
            b.finding("GEN_POINTER", "medium", f"{_plural(len(wrong), 'entrada', 'entradas')} do índice idx1 não corresponde{'' if len(wrong) == 1 else 'm'} ao bloco indicado",
                      [[at, 16] for at in wrong[:200]], node_id=self.index_node,
                      causes=["bytes inseridos ou removidos sem refazer o índice", "programa gerador com defeito"])
        missing = [pos for pos, (_raw, size, _node) in real.items() if pos not in seen and size]
        if missing:
            b.finding("GEN_UNREFERENCED", "medium", f"{_plural(len(missing), 'bloco', 'blocos')} de movi não consta{'' if len(missing) == 1 else 'm'} no índice idx1",
                      [[pos, 8] for pos in missing[:200]],
                      causes=["quadros retirados do índice, que os tocadores deixam de mostrar", "gravação interrompida", "índice refeito em parte"])


def read_riff(src: ByteSource, builder: MapBuilder, kind: str) -> None:
    with open(src.path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        label = {"wav": "WAV", "avi": "AVI"}.get(kind) or {"WEBP": "WebP"}.get(_tag(data[8:12]), f"RIFF {_tag(data[8:12])}")
        builder.summary["format_label"] = label
        riff = _Riff(data, src.size, builder, kind, label)
        riff.run()
        riff.finish()
