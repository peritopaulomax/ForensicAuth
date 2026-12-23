"""Leitores de XML e JSON: árvore aninhada, com a posição exata de cada item no arquivo.

Cada objeto, lista ou elemento guarda também a sua "moldura": os bytes que são dele e de nenhum
filho (chaves, vírgulas, marcações, espaços). Assim todo byte da grade leva a um item da árvore.
"""

from __future__ import annotations

import json
import re
from xml.parsers import expat

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

MAX_BYTES = 32 * 1024 * 1024
MAX_NODES = 300_000
MAX_DEPTH = 500
MAX_DISPLAY = 300
MAX_KEY_FINDINGS = 100

_BOMS = ((b"\xef\xbb\xbf", "utf-8", 1), (b"\xff\xfe", "utf-16-le", 2), (b"\xfe\xff", "utf-16-be", 2))


def _short(text: str) -> str:
    if len(text) <= MAX_DISPLAY:
        return text
    return f"{text[:MAX_DISPLAY]}… ({fmt.num(len(text))} caracteres)"


def _count(total: int, one: str, many: str) -> str:
    return f"{fmt.num(total)} {one if total == 1 else many}"


class _Text:
    """Bytes do arquivo vistos com um byte por unidade de código, para varrer UTF-8 e UTF-16 igual."""

    def __init__(self, data: bytes):
        self.data = data
        self.bom = 0
        self.unit = 1
        self.encoding = "utf-8"
        for mark, encoding, unit in _BOMS:
            if data.startswith(mark):
                self.bom, self.encoding, self.unit = len(mark), encoding, unit
                break
        body = data[self.bom :]
        if self.unit == 1:
            self.flat = body
        else:
            low, high = (0, 1) if self.encoding.endswith("le") else (1, 0)
            whole = len(body) // 2 * 2
            # Fora do ASCII vira 0xFF, que não se confunde com sinal da gramática.
            self.flat = bytes(a if b == 0 and a < 128 else 0xFF for a, b in zip(body[low:whole:2], body[high:whole:2]))

    def at(self, pos: int) -> int:
        return self.bom + pos * self.unit

    def span(self, start: int, end: int) -> list[list[int]]:
        return [[self.at(start), (end - start) * self.unit]]

    def text(self, start: int, end: int) -> str:
        return self.data[self.at(start) : self.at(end)].decode(self.encoding, "replace")


class _Tree:
    """Acrescenta nós até o limite e calcula a moldura de cada item com filhos."""

    def __init__(self, builder: MapBuilder, text: _Text, spec: str):
        self.b = builder
        self.t = text
        self.spec = spec
        self.cut: int | None = None

    def add(self, parent: int | None, name, label, type_name, start: int, end: int, **kw) -> int | None:
        if parent is None:
            return None
        if self.cut is None and len(self.b.nodes) >= MAX_NODES:
            self.cut = start
        if self.cut is not None:
            return None
        kw.setdefault("spec_ref", self.spec)
        return self.b.add(parent, name, label, type_name, self.t.span(start, end), paint=False, **kw)

    def close(self, node_id: int | None, start: int, end: int, kids: list[tuple[int, int]], **fields) -> None:
        if node_id is None:
            return
        if self.cut is not None and end > self.cut:
            fields["status"] = "opaque"  # inclui itens fora da árvore: não conta como examinado por inteiro
        self.b.update(node_id, ranges=self.t.span(start, end), **fields)
        if not kids:
            return
        frame = []
        cursor = start
        limit = end if self.cut is None else min(end, self.cut)
        for lo, hi in [*kids, (end, end)]:
            if min(lo, limit) > cursor:
                frame.append([self.t.at(cursor), (min(lo, limit) - cursor) * self.t.unit])
            cursor = max(cursor, hi)
        self.b.frames[node_id] = frame

    def finish(self, root: int, kids: list[tuple[int, int]], end: int, size: int, display: str) -> None:
        """Fecha a raiz e cobre o arquivo: lido, não expandido (limite) e não interpretado."""
        b, t = self.b, self.t
        if self.cut is not None:
            b.partial = True
            b.stop_reason = f"Só os primeiros {fmt.num(MAX_NODES)} itens aparecem na árvore"
            cut = t.at(self.cut)
            b.add(
                root, "rest", "Itens não expandidos", "rest", [[cut, t.at(end) - cut]], paint=False, status="opaque"
            )
            b.coverage.paint(0, cut, "field")
            b.coverage.paint(cut, t.at(end) - cut, "opaque")
        else:
            b.coverage.paint(0, t.at(end), "field")
        self.close(root, 0, end, kids, display=display)
        if t.bom:
            b.frames.setdefault(root, []).insert(0, [0, t.bom])
        if t.at(end) < size:
            b.add(root, "tail", "Trecho não interpretado", "unknown", [[t.at(end), size - t.at(end)]], status="unknown")
            b.update(root, status="opaque")
        b.update(root, ranges=[[0, size]])


def _load(src: ByteSource, builder: MapBuilder, name: str, label: str, spec: str) -> tuple[int, _Text] | None:
    root = builder.add(None, name, label, "document", [[0, src.size]], paint=False, spec_ref=spec, category="page")
    builder.summary["format_label"] = label
    if src.size > MAX_BYTES:
        builder.partial = True
        builder.stop_reason = f"{label} acima de 32 MB não é aberto em árvore"
        builder.coverage.paint(0, src.size, "opaque")
        return None
    text = _Text(src.read(0, src.size))
    if text.bom:
        shown = {"utf-8": "UTF-8", "utf-16-le": "UTF-16 little-endian", "utf-16-be": "UTF-16 big-endian"}
        builder.update(root, help=f"Começa com a marca de ordem de bytes (BOM) de {shown[text.encoding]}.")
    return root, text


def _stop_range(text: _Text, pos: int, size: int) -> list[list[int]]:
    at = min(text.at(pos), size)
    return [[at, size - at]] if at < size else [[max(0, size - 1), 1]]


# JSON

_WS = re.compile(rb"[ \t\r\n]*")
_STRING = re.compile(rb'"[^"\\\x00-\x1f]*+(?:\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})[^"\\\x00-\x1f]*+)*+"')
_NUMBER = re.compile(rb"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_WORD = re.compile(rb"true|false|null|NaN|-?Infinity")


class _StopError(Exception):
    def __init__(self, message: str, pos: int):
        super().__init__(message)
        self.pos = pos


class _Box:
    __slots__ = ("node", "start", "kind", "kids", "total", "keys")

    def __init__(self, node, start, kind):
        self.node, self.start, self.kind = node, start, kind
        self.kids: list[tuple[int, int]] = []
        self.total = 0
        self.keys: set[str] = set()

    def display(self) -> str:
        if self.kind == "{":
            return "{ } vazio" if not self.total else f"{{ {_count(self.total, 'chave', 'chaves')} }}"
        return "[ ] vazia" if not self.total else f"[ {_count(self.total, 'item', 'itens')} ]"


def read_json(src: ByteSource, builder: MapBuilder) -> None:
    loaded = _load(src, builder, "json", "JSON", "RFC 8259")
    if loaded is None:
        return
    root, text = loaded
    tree = _Tree(builder, text, "RFC 8259")
    try:
        text.data[text.bom :].decode(text.encoding)
    except UnicodeDecodeError as exc:
        at = text.bom + exc.start
        builder.finding(
            "GEN_ENCODING", "medium", f"Bytes fora da codificação {text.encoding.upper()} a partir de {at}",
            [[at, max(1, exc.end - exc.start)]], causes=["outra codificação de texto", "conteúdo corrompido"],
        )
    stack: list[_Box] = []
    error: _StopError | None = None
    done = {"kids": [], "display": "", "end": 0}
    try:
        _scan_json(tree, root, stack, done)
    except _StopError as exc:
        error = exc
        end = exc.pos
        # Itens abertos terminam onde a leitura parou.
        while stack:
            box = stack.pop()
            if stack:
                tree.close(box.node, box.start, end, box.kids, display=box.display())
                stack[-1].kids.append((box.start, end))
            else:
                done["kids"], done["display"] = box.kids, box.display()
        done["end"] = end
    tree.finish(root, done["kids"], done["end"], src.size, done["display"])
    if error is not None:
        builder.partial = True
        builder.stop_reason = f"JSON inválido: {error}"
        builder.finding(
            "GEN_SIZE", "medium", f"JSON inválido na posição {min(text.at(error.pos), src.size)}: {error}",
            _stop_range(text, error.pos, src.size), causes=["arquivo truncado", "edição manual", "dados anexados"],
        )


def _scan_json(tree: _Tree, root: int, stack: list[_Box], done: dict) -> None:
    flat, text, builder = tree.t.flat, tree.t, tree.b
    size = len(flat)
    pos = _WS.match(flat, 0).end()
    done["end"] = pos
    repeated = 0

    def string(start: int, end: int) -> str:
        if flat.find(b"\\", start, end) < 0:
            return text.text(start + 1, end - 1)
        return json.loads(text.text(start, end), strict=False)

    while True:
        # Rótulo do item: chave do objeto, posição na lista ou a própria raiz.
        parent = stack[-1] if stack else None
        start = pos
        label = ""
        again = False
        if parent is not None and parent.kind == "{":
            found = _STRING.match(flat, pos)
            if not found:
                raise _StopError("esperada uma chave entre aspas", pos)
            label = string(pos, found.end())
            again = label in parent.keys
            parent.keys.add(label)
            after = _WS.match(flat, found.end()).end()
            if flat[after : after + 1] != b":":
                raise _StopError("esperado dois-pontos depois da chave", after)
            pos = _WS.match(flat, after + 1).end()
        elif parent is not None:
            label = f"[{parent.total}]"

        opener = flat[pos : pos + 1]
        opened = None
        if opener in (b"{", b"["):
            kind = opener.decode()
            type_name = "json_object" if kind == "{" else "json_array"
            if len(stack) >= MAX_DEPTH:
                raise _StopError(f"mais de {MAX_DEPTH} níveis de aninhamento", pos)
            if parent is None:
                node = root
                builder.update(root, type=type_name)
            else:
                node = tree.add(parent.node, label or "chave", label or '""', type_name, start, pos + 1, category="page")
            opened = _Box(node, start, kind)
            pos += 1
        else:
            first = pos
            if opener == b'"':
                found = _STRING.match(flat, pos)
                type_name, category = "json_string", "header"
            else:
                found = _WORD.match(flat, pos)
                type_name, category = "json_literal", "codec"
                if not found:
                    found = _NUMBER.match(flat, pos)
                    type_name, category = "json_number", "segment"
            if not found:
                raise _StopError("fim inesperado" if pos >= size else "valor não reconhecido", pos)
            pos = found.end()
            raw = shown = note = ""
            if type_name != "json_string":
                raw = text.text(first, pos)
                shown = _short(raw)
            elif tree.cut is None:
                value = string(first, pos)
                shown = f'"{_short(value)}"'
                note = _count(len(value), "caractere", "caracteres")
            if raw.lstrip("-") in ("NaN", "Infinity"):
                builder.finding(
                    "GEN_UNKNOWN", "low", f"Valor {raw} não existe na norma do JSON", text.span(first, pos),
                    causes=["programa que grava JSON fora da norma"],
                )
            if parent is None:
                tree.add(root, "value", "Valor", type_name, first, pos, display=shown, category=category, help=note)
                done["kids"].append((first, pos))
                done["display"] = "Valor único"
                node = root
            else:
                node = tree.add(
                    parent.node, label or "chave", label or '""', type_name, start, pos,
                    display=shown, category=category, help=note,
                )
                parent.kids.append((start, pos))
        if again:
            repeated += 1
            if repeated <= MAX_KEY_FINDINGS:
                builder.finding(
                    "GEN_OVERLAP", "low", "Chave repetida no mesmo objeto", text.span(start, pos),
                    nature="interpretation", node_id=node, data={"key": _short(label)},
                    causes=["edição manual", "programa que não verifica chaves"],
                )
        if parent is not None:
            parent.total += 1
        if opened is not None:
            stack.append(opened)
            pos = _WS.match(flat, pos).end()
            closer = b"}" if opened.kind == "{" else b"]"
            if flat[pos : pos + 1] != closer:
                continue

        # Depois de um valor: vírgula, fechamento ou fim.
        while True:
            pos = _WS.match(flat, pos).end()
            if not stack:
                done["end"] = pos
                if pos < size:
                    raise _StopError("há conteúdo depois do fim do JSON", pos)
                return
            box = stack[-1]
            sign = flat[pos : pos + 1]
            if sign == (b"}" if box.kind == "{" else b"]"):
                pos += 1
                stack.pop()
                if stack:
                    tree.close(box.node, box.start, pos, box.kids, display=box.display())
                    stack[-1].kids.append((box.start, pos))
                else:
                    done["kids"], done["display"] = box.kids, box.display()
                continue
            if sign == b"," and box.total:
                pos = _WS.match(flat, pos + 1).end()
                break
            raise _StopError(
                "fim inesperado" if pos >= size else f"esperada vírgula ou {'}' if box.kind == '{' else ']'}", pos
            )


# XML

_ATTR = re.compile(rb"([^\s=/>\"']+)\s*=\s*(\"[^\"]*\"|'[^']*')")
_TAG_END = re.compile(rb"[^>\"']*+(?:(?:\"[^\"]*\"|'[^']*')[^>\"']*+)*+>")
_XML_ERRORS = {
    "mismatched tag": "a marcação de fechamento não corresponde à aberta",
    "no element found": "fim inesperado",
    "junk after document element": "há conteúdo depois do elemento raiz",
    "not well-formed (invalid token)": "sinal ou caractere não permitido",
    "unclosed token": "marcação sem fechamento",
    "duplicate attribute": "atributo repetido no mesmo elemento",
    "undefined entity": "entidade não definida",
    "unclosed CDATA section": "seção CDATA sem fechamento",
    "XML or text declaration not at start of entity": "declaração XML fora do início",
}


class _Element:
    __slots__ = ("node", "start", "kids", "attrs", "elements", "texts", "plain")

    def __init__(self, node, start):
        self.node, self.start = node, start
        self.kids: list[tuple[int, int]] = []
        self.attrs = 0
        self.elements = 0
        self.texts = 0
        self.plain = ""


class _Xml:
    def __init__(self, tree: _Tree, root: int):
        self.tree = tree
        self.t = tree.t
        self.flat = tree.t.flat
        self.b = tree.b
        self.root = _Element(root, 0)
        self.stack: list[_Element | None] = [self.root]
        self.pos = 0
        self.chars: list[str] = []
        self.in_doctype = False
        self.doctype_at = 0
        self.cdata_at: int | None = None
        self.root_name = ""
        p = self.p = expat.ParserCreate()
        p.ordered_attributes = True
        p.specified_attributes = True
        p.XmlDeclHandler = self.declaration
        p.StartDoctypeDeclHandler = self.doctype_start
        p.EndDoctypeDeclHandler = self.doctype_end
        p.StartElementHandler = self.start
        p.EndElementHandler = self.end
        p.CharacterDataHandler = self.characters
        p.StartCdataSectionHandler = self.cdata_start
        p.EndCdataSectionHandler = self.cdata_end
        p.CommentHandler = self.comment
        p.ProcessingInstructionHandler = self.instruction

    def index(self, raw: int | None = None) -> int:
        raw = self.p.CurrentByteIndex if raw is None else raw
        return max(0, (raw - self.t.bom) // self.t.unit)

    def find(self, sign: bytes, start: int) -> int:
        at = self.flat.find(sign, start)
        return len(self.flat) if at < 0 else at + len(sign)

    @property
    def top(self) -> _Element | None:
        return self.stack[-1]

    def characters(self, data: str) -> None:
        self.chars.append(data)

    def flush(self, until: int) -> None:
        """Texto entre a última marcação e `until`. Só espaços fica na moldura do elemento."""
        value = "".join(self.chars)
        self.chars.clear()
        top = self.top
        start, self.pos = self.pos, until
        if top is None or until <= start or not value.strip():
            return
        self.child(top, "text", "Texto", "xml_text", start, until, display=_short(value.strip()), category="header")
        top.texts += 1

    def child(self, top: _Element, name, label, type_name, start, end, **kw) -> int | None:
        node = self.tree.add(top.node, name, label, type_name, start, end, **kw)
        top.kids.append((start, end))
        return node

    def leaf(self, name, label, type_name, start, end, **kw) -> None:
        if self.top is None:
            return
        self.flush(start)
        self.child(self.top, name, label, type_name, start, end, **kw)
        self.pos = end

    def declaration(self, version, encoding, standalone) -> None:
        start = self.index()
        shown = f"versão {version}" + (f", {encoding}" if encoding else "")
        if encoding and self.t.unit == 1 and not self.t.bom:
            try:
                "".encode(encoding)
                self.t.encoding = encoding
            except LookupError:
                pass
        self.leaf("declaration", "Declaração XML", "xml_declaration", start, self.find(b"?>", start), display=shown, category="codec")

    def doctype_start(self, name, system_id, public_id, has_subset) -> None:
        self.in_doctype = True
        self.doctype_at = max(0, self.flat.find(b"<!DOCTYPE", self.pos))
        self.doctype_name = name

    def doctype_end(self) -> None:
        start = self.doctype_at
        end = self.find(b">", max(self.index(), start))
        self.in_doctype = False
        self.leaf("doctype", "DOCTYPE", "xml_doctype", start, end, display=self.doctype_name, category="codec")
        entity = b"<!ENTITY" in self.flat[start:end]
        self.b.finding(
            "GEN_UNKNOWN",
            "medium" if entity else "info",
            "XML com ENTITY; entidades externas não são resolvidas" if entity else "XML com DOCTYPE; a definição externa não é consultada",
            self.t.span(start, end),
        )

    def comment(self, data: str) -> None:
        if self.in_doctype:
            return
        start = self.index()
        if self.flat[start : start + 4] == b"<!--":
            self.leaf("comment", "Comentário", "xml_comment", start, self.find(b"-->", start + 4), display=_short(data.strip()), category="crc")

    def instruction(self, target: str, data: str) -> None:
        if self.in_doctype:
            return
        start = self.index()
        if self.flat[start : start + 2] == b"<?":
            self.leaf("instruction", f"?{target}", "xml_instruction", start, self.find(b"?>", start), display=_short(data), category="codec")

    def cdata_start(self) -> None:
        at = self.index()
        if self.flat[at : at + 9] == b"<![CDATA[":
            self.flush(at)
            self.cdata_at = at

    def cdata_end(self) -> None:
        if self.cdata_at is None:
            return
        start, self.cdata_at = self.cdata_at, None
        value = "".join(self.chars)
        self.chars.clear()
        end = self.find(b"]]>", start + 9)
        if self.top is not None:
            self.child(self.top, "cdata", "CDATA", "xml_text", start, end, display=_short(value.strip()), category="header")
            self.top.texts += 1
        self.pos = end

    def start(self, name: str, attrs: list[str]) -> None:
        at = self.index()
        top = self.top
        # Elemento vindo de uma entidade interna não tem marcação própria no arquivo.
        if top is None or self.flat[at : at + 1] != b"<":
            self.stack.append(None)
            return
        if len(self.stack) > MAX_DEPTH:
            raise _StopError(f"mais de {MAX_DEPTH} níveis de aninhamento", at)
        self.flush(at)
        found = _TAG_END.match(self.flat, at)
        end = found.end() if found else self.find(b">", at)
        if top is self.root:
            self.root_name = name
        top.elements += 1
        node = self.tree.add(top.node, name, name, "xml_element", at, end, category="page")
        element = _Element(node, at)
        for index, spot in enumerate(_ATTR.finditer(self.flat, at + 1, end)):
            if index * 2 + 1 >= len(attrs):
                break
            key, value = attrs[index * 2], attrs[index * 2 + 1]
            self.child(element, f"@{key}", f"@{key}", "xml_attribute", spot.start(), spot.end(), display=_short(value), category="metadata")
            element.attrs += 1
        self.stack.append(element)
        self.pos = end

    def end(self, name: str) -> None:
        element = self.stack[-1]
        if element is None:
            self.stack.pop()
            return
        at = self.index()
        if self.flat[at : at + 2] == b"</":
            only_text = not element.elements and not element.kids
            value = "".join(self.chars).strip()
            if only_text and value:
                # <nome>Ana</nome> vira uma linha só, como nos visualizadores.
                element.plain = value
                self.chars.clear()
            else:
                self.flush(at)
            stop = self.find(b">", at)
        else:
            stop = self.pos
        self.stack.pop()
        self.shut(element, stop)
        self.pos = stop

    def shut(self, element: _Element, stop: int) -> None:
        self.tree.close(element.node, element.start, stop, element.kids, display=self.describe(element))
        if self.stack and self.stack[-1] is not None:
            self.stack[-1].kids.append((element.start, stop))

    def describe(self, element: _Element) -> str:
        if element.plain:
            return _short(element.plain)
        if element.elements:
            return _count(element.elements, "elemento", "elementos")
        if element.texts and element.node is not None:
            for node in reversed(self.b.nodes):
                if node["parent_id"] == element.node and node["type"] == "xml_text":
                    return node["display"]
                if node["id"] <= element.node:
                    break
        return "" if element.attrs or element.kids else "vazio"


def read_xml(src: ByteSource, builder: MapBuilder) -> None:
    loaded = _load(src, builder, "xml", "XML", "W3C XML 1.0")
    if loaded is None:
        return
    root, text = loaded
    xml = _Xml(_Tree(builder, text, "W3C XML 1.0"), root)
    message = ""
    stop = len(text.flat)
    try:
        xml.p.Parse(text.data, True)
    except expat.ExpatError as exc:
        detail = expat.errors.messages.get(exc.code, str(exc))
        message = _XML_ERRORS.get(detail, detail)
        stop = min(len(text.flat), max(xml.pos, xml.index(xml.p.ErrorByteIndex)))
        if text.flat[max(0, stop - 2) : stop] == b"</":
            stop -= 2  # o expat aponta para o nome; a marcação começa no sinal de menor
    except _StopError as exc:
        message, stop = str(exc), exc.pos
    if message:
        if not xml.in_doctype:
            xml.flush(stop)
        while len(xml.stack) > 1:
            element = xml.stack.pop()
            if element is not None:
                xml.shut(element, stop)
    xml.tree.finish(root, xml.root.kids, stop, src.size, f"<{xml.root_name}>" if xml.root_name else "")
    if message:
        builder.partial = True
        builder.stop_reason = f"XML malformado: {message}"
        builder.finding(
            "GEN_SIZE", "medium", f"XML malformado na posição {min(text.at(stop), src.size)}: {message}",
            _stop_range(text, stop, src.size), causes=["arquivo truncado", "edição manual", "dados anexados"],
        )
