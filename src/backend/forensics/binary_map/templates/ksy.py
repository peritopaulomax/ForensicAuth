"""Subconjunto fechado de Kaitai. Recurso fora da lista gera erro e não lê."""

from __future__ import annotations

import ast
import struct
from typing import Any

import yaml

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

ALLOWED_META = {"id", "title", "license", "endian", "encoding", "-fa-version"}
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
    def __init__(self, message: str, path: str = ""):
        super().__init__(f"{path}: {message}" if path else message)
        self.path = path


def validate_ksy(text: str) -> dict:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise KsyError(f"YAML inválido: {exc}") from exc
    if not isinstance(doc, dict):
        raise KsyError("a raiz precisa ser um mapa")
    _check_keys(doc, ALLOWED_TOP, "$")
    meta = doc.get("meta") or {}
    if not isinstance(meta, dict):
        raise KsyError("meta precisa ser um mapa", "meta")
    _check_keys(meta, ALLOWED_META, "meta")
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
            raise KsyError(f"recurso não suportado: {key}", path)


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
                raise KsyError(f"tipo não suportado: {type_name}", f"{path}[{idx}]")
        if "repeat" in field and field["repeat"] not in ("eos", "expr", "until"):
            raise KsyError("repeat fora do subconjunto", f"{path}[{idx}]")
        if "process" in field:
            raise KsyError("recurso não suportado: process", f"{path}[{idx}]")


def apply_template(src: ByteSource, text: str, builder: MapBuilder) -> None:
    doc = validate_ksy(text)
    ctx = _Ctx(src, doc, builder)
    root = builder.add(None, doc.get("meta", {}).get("id", "template"), "Template", "template", [[0, src.size]], paint=False, status="opaque")
    ctx.read_seq(doc.get("seq") or [], root, depth=0)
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
        self.nodes = 0

    def read_seq(self, seq: list, parent: int, depth: int, until=None) -> None:
        if depth > MAX_DEPTH:
            raise KsyError("profundidade acima do limite")
        for field in seq:
            if self.nodes > MAX_NODES:
                self.builder.partial = True
                self.builder.stop_reason = "limite de nós do template"
                return
            if "if" in field and not self.eval(field["if"]):
                continue
            repeat = field.get("repeat")
            if repeat == "eos":
                while self.pos < self.src.size:
                    self.read_one(field, parent, depth)
                continue
            if repeat == "expr":
                count = int(self.eval(field.get("repeat-expr")))
                if count < 0 or count > 1_000_000:
                    raise KsyError("repeat-expr fora do limite")
                for _ in range(count):
                    self.read_one(field, parent, depth)
                continue
            if repeat == "until":
                guard = 0
                while guard < 1_000_000:
                    self.read_one(field, parent, depth)
                    guard += 1
                    if self.eval(field.get("repeat-until")):
                        break
                continue
            self.read_one(field, parent, depth)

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
            node = self.builder.add(parent, name, label, type_name, [[self.pos, 0]], status=status, spec_ref=spec, paint=False)
            before = self.pos
            self.read_seq((self.doc["types"][type_name].get("seq") or []), node, depth=depth + 1)
            for item in self.builder.nodes:
                if item["id"] == node:
                    item["ranges"] = [[before, self.pos - before]]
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
        text = str(expr).replace("_io.size", str(self.src.size)).replace("_index", "0")
        for key, value in self.values.items():
            if isinstance(value, (int, float)):
                text = text.replace(key, str(value))
        tree = ast.parse(text, mode="eval")
        return _eval_ast(tree.body)


def _eval_ast(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, bool)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.Not)):
        value = _eval_ast(node.operand)
        return -value if isinstance(node.op, ast.USub) else (not value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod)):
        left, right = _eval_ast(node.left), _eval_ast(node.right)
        return {
            ast.Add: lambda: left + right,
            ast.Sub: lambda: left - right,
            ast.Mult: lambda: left * right,
            ast.Div: lambda: left / right,
            ast.Mod: lambda: left % right,
        }[type(node.op)]()
    if isinstance(node, ast.BoolOp):
        values = [_eval_ast(v) for v in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left, right = _eval_ast(node.left), _eval_ast(node.comparators[0])
        op = node.ops[0]
        return {
            ast.Eq: left == right,
            ast.NotEq: left != right,
            ast.Lt: left < right,
            ast.LtE: left <= right,
            ast.Gt: left > right,
            ast.GtE: left >= right,
        }[type(op)]
    if isinstance(node, ast.Name) and node.id in ("true", "false"):
        return node.id == "true"
    raise KsyError("expressão fora do subconjunto")
