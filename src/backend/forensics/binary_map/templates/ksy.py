"""Subconjunto fechado de Kaitai. Recurso fora da lista gera erro e não lê."""

from __future__ import annotations

import ast
import struct
from typing import Any

import yaml

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

ALLOWED_META = {"id", "title", "license", "endian", "encoding", "-fa-version", "-fa-start", "-fa-repeat"}
# -fa-start: posição do primeiro byte lido. -fa-repeat: quantas vezes a seq inteira se repete.
MAX_REPEAT = 1000
ALLOWED_TOP = {"meta", "seq", "types", "enums", "instances", "doc"}
ALLOWED_FIELD = {
    "id", "type", "size", "size-eos", "pos", "if", "repeat", "repeat-expr", "repeat-until",
    "contents", "valid", "terminator", "encoding", "enum", "doc",
    "-fa-label", "-fa-display", "-fa-spec-ref", "-fa-status", "-fa-check",
}
ALLOWED_TYPES = {
    "u1", "u2", "u4", "u8", "s1", "s2", "s4", "s8",
    "u2le", "u2be", "u4le", "u4be", "u8le", "u8be",
    "s2le", "s2be", "s4le", "s4be", "s8le", "s8be",
    "f4", "f8", "str", "strz",
}
MAX_NODES = 5_000_000
MAX_DEPTH = 64


class KsyError(ValueError):
    def __init__(self, message: str, path: str = "", line: int | None = None, feature: str | None = None):
        where = f"linha {line}: " if line else (f"{path}: " if path else "")
        super().__init__(f"{where}{message}")
        self.path = path
        self.line = line
        self.feature = feature
        self.reason = message


def _line_of(text: str, path: str, key: str | None = None) -> int | None:
    """Linha (1-based) do elemento em path, como 'seq[2]' ou 'meta'; key aponta a chave dentro dele."""
    try:
        node = yaml.compose(text)
    except yaml.YAMLError:
        return None
    if node is None:
        return None
    parts = [p for p in path.replace("]", "").replace("[", ".").split(".") if p and p != "$"]
    for part in parts:
        if isinstance(node, yaml.MappingNode):
            node = next((v for k, v in node.value if k.value == part), None)
        elif isinstance(node, yaml.SequenceNode) and part.isdigit() and int(part) < len(node.value):
            node = node.value[int(part)]
        else:
            node = None
        if node is None:
            return None
    if key and isinstance(node, yaml.MappingNode):
        for k, _v in node.value:
            if k.value == key:
                return k.start_mark.line + 1
    return node.start_mark.line + 1


def validate_ksy(text: str) -> dict:
    try:
        return _validate(text)
    except KsyError as exc:
        if exc.line is None and exc.path:
            line = _line_of(text, exc.path, exc.feature)
            if line:
                raise KsyError(exc.reason, exc.path, line, exc.feature) from exc
        raise


def _validate(text: str) -> dict:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        raise KsyError(f"YAML inválido: {getattr(exc, 'problem', None) or exc}", line=mark.line + 1 if mark else None) from exc
    if not isinstance(doc, dict):
        raise KsyError("a raiz precisa ser um mapa")
    _check_keys(doc, ALLOWED_TOP, "$")
    meta = doc.get("meta") or {}
    if not isinstance(meta, dict):
        raise KsyError("meta precisa ser um mapa", "meta")
    _check_keys(meta, ALLOWED_META, "meta")
    start = meta.get("-fa-start", 0)
    if not isinstance(start, int) or isinstance(start, bool) or start < 0:
        raise KsyError("-fa-start precisa ser posição inteira, 0 ou maior", "meta", feature="-fa-start")
    repeat = meta.get("-fa-repeat", 1)
    if not isinstance(repeat, int) or isinstance(repeat, bool) or not 1 <= repeat <= MAX_REPEAT:
        raise KsyError(f"-fa-repeat precisa ser inteiro de 1 a {MAX_REPEAT}", "meta", feature="-fa-repeat")
    if meta.get("endian", "le") not in ("le", "be"):
        raise KsyError("endian precisa ser le ou be", "meta", feature="endian")
    _check_seq(doc.get("seq") or [], "seq")
    types = doc.get("types") or {}
    if not isinstance(types, dict):
        raise KsyError("types precisa ser um mapa", "types")
    for name, spec in types.items():
        if not isinstance(spec, dict):
            raise KsyError("tipo precisa ser um mapa", f"types.{name}")
        _check_keys(spec, {"seq", "doc", "enums"}, f"types.{name}")
        _check_seq(spec.get("seq") or [], f"types.{name}.seq")
    instances = doc.get("instances") or {}
    if instances and not isinstance(instances, dict):
        raise KsyError("instances precisa ser um mapa", "instances")
    for name, spec in (instances or {}).items():
        if not isinstance(spec, dict) or "pos" not in spec:
            raise KsyError("instance exige pos", f"instances.{name}")
        _check_keys(spec, ALLOWED_FIELD, f"instances.{name}")
    return doc


def _check_keys(node: dict, allowed: set[str], path: str) -> None:
    for key in node:
        if key not in allowed:
            raise KsyError(f"recurso não suportado: {key}", path, feature=str(key))


def _check_seq(seq: list, path: str) -> None:
    if not isinstance(seq, list):
        raise KsyError("seq precisa ser uma lista", path)
    for idx, field in enumerate(seq):
        if not isinstance(field, dict):
            raise KsyError("campo precisa ser um mapa", f"{path}[{idx}]")
        _check_keys(field, ALLOWED_FIELD, f"{path}[{idx}]")
        type_name = field.get("type")
        if isinstance(type_name, str) and type_name not in ALLOWED_TYPES and not type_name.startswith("b"):
            # tipo de usuário é aceito; a execução falha se não existir
            if not type_name.replace("_", "").isalnum():
                raise KsyError(f"tipo não suportado: {type_name}", f"{path}[{idx}]", feature="type")
        if "repeat" in field and field["repeat"] not in ("eos", "expr", "until"):
            raise KsyError("repeat fora do subconjunto", f"{path}[{idx}]", feature="repeat")
        if "process" in field:
            raise KsyError("recurso não suportado: process", f"{path}[{idx}]", feature="process")
        for key in ("size", "pos", "if", "repeat-expr", "repeat-until"):
            if key in field:
                try:
                    _parse_expr(field[key])
                except KsyError as exc:
                    raise KsyError(exc.reason, f"{path}[{idx}]", feature=key) from exc


END_OF_FILE = "parou no fim do arquivo"


def apply_template(src: ByteSource, text: str, builder: MapBuilder) -> None:
    try:
        _apply(src, text, builder)
    except KsyError as exc:
        if exc.line is None and exc.path:
            raise KsyError(exc.reason, exc.path, _line_of(text, exc.path), exc.feature) from exc
        raise


def _apply(src: ByteSource, text: str, builder: MapBuilder) -> None:
    doc = validate_ksy(text)
    meta = doc.get("meta") or {}
    start = int(meta.get("-fa-start", 0))
    repeat = int(meta.get("-fa-repeat", 1))
    name = str(meta.get("id") or "template")
    root = builder.add(None, name, f"Template: {name}", "template", [[start, 1]], paint=False, status="opaque", category="metadata")
    if start >= src.size:
        builder.update(root, display="fora do arquivo", value="fora do arquivo")
        builder.coverage.paint(0, src.size, "unknown")
        return
    ctx = _Ctx(src, doc, builder)
    ctx.pos = start
    seq = doc.get("seq") or []
    for index in range(repeat):
        if index and ctx.pos >= src.size:
            builder.update(root, display=END_OF_FILE, value=END_OF_FILE)
            break
        group = root
        if repeat > 1:
            group = builder.add(root, f"registro_{index + 1}", f"Registro {index + 1}", "record", [[ctx.pos, 1]], paint=False, status="opaque", category="segment")
        before = ctx.pos
        try:
            ctx.read_seq(seq, group, depth=0)
        except KsyError as exc:
            # Registro repetido que não cabe no arquivo: para ali, sem desfazer os anteriores.
            if not index or not exc.reason.startswith(("leitura além", "tamanho fora")):
                raise
            builder.update(root, display=END_OF_FILE, value=END_OF_FILE)
            builder.partial = True
            builder.stop_reason = END_OF_FILE
            break
        if group != root:
            builder.update(group, ranges=[[before, max(1, ctx.pos - before)]])
    builder.update(root, ranges=[[start, max(1, ctx.pos - start)]])
    if start:
        builder.coverage.paint(0, start, "unknown")
    if ctx.pos < src.size:
        builder.coverage.paint(ctx.pos, src.size - ctx.pos, "unknown")


class _Ctx:
    def __init__(self, src: ByteSource, doc: dict, builder: MapBuilder):
        self.src = src
        self.doc = doc
        self.builder = builder
        self.pos = 0
        self.endian = (doc.get("meta") or {}).get("endian", "le")
        self.values: dict[str, Any] = {}
        self.index = 0
        self.nodes = 0

    def read_seq(self, seq: list, parent: int, depth: int, path: str = "seq") -> None:
        if depth > MAX_DEPTH:
            raise KsyError("profundidade acima do limite")
        for idx, field in enumerate(seq):
            try:
                self._read_field(field, parent, depth)
            except KsyError as exc:
                if exc.path:
                    raise
                raise KsyError(exc.reason, f"{path}[{idx}]") from exc
            if self.builder.stop_reason == "limite de nós do template":
                return

    def _read_field(self, field: dict, parent: int, depth: int) -> None:
        if self.nodes > MAX_NODES:
            self.builder.partial = True
            self.builder.stop_reason = "limite de nós do template"
            return
        if "if" in field and not self.eval(field["if"]):
            return
        repeat = field.get("repeat")
        outer = self.index
        if repeat == "eos":
            self.index = 0
            while self.pos < self.src.size:
                self.read_one(field, parent, depth)
                self.index += 1
        elif repeat == "expr":
            count = int(self.eval(field.get("repeat-expr")))
            if count < 0 or count > 1_000_000:
                raise KsyError("repeat-expr fora do limite")
            for self.index in range(count):
                self.read_one(field, parent, depth)
        elif repeat == "until":
            self.index = 0
            while self.index < 1_000_000:
                self.read_one(field, parent, depth)
                done = self.eval(field.get("repeat-until"))
                self.index += 1
                if done:
                    break
        else:
            self.read_one(field, parent, depth)
        self.index = outer

    def read_one(self, field: dict, parent: int, depth: int) -> None:
        start = self.pos if "pos" not in field else int(self.eval(field["pos"]))
        self.pos = start
        name = field.get("id") or "campo"
        label = field.get("-fa-label") or name
        status = field.get("-fa-status") or "field"
        spec = field.get("-fa-spec-ref") or ""
        if "contents" in field:
            expected = field["contents"]
            if isinstance(expected, str):
                expected = expected.encode("latin-1")
            elif isinstance(expected, list):
                expected = bytes(expected)
            got = self.src.read(self.pos, len(expected))
            node = self.builder.add(parent, name, label, "contents", [[self.pos, len(expected)]], value=got.hex(), status=status if got == expected else "invalid", spec_ref=spec)
            self.pos += len(expected)
            self.values[name] = got
            self.nodes += 1
            if got != expected:
                self.builder.finding("GEN_CHECKSUM", "high", f"Conteúdo de {name} não confere", [[start, len(expected)]])
            del node
            return
        type_name = field.get("type")
        size = field.get("size")
        if field.get("size-eos"):
            size = self.src.size - self.pos
        if isinstance(type_name, str) and type_name in (self.doc.get("types") or {}):
            node = self.builder.add(parent, name, label, type_name, [[self.pos, 1]], status=status, spec_ref=spec, paint=False)
            before = self.pos
            self.read_seq((self.doc["types"][type_name].get("seq") or []), node, depth + 1, f"types.{type_name}.seq")
            self.builder.update(node, ranges=[[before, self.pos - before]] if self.pos > before else [])
            self.values[name] = self.pos - before
            self.nodes += 1
            return
        raw, value, width = self.read_type(type_name, size, field)
        self.builder.add(parent, name, label, str(type_name or "bytes"), [[start, width]], value=value, status=status, spec_ref=spec)
        self.values[name] = value
        self.pos = start + width
        self.nodes += 1
        check = field.get("-fa-check")
        if isinstance(check, dict) and not self.eval(check.get("expr", "true")):
            self.builder.finding(check.get("code") or "GEN_SIZE", check.get("severity") or "medium", check.get("message") or "verificação do template falhou", [[start, width]])
        del raw

    def read_type(self, type_name, size, field) -> tuple[bytes, Any, int]:
        endian = "<" if self.endian == "le" else ">"
        table = {
            "u1": (1, "B"), "u2": (2, "H"), "u4": (4, "I"), "u8": (8, "Q"),
            "s1": (1, "b"), "s2": (2, "h"), "s4": (4, "i"), "s8": (8, "q"),
            "u2le": (2, "<H"), "u2be": (2, ">H"), "u4le": (4, "<I"), "u4be": (4, ">I"),
            "u8le": (8, "<Q"), "u8be": (8, ">Q"),
            "s2le": (2, "<h"), "s2be": (2, ">h"), "s4le": (4, "<i"), "s4be": (4, ">i"),
            "f4": (4, "f"), "f8": (8, "d"),
        }
        if type_name in table:
            width, fmt = table[type_name]
            raw = self.src.read(self.pos, width)
            if len(raw) < width:
                raise KsyError("leitura além do fim do arquivo")
            if fmt[0] in "<>":
                value = struct.unpack(fmt, raw)[0]
            else:
                value = struct.unpack(endian + fmt, raw)[0]
            return raw, value, width
        if type_name in ("str", "strz") or size is not None or type_name is None:
            if type_name == "strz":
                raw = bytearray()
                while self.pos + len(raw) < self.src.size and len(raw) < 65536:
                    byte = self.src.read(self.pos + len(raw), 1)
                    if not byte or byte == b"\x00":
                        raw.extend(byte)
                        break
                    raw.extend(byte)
                width = len(raw)
                return bytes(raw), bytes(raw).split(b"\x00", 1)[0].decode(field.get("encoding") or "utf-8", "replace"), width
            width = int(self.eval(size)) if size is not None else 0
            if width < 0 or self.pos + width > self.src.size:
                raise KsyError("tamanho fora do arquivo")
            raw = self.src.read(self.pos, width)
            if type_name == "str":
                return raw, raw.decode(field.get("encoding") or "utf-8", "replace"), width
            return raw, raw.hex(), width
        raise KsyError(f"tipo não suportado: {type_name}")

    def eval(self, expr) -> Any:
        if isinstance(expr, (int, float, bool)):
            return expr
        if expr is None:
            return None
        names = {"_index": self.index, "_io.size": self.src.size, "_io.pos": self.pos}
        for key, value in self.values.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                names[key] = value
        return _eval_ast(_parse_expr(expr).body, names)


def _parse_expr(expr) -> ast.Expression:
    if isinstance(expr, bool):
        expr = "true" if expr else "false"
    try:
        return ast.parse(str(expr).strip(), mode="eval")
    except SyntaxError as exc:
        raise KsyError(f"expressão inválida: {expr}") from exc


def _eval_ast(node, names: dict[str, Any]):
    """Nomes resolvidos na árvore de sintaxe: `tam` nunca altera `tamanho`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, bool)):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("true", "false"):
            return node.id == "true"
        if node.id in names:
            return names[node.id]
        raise KsyError(f"nome desconhecido na expressão: {node.id}")
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "_io":
        key = f"_io.{node.attr}"
        if key in names:
            return names[key]
        raise KsyError(f"nome desconhecido na expressão: {key}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.Not)):
        value = _eval_ast(node.operand, names)
        return -value if isinstance(node.op, ast.USub) else (not value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod)):
        left, right = _eval_ast(node.left, names), _eval_ast(node.right, names)
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise KsyError("divisão por zero na expressão")
        return {
            ast.Add: lambda: left + right,
            ast.Sub: lambda: left - right,
            ast.Mult: lambda: left * right,
            # Kaitai: divisão entre inteiros é inteira.
            ast.Div: lambda: left // right if isinstance(left, int) and isinstance(right, int) else left / right,
            ast.FloorDiv: lambda: left // right,
            ast.Mod: lambda: left % right,
        }[type(node.op)]()
    if isinstance(node, ast.BoolOp):
        values = [_eval_ast(v, names) for v in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left, right = _eval_ast(node.left, names), _eval_ast(node.comparators[0], names)
        return {
            ast.Eq: lambda: left == right,
            ast.NotEq: lambda: left != right,
            ast.Lt: lambda: left < right,
            ast.LtE: lambda: left <= right,
            ast.Gt: lambda: left > right,
            ast.GtE: lambda: left >= right,
        }[type(node.ops[0])]()
    raise KsyError("expressão fora do subconjunto")
