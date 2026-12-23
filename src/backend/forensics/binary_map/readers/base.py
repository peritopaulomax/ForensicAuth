"""Peças comuns aos leitores de formatos binários: campos em sequência, cobertura e moldura."""

from __future__ import annotations

import datetime as dt
import mmap
import struct
from contextlib import contextmanager

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

MAX_DETAIL = 240_000
MAX_NODES = 400_000
MAX_REGIONS = 20_000
MAX_TEXT = 300


def plural(total: int, one: str, many: str) -> str:
    return f"{fmt.num(total)} {one if total == 1 else many}"


def size_text(total: int) -> str:
    return plural(total, "byte", "bytes")


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else f"{text[:MAX_TEXT]}…"


def text_of(raw: bytes, encoding: str | None = None) -> str:
    """Texto até o primeiro nulo, em UTF-8 ou Windows-1252."""
    if encoding:
        return short(raw.decode(encoding, "replace").split("\0", 1)[0])
    raw = raw.split(b"\0", 1)[0]
    try:
        return short(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return short(raw.decode("cp1252", "replace"))


def tag_of(raw: bytes) -> str:
    """Código de letras legível; sem letras, em hexadecimal."""
    return raw.decode("ascii").rstrip() if raw.strip() and all(31 < b < 127 for b in raw) else "0x" + raw.hex().upper()


def names(table: dict, missing: str = "não catalogado"):
    return lambda value: f"{value} · {table.get(value, missing)}"


def flags(table: tuple[tuple[int, str], ...], width: int = 2):
    def show(value: int) -> str:
        found = [text for bit, text in table if value & bit]
        return f"0x{value:0{width}X}" + (" · " + ", ".join(found) if found else "")

    return show


def moment(seconds: float, epoch: int = 1970) -> str:
    """Data e hora em UTC a partir de segundos desde o início do ano `epoch`."""
    try:
        return (dt.datetime(epoch, 1, 1) + dt.timedelta(seconds=seconds)).strftime("%d/%m/%Y %H:%M:%S UTC")
    except OverflowError:
        return "fora do intervalo"


class Box:
    """Nó com filhos lidos em sequência. Ao fechar, os bytes que sobram viram a moldura dele."""

    __slots__ = ("w", "id", "start", "end", "pos", "kids", "cut")

    def __init__(self, walker: "Walker", node_id: int | None, start: int, end: int):
        self.w, self.id, self.start, self.end, self.pos = walker, node_id, start, end, start
        self.kids: list[tuple[int, int]] = []
        self.cut = False

    def _leaf(self, key, label, type_name, end, **kw) -> int | None:
        node = self.w.add(self.id, key, label, type_name, self.pos, end, **kw)
        self.kids.append((self.pos, end))
        self.w.paint(self.pos, end, kw.get("status", "field"))
        self.pos = end
        return node

    def _room(self, size: int) -> bool:
        if self.pos + size > self.end:
            self.cut = True
            return False
        return True

    def num(self, key: str, label: str, code: str, show=None, help: str = "", endian: str | None = None, **kw):
        """Número. `code` é o de struct, ou "u24" para inteiro de 3 bytes. None quando não cabe."""
        endian = endian or self.w.endian
        size = 3 if code == "u24" else struct.calcsize("<" + code)
        if not self._room(size):
            return None
        raw = self.w.d[self.pos : self.pos + size]
        value = int.from_bytes(raw, "big" if endian == ">" else "little") if code == "u24" else struct.unpack(endian + code, raw)[0]
        kw.setdefault("category", "segment")
        self._leaf(key, label, "bin_number", self.pos + size, help=help,
                   display=show(value) if show else fmt.num(value) if isinstance(value, int) else fmt.dec(value, 4), **kw)
        return value

    def text(self, key: str, label: str, size: int, show=None, help: str = "", **kw):
        """Texto ou bytes interpretados por `show`. None quando não cabe."""
        if size < 0 or not self._room(size):
            return None
        raw = self.w.d[self.pos : self.pos + size]
        if size:
            kw.setdefault("category", "header")
            self._leaf(key, label, "bin_text", self.pos + size, display=(show or text_of)(raw), help=help, **kw)
        return raw

    def tag(self, key: str, label: str, size: int = 4, show=tag_of, help: str = "", **kw):
        if not self._room(size):
            return None
        raw = self.w.d[self.pos : self.pos + size]
        self._leaf(key, label, "bin_id", self.pos + size, display=show(raw), help=help, category="codec", **kw)
        return raw

    def data(self, label: str, end: int | None = None, status: str = "opaque", **kw) -> int | None:
        """Conteúdo não detalhado até `end`."""
        end = self.end if end is None else min(end, self.end)
        if end <= self.pos:
            return None
        kw.setdefault("display", size_text(end - self.pos))
        return self._leaf("data", label, "bin_data", end, status=status, **kw)

    def spare(self, end: int | None = None, label: str = "Preenchimento") -> bool:
        """Reserva: zerada vira preenchimento; com conteúdo, fica como não detalhada."""
        end = self.end if end is None else min(end, self.end)
        zeros = self.w.blank(self.pos, end)
        self.data(label if zeros else f"{label} com conteúdo", end, "padding" if zeros else "opaque")
        return zeros

    def box(self, key: str, label: str, end: int, kind: str = "bin_chunk", start: int | None = None, **kw) -> "Box":
        start = self.pos if start is None else start
        kw.setdefault("category", "page")
        inner = Box(self.w, self.w.add(self.id, key, label, kind, start, end, **kw), start, end)
        self.kids.append((start, end))
        self.pos = end
        return inner

    def close(self, display: str | None = None, end: int | None = None, **kw) -> None:
        if end is not None:
            self.end = end
        if display is not None:
            kw["display"] = display
        if self.id is None:
            return
        self.w.b.update(self.id, ranges=[[self.start, self.end - self.start]], **kw)
        out = []
        cursor = self.start
        for lo, hi in [*sorted(self.kids), (self.end, self.end)]:
            if lo > cursor:
                out.append([cursor, lo - cursor])
                self.w.paint(cursor, lo)
            cursor = max(cursor, hi)
        if self.kids and out:
            self.w.b.frames[self.id] = out

    def note(self, code: str, severity: str, message: str, start: int | None = None, end: int | None = None, causes=(), **kw) -> None:
        start = self.start if start is None else start
        end = self.end if end is None else end
        self.w.b.finding(code, severity, message, [[start, max(1, end - start)]], node_id=self.id, causes=list(causes), **kw)


class Walker:
    def __init__(self, data, size: int, builder: MapBuilder, label: str, spec: str, endian: str = "<"):
        self.d, self.size, self.b, self.spec, self.endian = data, size, builder, spec, endian
        builder.summary["format_label"] = label
        self.quiet = False
        self.over = 0
        self.rest: tuple[Box, int, int, int] | None = None
        self.detail_from: int | None = None
        self.root = Box(self, self.add(None, "root", label, "document", 0, size, category="page"), 0, size)

    def add(self, parent, key, label, type_name, start, end, **kw) -> int:
        kw.setdefault("spec_ref", self.spec)
        return self.b.add(parent, key, label, type_name, [[start, end - start]], paint=False, **kw)

    def paint(self, start: int, end: int, status: str = "field") -> None:
        if not self.quiet:
            self.b.coverage.paint(start, end - start, status)

    @contextmanager
    def silent(self, start: int, end: int, status: str = "opaque"):
        """Pinta o trecho todo de uma vez. Evita centenas de milhares de regiões na cobertura."""
        self.b.coverage.paint(start, end - start, status)
        before, self.quiet = self.quiet, True
        try:
            yield
        finally:
            self.quiet = before

    def blank(self, start: int, end: int) -> bool:
        return end - start <= 1 << 24 and not self.d[start:end].strip(b"\0")

    def detailed(self) -> bool:
        return len(self.b.nodes) < MAX_DETAIL

    def room(self) -> bool:
        return len(self.b.nodes) < MAX_NODES

    def skipped(self, pos: int) -> None:
        if self.detail_from is None:
            self.detail_from = pos

    def skip(self, parent: Box, end: int) -> None:
        """Trecho que passa do limite de itens: vai para um item só, contado como não detalhado."""
        start = parent.pos
        self.skipped(start)
        last = self.rest
        if last and last[0] is parent and last[3] == start and parent.kids and parent.kids[-1] == (last[2], start):
            self.b.update(last[1], ranges=[[last[2], end - last[2]]], display=size_text(end - last[2]))
            parent.kids[-1] = (last[2], end)
            self.rest = (parent, last[1], last[2], end)
        else:
            node = self.add(parent.id, "rest", "Itens não expandidos", "bin_data", start, end, status="opaque", category="payload", display=size_text(end - start))
            parent.kids.append((start, end))
            self.rest = (parent, node, start, end)
        self.paint(start, end, "opaque")
        parent.pos = end

    def unit(self, start: int, end: int, time: float, duration: float, node: int, kind: str = "quadro") -> None:
        if end > start:
            self.b.add_unit(start, end - start, time, duration, node, kind)

    def stray(self, box: Box, end: int, message: str, code: str = "GEN_UNKNOWN", label: str = "Trecho fora da estrutura", causes=()) -> None:
        """Bytes que não pertencem ao formato, com achado próprio."""
        start = box.pos
        if end <= start:
            return
        box.data(label, end, "unknown", category="unknown")
        self.b.finding(code, "medium", f"{size_text(end - start)} {message}", [[start, end - start]], node_id=box.id, causes=list(causes))

    @contextmanager
    def inside(self, short: bool):
        """Conta os blocos abertos que passam do fim, para o corte render um achado só."""
        self.over += short
        try:
            yield
        finally:
            self.over -= short

    def tail(self, what: str) -> None:
        """O que sobra depois do fim do formato."""
        root = self.root
        if root.pos < self.size and self.blank(root.pos, self.size):
            root.data("Zeros depois do fim", self.size, "padding")
        self.stray(root, self.size, f"depois do fim {what}", "GEN_TRAILING", "Bytes depois do fim",
                   ["dados anexados", "etiqueta de outro programa", "resto de gravação anterior"])

    def finish(self, display: str) -> None:
        extra = {}
        if self.detail_from is not None:
            self.b.partial = True
            self.b.stop_reason = f"Itens a partir do byte {fmt.num(self.detail_from)} não aparecem na árvore"
            extra["status"] = "opaque"
        self.root.close(display, self.size, **extra)


@contextmanager
def opened(src: ByteSource):
    with open(src.path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        yield data
