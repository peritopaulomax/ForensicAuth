"""Leitor físico de PDF: segmenta os bytes na ordem em que estão no arquivo.

Cabeçalho, objetos, tabela xref, trailer, startxref e %%EOF. Não segue referências, não abre
fluxos comprimidos e não monta páginas: a leitura lógica é do Inspetor PDF.
"""

from __future__ import annotations

import mmap
import re

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

SPEC = "ISO 32000"
MAX_DETAIL = 250_000
MAX_ENTRIES = 100_000
MAX_DEPTH = 60
MAX_SHOWN = 300
MAX_REPEATED = 100
MAX_ISLANDS = 5_000

_WS = re.compile(rb"(?:[\x00\t\n\x0c\r ]+|%(?!%EOF|PDF-)[^\r\n]*)*+")
_BLANK = re.compile(rb"[\x00\t\n\x0c\r ]*+")
_COMMENT = re.compile(rb"%[^\r\n]*")
_HEADER = re.compile(rb"%PDF-([^\r\n\x00\t ]*)")
_OBJECT = re.compile(rb"(\d{1,10})([\x00\t\n\x0c\r ]+)(\d{1,5})([\x00\t\n\x0c\r ]+)obj(?![A-Za-z])")
_BEFORE_OBJ = re.compile(rb"(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,5})[\x00\t\n\x0c\r ]+$")
_NEXT = re.compile(
    rb"(?<!\d)\d{1,10}[\x00\t\n\x0c\r ]+\d{1,5}[\x00\t\n\x0c\r ]+obj(?![A-Za-z])|(?<![A-Za-z])(?:startxref|xref|trailer)(?![A-Za-z])|%%EOF|%PDF-"
)
_ISLAND_END = re.compile(rb"(?<!\d)\d{1,10}[\x00\t\n\x0c\r ]+\d{1,5}[\x00\t\n\x0c\r ]+obj(?![A-Za-z])|endobj")
_STARTXREF = re.compile(rb"startxref[\x00\t\n\x0c\r ]*(\d+)?")
_SECTION = re.compile(rb"(\d{1,10})[ \t]+(\d{1,10})[ \t]*(?:\r\n|\r|\n)")
_ENTRY = re.compile(rb"(\d{10})[ ](\d{5})[ ]([nf])(?:[ \r\n]{1,2})?")
_NAME = re.compile(rb"/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*+")
_REF = re.compile(rb"(\d{1,10})[\x00\t\n\x0c\r ]+(\d{1,5})[\x00\t\n\x0c\r ]+R(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])")
_NUMBER = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)")
_WORD = re.compile(rb"(?:true|false|null)(?![A-Za-z])")
_HEX = re.compile(rb"<[0-9A-Fa-f\x00\t\n\x0c\r ]*+>")
_PAREN = re.compile(rb"\\.|[()]", re.S)
_ESCAPE = re.compile(rb"\\(\r\n|[0-7]{1,3}|.)", re.S)
_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"\n": b"", b"\r": b"", b"\r\n": b""}

_KEY_HELP = {
    "/Length": "Tamanho declarado do stream, em bytes.",
    "/Filter": "Compressão aplicada ao stream.",
    "/Type": "Tipo declarado pelo próprio objeto.",
    "/Size": "Quantidade declarada de objetos, contando o objeto 0.",
    "/Root": "Objeto que inicia a leitura lógica do documento.",
    "/Info": "Objeto com autor, programa e datas.",
    "/Prev": "Posição da tabela xref anterior. Indica atualização incremental ou PDF linearizado.",
    "/ID": "Dois identificadores: o primeiro nasce com o arquivo; o segundo muda a cada gravação.",
    "/Encrypt": "Objeto com os parâmetros de criptografia.",
}


class _Bad(Exception):
    pass


class _Value:
    __slots__ = ("kind", "start", "end", "shown", "items")

    def __init__(self, kind, start, end, shown="", items=None):
        self.kind, self.start, self.end, self.shown = kind, start, end, shown
        # Dicionário: (início da chave, chave, valor). Lista: (início, "[i]", valor).
        self.items: list[tuple[int, str, _Value]] = items or []

    def get(self, key: str) -> "_Value | None":
        return next((value for _at, name, value in self.items if name == key), None)

    def shows(self, key: str) -> str:
        value = self.get(key) if self.kind == "dict" else None
        return value.shown if value else ""


def _short(text: str) -> str:
    return text if len(text) <= MAX_SHOWN else f"{text[:MAX_SHOWN]}…"


def _plural(total: int, one: str, many: str) -> str:
    return f"{fmt.num(total)} {one if total == 1 else many}"


def _name(raw: bytes) -> str:
    raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), raw)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _string(raw: bytes) -> str:
    """Texto legível, ou só o tamanho quando é binário ou está cifrado."""
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        text = raw.decode("utf-16", "replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = raw[3:].decode("utf-8", "replace")
    else:
        text = raw.decode("latin-1")
    odd = sum(1 for c in text[:MAX_SHOWN] if not c.isprintable() and c not in "\r\n\t")
    if odd or "\ufffd" in text[:MAX_SHOWN]:
        return f"{_plural(len(raw), 'byte', 'bytes')} não textuais"
    return f'"{_short(" ".join(text.split()) if chr(10) in text or chr(13) in text else text)}"'


def _unescape(raw: bytes) -> bytes:
    def one(match):
        code = match[1]
        if code[:1].isdigit() and code[0] < 0x38:
            return bytes([int(code, 8) & 0xFF])
        return _ESCAPES.get(code, code)

    return _ESCAPE.sub(one, raw)


class _Pdf:
    def __init__(self, data, size: int, builder: MapBuilder):
        self.d = data
        self.size = size
        self.b = builder
        self.root = builder.add(None, "pdf", "PDF", "document", [[0, size]], paint=False, category="page", spec_ref=SPEC)
        self.objects: dict[int, list[tuple[int, int, int]]] = {}
        self.object_starts: dict[int, tuple[int, int]] = {}
        # Número, geração, posição declarada, início, fim e nó da entrada na tabela.
        self.entries: list[tuple[int, int, int, int, int, int]] = []
        self.pointers: list[tuple[int, int, int, int]] = []
        self.eofs: list[tuple[int, int]] = []
        self.known: dict[int, list[int]] | None = None
        self.detail_from: int | None = None
        self.linearized = False
        self.islands = 0

    # Nós

    def add(self, parent, name, label, type_name, start, end, **kw) -> int:
        kw.setdefault("spec_ref", SPEC)
        return self.b.add(parent, name, label, type_name, [[start, end - start]], paint=False, **kw)

    def frame(self, node: int, start: int, end: int, kids: list[tuple[int, int]]) -> None:
        """Bytes do item que não são de nenhum filho: espaços e delimitadores."""
        out = []
        cursor = start
        for lo, hi in [*kids, (end, end)]:
            if lo > cursor:
                out.append([cursor, lo - cursor])
            cursor = max(cursor, hi)
        if kids and out:
            self.b.frames[node] = out

    def paint(self, start: int, end: int, status: str = "field") -> None:
        self.b.coverage.paint(start, end - start, status)

    def ws(self, pos: int) -> int:
        return _WS.match(self.d, pos).end()

    # Valores

    def value(self, pos: int, depth: int = 0) -> _Value:
        d = self.d
        sign = d[pos : pos + 1]
        if depth > MAX_DEPTH:
            raise _Bad
        if d[pos : pos + 2] == b"<<":
            items = []
            at = self.ws(pos + 2)
            while d[at : at + 2] != b">>":
                key = _NAME.match(d, at)
                if not key:
                    raise _Bad
                inner = self.value(self.ws(key.end()), depth + 1)
                items.append((at, _name(key[0]), inner))
                at = self.ws(inner.end)
            return _Value("dict", pos, at + 2, f"<< {_plural(len(items), 'chave', 'chaves')} >>", items)
        if sign == b"[":
            items = []
            at = self.ws(pos + 1)
            while d[at : at + 1] != b"]":
                inner = self.value(at, depth + 1)
                items.append((at, f"[{len(items)}]", inner))
                at = self.ws(inner.end)
            if any(item[2].items for item in items):
                return _Value("array", pos, at + 1, f"[ {_plural(len(items), 'item', 'itens')} ]", items)
            shown = "[" + (", " if any(item[2].kind == "ref" for item in items[:60]) else " ").join(item[2].shown for item in items[:60]) + ("…" if len(items) > 60 else "") + "]"
            if len(items) > 60:
                shown = f"{_short(shown)} ({fmt.num(len(items))} itens)"
            return _Value("array", pos, at + 1, _short(shown))
        if sign == b"/":
            found = _NAME.match(d, pos)
            return _Value("name", pos, found.end(), _short(_name(found[0])))
        if sign == b"(":
            level = 0
            for mark in _PAREN.finditer(d, pos):
                if mark[0] == b"(":
                    level += 1
                elif mark[0] == b")":
                    level -= 1
                    if not level:
                        return _Value("string", pos, mark.end(), _string(_unescape(d[pos + 1 : mark.start()])))
            raise _Bad
        if sign == b"<":
            found = _HEX.match(d, pos)
            if not found:
                raise _Bad
            digits = re.sub(rb"[^0-9A-Fa-f]", b"", found[0])
            raw = bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
            marked = raw.startswith((b"\xfe\xff", b"\xff\xfe"))
            return _Value("string", pos, found.end(), _string(raw) if marked else _short(f"<{digits.decode().upper()}>"))
        for kind, pattern in (("ref", _REF), ("number", _NUMBER), ("literal", _WORD)):
            found = pattern.match(d, pos)
            if found:
                shown = f"objeto {int(found[1])}" if kind == "ref" else found[0].decode()
                if kind == "ref" and int(found[2]):
                    shown += f", geração {int(found[2])}"
                return _Value(kind, pos, found.end(), shown)
        raise _Bad

    _LOOK = {
        "dict": "page", "array": "page", "name": "metadata", "string": "header",
        "number": "segment", "ref": "crc", "literal": "codec",
    }

    def show(self, parent: int, start: int, label: str, value: _Value) -> None:
        node = self.add(
            parent, label, label, f"pdf_{value.kind}", start, value.end,
            display=value.shown, category=self._LOOK[value.kind], help=_KEY_HELP.get(label, ""),
        )
        self.items(node, start, value)

    def items(self, node: int, start: int, value: _Value) -> list[tuple[int, int]]:
        kids = []
        for at, label, inner in value.items:
            self.show(node, at, label, inner)
            kids.append((at, inner.end))
        self.frame(node, start, value.end, kids)
        return kids

    # Estruturas do arquivo

    def header(self, pos: int) -> int:
        found = _HEADER.match(self.d, pos)
        end = found.end()
        version = found[1].decode("latin-1")
        after = _BLANK.match(self.d, end).end()
        binary = _COMMENT.match(self.d, after)
        if binary and not any(byte > 127 for byte in binary[0]):
            binary = None
        stop = binary.end() if binary else end
        node = self.add(self.root, "header", "Cabeçalho", "pdf_header", pos, stop, display=f"PDF {version}", category="page")
        self.add(node, "signature", "Assinatura", "pdf_mark", pos, pos + 5, display="%PDF-", category="page")
        self.add(node, "version", "Versão", "pdf_number", pos + 5, end, display=version, category="segment",
                 help="Versão declarada no início. O documento pode declarar outra mais adiante.")
        kids = [(pos, pos + 5), (pos + 5, end)]
        if binary:
            self.add(node, "binary", "Marca de arquivo binário", "pdf_mark", after, stop, category="codec",
                     display=binary[0][1:9].hex(" ").upper(),
                     help="Comentário com bytes acima de 127, para programas de transferência tratarem o arquivo como binário.")
            kids.append((after, stop))
        self.frame(node, pos, stop, kids)
        self.paint(pos, stop)
        if pos == 0:
            self.b.summary["pdf_version"] = version
        return stop

    def lengths(self, number: int) -> list[int]:
        """Valores inteiros do objeto `number`, para /Length indireto."""
        if self.known is None:
            self.known = {}
            at = self.d.find(b"obj")
            while at >= 0:
                found = _BEFORE_OBJ.search(self.d[max(0, at - 24) : at])
                if found:
                    self.known.setdefault(int(found[1]), []).append(at + 3)
                at = self.d.find(b"obj", at + 3)
        out = []
        for at in reversed(self.known.get(number, [])):
            found = _NUMBER.match(self.d, self.ws(at))
            if found and found[0].isdigit():
                out.append(int(found[0]))
        return out

    def stream(self, pos: int, head: _Value) -> tuple[int, int, int, int | None]:
        """Início e fim dos dados, fim do `endstream` e tamanho declarado."""
        d = self.d
        start = pos + 6
        if d[start : start + 2] == b"\r\n":
            start += 2
        elif d[start : start + 1] in (b"\n", b"\r"):
            start += 1
        length = head.get("/Length")
        declared: list[int] = []
        if length is not None and length.kind == "number" and length.shown.isdigit():
            declared = [int(length.shown)]
        elif length is not None and length.kind == "ref":
            declared = self.lengths(int(_REF.match(d, length.start)[1]))
        for size in declared:
            end = start + size
            if end <= self.size:
                mark = _BLANK.match(d, end, min(self.size, end + 4)).end()
                if d[mark : mark + 9] == b"endstream":
                    return start, end, mark + 9, size
        first = declared[0] if declared else None
        mark = d.find(b"endstream", start)
        if mark < 0:
            return start, self.size, self.size, first
        end = mark
        if d[end - 2 : end] == b"\r\n":
            end -= 2
        elif d[end - 1 : end] in (b"\n", b"\r"):
            end -= 1
        return start, max(start, end), mark + 9, first

    def object(self, found: re.Match) -> int:
        d = self.d
        pos, number, generation = found.start(), int(found[1]), int(found[3])
        label = f"Objeto {number}" + (f" (geração {generation})" if generation else "")
        body = self.ws(found.end())
        value = None
        try:
            value = self.value(body)
            at = self.ws(value.end)
        except (_Bad, ValueError):
            at = body
        stream = None
        if value is not None and value.kind == "dict" and d[at : at + 6] == b"stream":
            stream = (at, *self.stream(at, value))
            at = self.ws(stream[3])
        closed = d[at : at + 6] == b"endobj"
        loose = None
        if not closed:
            # Conteúdo que não segue a sintaxe: vai até o endobj ou até o próximo objeto.
            stop = _ISLAND_END.search(d, at)
            until = stop.start() if stop else self.size
            if d[at:until].strip(b"\x00\t\n\x0c\r "):
                loose = (at, until)
            closed = bool(stop) and stop[0] == b"endobj"
            at = until if closed or loose else at
        end = at + 6 if closed else (loose[1] if loose else (stream[3] if stream else value.end if value else found.end()))

        detailed = len(self.b.nodes) < MAX_DETAIL
        if not detailed and self.detail_from is None:
            self.detail_from = pos
        node = self.add(
            self.root, f"obj_{number}_{generation}", label, "pdf_object", pos, end, display=self.describe(value, stream),
            category="page", status="field" if detailed else "opaque", help=self.object_help(value),
        )
        self.objects.setdefault(number, []).append((generation, pos, node))
        self.object_starts[pos] = (number, generation)
        if value is not None and value.kind == "dict" and value.get("/Linearized"):
            self.linearized = True
        kids = []
        if detailed:
            def part(name, text, kind, lo, hi, **kw):
                self.add(node, name, text, kind, lo, hi, **kw)
                kids.append((lo, hi))

            part("number", "Número", "pdf_number", *found.span(1), display=str(number), category="segment")
            part("generation", "Geração", "pdf_number", *found.span(3), display=str(generation), category="segment",
                 help="0 no objeto original. Cresce quando o número é reaproveitado.")
            part("open", "Início", "pdf_mark", found.end() - 3, found.end(), display="obj", category="codec")
            if value is not None:
                label_value = {"dict": "Dicionário", "array": "Lista"}.get(value.kind, "Valor")
                self.show(node, value.start, label_value, value)
                kids.append((value.start, value.end))
            if stream:
                self.stream_nodes(node, stream, value)
                kids.append((stream[0], stream[3]))
            if loose:
                part("loose", "Conteúdo fora da sintaxe", "pdf_loose", *loose, status="opaque")
            if closed:
                part("close", "Fim", "pdf_mark", end - 6, end, display="endobj", category="codec")
            self.frame(node, pos, end, kids)
            cursor = pos
            for lo, hi in ([stream[1:3]] if stream else []) + ([loose] if loose else []):
                self.paint(cursor, lo)
                self.paint(lo, hi, "opaque")
                cursor = hi
            self.paint(cursor, end)
        else:
            self.paint(pos, end, "opaque")
        self.object_findings(node, number, stream, loose, closed, pos, end)
        return end

    def object_findings(self, node, number, stream, loose, closed, pos, end) -> None:
        if stream:
            _at, start, stop, mark, declared = stream
            measured = stop - start
            if self.d[mark - 9 : mark] != b"endstream":
                self.b.finding("GEN_SIZE", "high", f"Stream do objeto {number} sem endstream", [[start, max(1, stop - start)]],
                               node_id=node, causes=["arquivo truncado", "marca removida"])
            elif declared is not None and declared != measured:
                gap = self.d[stop : mark - 9]
                if not measured <= declared <= measured + len(gap):
                    self.b.finding(
                        "GEN_SIZE", "medium",
                        f"Stream do objeto {number}: /Length declara {fmt.num(declared)} bytes, mas endstream aparece depois de {fmt.num(measured)}",
                        [[start, max(1, measured)]], node_id=node,
                        causes=["stream alterado sem corrigir o tamanho", "programa gerador com defeito"],
                    )
        if loose:
            self.b.finding("GEN_UNKNOWN", "low", f"Objeto {number} com conteúdo fora da sintaxe do PDF", [[loose[0], loose[1] - loose[0]]],
                           node_id=node, causes=["programa gerador com defeito", "conteúdo corrompido"])
        if not closed:
            self.b.finding("GEN_SIZE", "medium", f"Objeto {number} sem endobj", [[pos, end - pos]], node_id=node,
                           causes=["arquivo truncado", "programa gerador com defeito"])

    def stream_nodes(self, parent: int, stream, head: _Value) -> None:
        at, start, stop, mark, _declared = stream
        filters = head.shows("/Filter").strip("[]").replace("/", "")
        size = _plural(stop - start, "byte", "bytes")
        node = self.add(parent, "stream", "Stream", "pdf_stream", at, mark, category="page",
                        display=f"{size} · {filters}" if filters else size)
        kids = [(at, at + 6)]
        self.add(node, "stream_open", "Início", "pdf_mark", at, at + 6, display="stream", category="codec")
        if stop > start:
            self.add(node, "stream_data", "Dados", "pdf_data", start, stop, display=size, status="opaque",
                     help="Conteúdo bruto, sem descomprimir. Para ver o conteúdo lógico, use o Inspetor PDF.")
            kids.append((start, stop))
        if self.d[mark - 9 : mark] == b"endstream":
            self.add(node, "stream_close", "Fim", "pdf_mark", mark - 9, mark, display="endstream", category="codec")
            kids.append((mark - 9, mark))
        self.frame(node, at, mark, kids)

    @staticmethod
    def describe(value: _Value | None, stream) -> str:
        if value is None:
            return "conteúdo não interpretado"
        if value.kind != "dict":
            return value.shown
        kind = " ".join(x for x in (value.shows("/Type"), value.shows("/Subtype") or value.shows("/S")) if x.startswith("/"))
        if value.get("/Linearized"):
            kind = "/Linearized"
        size = f"stream de {_plural(stream[2] - stream[1], 'byte', 'bytes')}" if stream else ""
        return " · ".join(x for x in (kind, size) if x) or value.shown

    @staticmethod
    def object_help(value: _Value | None) -> str:
        kind = value.shows("/Type") if value else ""
        if kind == "/ObjStm":
            count = value.shows("/N")
            return f"Guarda {count} objetos comprimidos dentro do stream. Eles não aparecem nesta árvore física." if count.isdigit() else ""
        if kind == "/XRef":
            return "Tabela de referências em forma de stream. Faz o papel de xref e trailer."
        return ""

    def xref(self, pos: int) -> int:
        d = self.d
        kids = [(pos, pos + 4)]
        node = self.add(self.root, "xref", "Tabela xref", "pdf_xref", pos, pos + 4, category="page",
                        help="Lista a posição de cada objeto no arquivo.")
        self.add(node, "xref_open", "Início", "pdf_mark", pos, pos + 4, display="xref", category="codec")
        at = end = pos + 4
        total = 0
        while True:
            at = self.ws(at)
            head = _SECTION.match(d, at)
            if not head:
                break
            first, count = int(head[1]), int(head[2])
            rows = []
            cursor = _BLANK.match(d, head.end()).end()
            while len(rows) < count:
                entry = _ENTRY.match(d, cursor)
                if not entry:
                    break
                rows.append(entry)
                cursor = entry.end()
            stop = rows[-1].end(3) if rows else head.end(2)
            title = f"Objetos {first} a {first + count - 1}" if count > 1 else f"Objeto {first}" if count else "Seção vazia"
            section = self.add(node, "section", title, "pdf_section", at, stop, display=_plural(count, "entrada", "entradas"), category="page")
            inner = [(at, head.end(2))]
            self.add(section, "section_head", "Primeiro número e quantidade", "pdf_number", at, head.end(2),
                     display=f"{first} {count}", category="segment")
            for index, entry in enumerate(rows):
                used = entry[3] == b"n"
                offset, generation = int(entry[1]), int(entry[2])
                place = section
                if total < MAX_ENTRIES:
                    shown = f"posição {offset}" if used else "livre"
                    place = self.add(section, "entry", f"Objeto {first + index}", "pdf_entry", entry.start(), entry.end(3),
                             display=f"{shown}, geração {generation}" if generation and used else shown,
                             category="crc" if used else "codec",
                             help=f"Em hexadecimal: 0x{offset:X}." if used else "Número sem objeto em uso.")
                    inner.append((entry.start(), entry.end(3)))
                    total += 1
                if used:
                    self.entries.append((first + index, generation, offset, entry.start(), entry.end(3), place))
            self.frame(section, at, stop, inner)
            if len(rows) < count:
                self.b.finding("GEN_SIZE", "medium", f"Tabela xref declara {fmt.num(count)} entradas e tem {fmt.num(len(rows))}",
                               [[at, stop - at]], node_id=section, causes=["tabela alterada", "programa gerador com defeito"])
            kids.append((at, stop))
            at = end = stop
        self.b.update(node, ranges=[[pos, end - pos]], display=_plural(sum(1 for _ in kids) - 1, "seção", "seções"))
        self.frame(node, pos, end, kids)
        self.paint(pos, end)
        return end

    def trailer(self, pos: int) -> int:
        node = self.add(self.root, "trailer", "Trailer", "pdf_trailer", pos, pos + 7, category="page",
                        help="Diz onde começa a leitura lógica e quantos objetos há.")
        end = pos + 7
        self.add(node, "trailer_open", "Início", "pdf_mark", pos, end, display="trailer", category="codec")
        try:
            value = self.value(self.ws(end))
        except (_Bad, ValueError):
            value = None
        kids = [(pos, end)]
        if value is not None and value.kind == "dict":
            for at, label, inner in value.items:
                self.show(node, at, label, inner)
                kids.append((at, inner.end))
            end = value.end
            facts = [f"{key[1:]} {value.shows(key)}" for key in ("/Size", "/Root") if value.shows(key)]
            self.b.update(node, display=" · ".join(facts) or value.shown)
        else:
            self.b.finding("GEN_SIZE", "medium", "Trailer sem dicionário legível", [[pos, 7]], node_id=node,
                           causes=["arquivo corrompido", "edição manual"])
        self.b.update(node, ranges=[[pos, end - pos]])
        self.frame(node, pos, end, kids)
        self.paint(pos, end)
        return end

    def startxref(self, found: re.Match) -> int:
        pos, end = found.span()
        target = int(found[1]) if found[1] else None
        node = self.add(self.root, "startxref", "startxref", "pdf_startxref", pos, end, category="page",
                        display="sem posição" if target is None else f"posição {target}",
                        help="Diz em que byte começa a última tabela de referências.")
        if target is None:
            self.paint(pos, pos + 9)
            self.b.update(node, ranges=[[pos, 9]])
            return pos + 9
        self.add(node, "startxref_open", "Início", "pdf_mark", pos, pos + 9, display="startxref", category="codec")
        self.add(node, "startxref_value", "Posição da tabela", "pdf_number", *found.span(1), display=str(target),
                 category="segment", help=f"Em hexadecimal: 0x{target:X}.")
        self.frame(node, pos, end, [(pos, pos + 9), found.span(1)])
        self.paint(pos, end)
        self.pointers.append((target, *found.span(1), node))
        return end

    def run(self) -> None:
        d, size = self.d, self.size
        pos = 0
        kids: list[tuple[int, int]] = []
        while pos < size:
            at = _BLANK.match(d, pos).end()
            self.paint(pos, at)
            pos = at
            if pos >= size:
                break
            sign = d[pos : pos + 1]
            found = None
            if d[pos : pos + 5] == b"%PDF-":
                end = self.header(pos)
            elif d[pos : pos + 5] == b"%%EOF":
                end = pos + 5
                self.eofs.append((pos, self.add(self.root, "eof", "%%EOF", "pdf_eof", pos, end, category="codec")))
                self.paint(pos, end)
            elif sign == b"%" and self.readable(pos):
                end = _COMMENT.match(d, pos).end()
                self.add(self.root, "comment", "Comentário", "pdf_comment", pos, end, category="crc",
                         display=_short(d[pos + 1 : min(end, pos + 1 + MAX_SHOWN)].decode("latin-1").strip()))
                self.paint(pos, end)
            elif (found := _OBJECT.match(d, pos)) is not None:
                end = self.object(found)
            elif d[pos : pos + 9] == b"startxref":
                end = self.startxref(_STARTXREF.match(d, pos))
            elif d[pos : pos + 4] == b"xref":
                end = self.xref(pos)
            elif d[pos : pos + 7] == b"trailer":
                end = self.trailer(pos)
            else:
                follow = _NEXT.search(d, pos + 1) if self.islands < MAX_ISLANDS else None
                self.islands += 1
                end = follow.start() if follow else size
                self.add(self.root, "island", "Trecho fora da estrutura", "unknown", pos, end, status="unknown",
                         display=_plural(end - pos, "byte", "bytes"))
                self.paint(pos, end, "unknown")
                last = not follow and bool(self.eofs)
                self.b.finding(
                    "GEN_TRAILING" if last else "GEN_UNKNOWN", "medium",
                    f"{fmt.num(end - pos)} bytes depois do último %%EOF" if last
                    else f"{fmt.num(end - pos)} bytes fora de qualquer estrutura do PDF",
                    [[pos, end - pos]], causes=["dados anexados", "resto de edição", "objeto corrompido"],
                )
            kids.append((pos, end))
            pos = end
        self.frame(self.root, 0, size, kids)

    def readable(self, pos: int) -> bool:
        line = self.d[pos : min(self.size, _COMMENT.match(self.d, pos).end(), pos + 200)]
        return sum(1 for byte in line if byte < 32 and byte != 9) == 0

    # Conferências entre partes

    def points_to(self, target: int, number: int | None, generation: int | None) -> bool:
        if target >= self.size:
            return False
        found = _OBJECT.match(self.d, _BLANK.match(self.d, target).end())
        if number is None:
            at = _BLANK.match(self.d, target).end()
            return bool(found) or self.d[at : at + 4] == b"xref"
        return bool(found) and (int(found[1]), int(found[3])) == (number, generation)

    def finish(self) -> None:
        b = self.b
        wrong = [e for e in self.entries if e[0] and not self.points_to(e[2], e[0], e[1])]
        if wrong:
            one = len(wrong) == 1
            b.finding(
                "GEN_POINTER", "medium",
                f"{_plural(len(wrong), 'entrada', 'entradas')} da tabela xref não {'aponta' if one else 'apontam'} para o objeto indicado",
                [[e[3], e[4] - e[3]] for e in wrong[:200]],
                causes=["bytes inseridos ou removidos sem refazer a tabela", "programa gerador com defeito"],
                data={"objetos": [e[0] for e in wrong[:200]]},
            )
            for entry in wrong[:200]:
                item = b.node(entry[5])
                while item is not None and not item["has_finding"]:
                    item["has_finding"] = True
                    item = b.node(item["parent_id"]) if item["parent_id"] is not None else None
        for target, start, end, node in self.pointers:
            # Zero é o valor normal na primeira parte de um PDF linearizado.
            if not (target == 0 and self.linearized) and not self.points_to(target, None, None):
                b.finding("GEN_POINTER", "medium", f"startxref aponta para {target}, onde não há tabela de referências",
                          [[start, end - start]], node_id=node,
                          causes=["bytes inseridos ou removidos", "programa gerador com defeito"])
        repeated = {number: found for number, found in self.objects.items() if len(found) > 1}
        for number, found in repeated.items():
            places = ", ".join(f"0x{pos:X}" for _gen, pos, _node in found[:10])
            for order, (_gen, _pos, node) in enumerate(found, 1):
                item = b.node(node)
                b.update(node, display=f"versão {order} de {len(found)} · {item['display']}",
                         help=" ".join(x for x in (item["help"], f"O número {number} aparece {len(found)} vezes no arquivo: {places}.") if x))
        if repeated:
            numbers = list(repeated)[:MAX_REPEATED]
            b.finding(
                "PDF_REPEATED_OBJECT", "info",
                f"{_plural(len(repeated), 'número de objeto aparece', 'números de objeto aparecem')} mais de uma vez",
                [[repeated[n][-1][1], b.node(repeated[n][-1][2])["ranges"][0][1]] for n in numbers],
                causes=["documento salvo de novo por atualização incremental", "assinatura digital ou preenchimento de formulário"],
                data={"objetos": numbers},
            )
        for order, (_pos, node) in enumerate(self.eofs, 1):
            b.update(node, display=f"{order} de {len(self.eofs)}" if len(self.eofs) > 1 else "fim do arquivo")
        if len(self.eofs) > 1:
            b.finding(
                "PDF_MULTIPLE_EOF", "info", f"O arquivo tem {len(self.eofs)} marcas %%EOF", [[pos, 5] for pos, _node in self.eofs[:200]],
                causes=["PDF linearizado"] if self.linearized and len(self.eofs) == 2 else ["atualizações incrementais", "PDF linearizado"],
            )
        elif not self.eofs:
            b.finding("GEN_SIZE", "medium", "Arquivo sem a marca %%EOF", [[self.size - 1, 1]], causes=["arquivo truncado"])
        total = sum(len(found) for found in self.objects.values())
        if not total:
            b.finding("GEN_UNKNOWN", "medium", "Nenhum objeto PDF localizado", [[0, self.size]])
        if self.detail_from is not None:
            b.partial = True
            b.update(self.root, status="opaque")
            b.stop_reason = f"Objetos a partir do byte {fmt.num(self.detail_from)} aparecem sem os campos internos"
        b.update(self.root, display=_plural(total, "objeto", "objetos"))
        b.summary["objects"] = total


def read_pdf(src: ByteSource, builder: MapBuilder) -> None:
    builder.summary["format_label"] = "PDF"
    with open(src.path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
        pdf = _Pdf(data, src.size, builder)
        pdf.run()
        pdf.finish()
