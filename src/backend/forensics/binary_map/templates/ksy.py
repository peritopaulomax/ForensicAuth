"""Leitor de templates na linguagem Kaitai Struct (.ksy).

O que não é suportado gera erro com a linha, na validação. Nada é ignorado em silêncio.
Problema nos dados (fim do arquivo, assinatura diferente) não perde a leitura: ela para ali,
guarda o que já leu e diz onde e por que parou.
"""

from __future__ import annotations

import codecs
import datetime as dt
import re
import struct
from collections import deque
from functools import lru_cache
from typing import Any

import yaml

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource
from forensics.binary_map.templates.expr import (
    EnumValue,
    ExprError,
    MissingValue,
    evaluate,
    names_of,
    parse,
    parse_arguments,
    truth,
    whole,
)

# -fa-start: posição do primeiro byte lido. -fa-repeat: quantas vezes a seq inteira se repete.
MAX_REPEAT = 1000
MAX_SOURCE = 512 * 1024
MAX_NODES = 60_000
MAX_DEPTH = 64
MAX_ITEMS = 1_000_000
MAX_LOAD = 16 * 1024 * 1024
NODE_LIMIT = "limite de itens do template"
END_OF_FILE = "parou no fim do arquivo"

META = {"id", "title", "application", "file-extension", "xref", "license", "tags", "ks-version", "ks-debug", "ks-opaque-types", "imports", "encoding",
        "endian", "bit-endian"}
TYPE_KEYS = {"meta", "doc", "doc-ref", "params", "seq", "types", "instances", "enums", "to-string"}
FIELD_KEYS = {"id", "doc", "doc-ref", "contents", "type", "repeat", "repeat-expr", "repeat-until", "if", "size", "size-eos", "process", "enum", "encoding",
              "terminator", "consume", "include", "eos-error", "pad-right", "valid", "parent"}
INSTANCE_KEYS = FIELD_KEYS | {"pos", "io", "value"}
FA_META = {"-fa-version", "-fa-start", "-fa-repeat"}
FA_FIELD = {"-fa-label", "-fa-display", "-fa-spec-ref", "-fa-status", "-fa-check"}
EXPRESSIONS = ("repeat-expr", "repeat-until", "if", "size", "pos", "io", "value")
NUMBERS = {"u1": "B", "s1": "b", "u2": "H", "s2": "h", "u4": "I", "s4": "i", "u8": "Q", "s8": "q", "f4": "f", "f8": "d"}
CONTEXT_NAMES = {"_", "_io", "_root", "_parent", "_index", "_on", "_sizeof"}
_NUMBER = re.compile(r"([usf][1248])(le|be)?")
_BITS = re.compile(r"b([1-9]\d?)(le|be)?")
_CALL = re.compile(r"\s*([A-Za-z_][\w:]*)\s*(?:\((.*)\))?\s*", re.S)
_PLACEHOLDER = re.compile(r"\{([\w.]+)(?::\w+)?\}")


class KsyError(ValueError):
    def __init__(self, message: str, path: str = "", line: int | None = None, feature: str | None = None):
        where = f"linha {line}: " if line else (f"{path}: " if path else "")
        super().__init__(f"{where}{message}")
        self.path = path
        self.line = line
        self.feature = feature
        self.reason = message


class _Stop(Exception):
    """Os dados não seguem o template a partir daqui."""

    def __init__(self, reason: str, at: int, line: int | None = None):
        super().__init__(reason)
        self.reason, self.at, self.line = reason, at, line


# YAML com número de linha


class _Map(dict):
    line: int | None = None
    lines: dict

    def at(self, key) -> int | None:
        return self.lines.get(key, self.line)


class _Loader(yaml.SafeLoader):
    """Só true/false são booleanos: `on`, `yes` e `no` são nomes comuns em enums."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise KsyError("referências YAML (&nome e *nome) não são aceitas", line=self.peek_event().start_mark.line + 1)
        return super().compose_node(parent, index)

    def map(self, node):
        out = _Map()
        out.line = node.start_mark.line + 1
        out.lines = {}
        yield out
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=True)
            if not isinstance(key, (str, int, float, bool)):
                raise KsyError("chave inválida no YAML", line=key_node.start_mark.line + 1)
            if key in out:
                raise KsyError(f"chave repetida: {key}", line=key_node.start_mark.line + 1)
            out[key] = self.construct_object(value_node, deep=True)
            out.lines[key] = key_node.start_mark.line + 1


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in found if tag not in ("tag:yaml.org,2002:bool", "tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:int")]
    for first, found in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|false|True|False)$"), list("tfTF"))
_Loader.add_implicit_resolver("tag:yaml.org,2002:int", re.compile(r"^[-+]?(?:0b[01_]+|0x[0-9a-fA-F_]+|0o[0-7_]+|\d[\d_]*)$"), list("-+0123456789"))
_Loader.add_constructor("tag:yaml.org,2002:int", lambda loader, node: int(node.value.replace("_", ""), 0 if re.match(r"[-+]?0[box]", node.value) else 10))
_Loader.add_constructor("tag:yaml.org,2002:map", _Loader.map)


# Validação


def validate_ksy(text: str) -> dict:
    """Confere o template inteiro sem ler nenhum arquivo."""
    return _Schema(text).doc


class _Type:
    """Tipo do template, com o tipo que o contém, para achar nomes de dentro para fora."""

    def __init__(self, name: str, spec: _Map, outer: "_Type | None"):
        self.name, self.spec, self.outer = name, spec, outer
        self.types: dict[str, _Type] = {}
        meta = spec.get("meta") or {}
        self.endian = meta.get("endian")
        self.bits = meta.get("bit-endian")
        self.encoding = meta.get("encoding")
        self.seq = spec.get("seq") or []
        self.instances = spec.get("instances") or {}
        self.params = spec.get("params") or []
        self.ids = {field.get("id", f"_unnamed{i}") for i, field in enumerate(self.seq)}
        self.known = self.ids | set(self.instances) | {p["id"] for p in self.params}

    @property
    def path(self) -> str:
        return f"{self.outer.path}::{self.name}" if self.outer and self.outer.outer else self.name

    def find_type(self, path: str) -> "_Type | None":
        parts = path.split("::")
        here: _Type | None = self
        while here:
            found = here.types.get(parts[0]) or (here if here.name == parts[0] else None)
            for part in parts[1:]:
                found = found.types.get(part) if found else None
            if found:
                return found
            here = here.outer
        return None

    def find_enum(self, path: str) -> tuple[str, dict] | None:
        *lead, name = path.split("::")
        owner = self.find_type("::".join(lead)) if lead else self
        while owner:
            table = (owner.spec.get("enums") or {}).get(name)
            if table is not None:
                return f"{owner.path}::{name}", table
            if lead:
                return None
            owner = owner.outer
        return None

    def inherited(self, key: str):
        here: _Type | None = self
        while here:
            value = getattr(here, key)
            if value is not None:
                return value
            here = here.outer
        return None


class _Schema:
    def __init__(self, text: str):
        if len(text.encode("utf-8")) > MAX_SOURCE:
            raise KsyError("template acima de 512 KB")
        try:
            doc = yaml.load(text, Loader=_Loader)  # noqa: S506 - _Loader deriva de SafeLoader
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            raise KsyError(f"YAML inválido: {getattr(exc, 'problem', None) or exc}", line=mark.line + 1 if mark else None) from exc
        except RecursionError as exc:
            raise KsyError("YAML aninhado demais") from exc
        if not isinstance(doc, dict):
            raise KsyError("a raiz precisa ser um mapa")
        self.doc: _Map = doc
        meta = self.mapping(doc, "meta")
        self.start = self.integer(meta, "-fa-start", 0, 0, None, "posição inteira, 0 ou maior")
        self.repeat = self.integer(meta, "-fa-repeat", 1, 1, MAX_REPEAT, f"inteiro de 1 a {MAX_REPEAT}")
        self.name = str(meta.get("id") or "template")
        self.root = self.type(self.name, doc, None, 0)
        self.check(self.root)

    @staticmethod
    def fail(message: str, spec=None, key=None):
        raise KsyError(message, line=spec.at(key) if isinstance(spec, _Map) else None, feature=str(key) if key is not None else None)

    def integer(self, meta, key: str, default: int, low: int, high: int | None, text: str) -> int:
        value = meta.get(key, default)
        if not isinstance(value, int) or isinstance(value, bool) or value < low or (high is not None and value > high):
            self.fail(f"{key} precisa ser {text}", meta, key)
        return value

    def mapping(self, spec: _Map, key: str) -> _Map:
        value = spec.get(key)
        if value is None:
            value = _Map()
            value.line, value.lines = spec.at(key), {}
            return value
        if not isinstance(value, dict):
            self.fail(f"{key} precisa ser um mapa", spec, key)
        return value

    def keys(self, spec: _Map, allowed: set[str], own: set[str] = frozenset()) -> None:
        for key in spec:
            if key in allowed or key in own:
                continue
            # O traço na frente é o jeito oficial do Kaitai para notas de outras ferramentas.
            if isinstance(key, str) and key.startswith("-") and not key.startswith("-fa-"):
                continue
            self.fail(f"recurso não suportado: {key}", spec, key)

    def type(self, name: str, spec: _Map, outer: _Type | None, depth: int) -> _Type:
        if not isinstance(spec, dict):
            self.fail(f"o tipo {name} precisa ser um mapa", outer.spec if outer else None, "types")
        if depth > 32:
            self.fail("tipos aninhados demais", spec)
        self.keys(spec, TYPE_KEYS)
        meta = self.mapping(spec, "meta")
        self.keys(meta, META, FA_META)
        if meta.get("imports"):
            listed = meta["imports"] if isinstance(meta["imports"], list) else [meta["imports"]]
            self.fail(f"imports não suportado: o template depende de outro arquivo ({', '.join(map(str, listed))}). Copie os tipos dele para dentro deste, em types", meta, "imports")
        if meta.get("ks-opaque-types") is True:
            self.fail("ks-opaque-types não suportado: depende de código externo", meta, "ks-opaque-types")
        endian = meta.get("endian")
        if isinstance(endian, dict):
            self.switch(endian, meta, "endian", lambda value: value in ("le", "be"), "le ou be")
        elif endian not in (None, "le", "be"):
            self.fail("endian precisa ser le ou be", meta, "endian")
        if meta.get("bit-endian") not in (None, "le", "be"):
            self.fail("bit-endian precisa ser le ou be", meta, "bit-endian")
        self.encoding(meta)
        for key, kind in (("seq", list), ("params", list)):
            if spec.get(key) is not None and not isinstance(spec[key], kind):
                self.fail(f"{key} precisa ser uma lista", spec, key)
            for item in spec.get(key) or []:
                if not isinstance(item, dict):
                    self.fail(f"cada item de {key} precisa ser um mapa", spec, key)
        for param in spec.get("params") or []:
            self.keys(param, {"id", "type", "enum", "doc", "doc-ref"})
            if not isinstance(param.get("id"), str):
                self.fail("parâmetro sem id", param)
        instances = self.mapping(spec, "instances")
        for key, value in instances.items():
            if not isinstance(value, dict):
                self.fail(f"a instância {key} precisa ser um mapa", instances, key)
        for enum, table in self.mapping(spec, "enums").items():
            if not isinstance(table, dict):
                self.fail(f"o enum {enum} precisa ser um mapa", spec["enums"], enum)
            for number in table:
                if not isinstance(number, int) or isinstance(number, bool):
                    self.fail(f"valor de enum precisa ser inteiro: {number}", table, number)
        if spec.get("to-string") is not None:
            self.expression(spec, "to-string")
        out = _Type(str(name), spec, outer)
        for inner, body in self.mapping(spec, "types").items():
            out.types[str(inner)] = self.type(str(inner), body, out, depth + 1)
        return out

    def encoding(self, spec: _Map) -> None:
        name = spec.get("encoding")
        if name is None:
            return
        try:
            codecs.lookup(str(name))
        except LookupError:
            self.fail(f"codificação desconhecida: {name}", spec, "encoding")

    def expression(self, spec: _Map, key, value=None):
        value = spec[key] if value is None else value
        if isinstance(value, (dict, list)) or value is None:
            self.fail(f"{key} precisa ser uma expressão", spec, key)
        try:
            return _parsed(value)
        except ExprError as exc:
            self.fail(str(exc), spec, key)

    def switch(self, spec: _Map, owner: _Map, key: str, good, wanted: str) -> None:
        self.keys(spec, {"switch-on", "cases"})
        if "switch-on" not in spec or not isinstance(spec.get("cases"), dict):
            self.fail(f"{key} com escolha exige switch-on e cases", owner, key)
        self.expression(spec, "switch-on")
        for case, value in spec["cases"].items():
            if case != "_":
                self.expression(spec["cases"], case, case)
            if not good(value):
                self.fail(f"{key}: {value} precisa ser {wanted}" if wanted else f"tipo não encontrado: {value}", spec["cases"], case)

    def check(self, kind: _Type) -> None:
        """Segunda passada: nomes de tipos, enums e campos, com todos os tipos já conhecidos."""
        meta = kind.spec.get("meta") or {}
        if isinstance(meta.get("endian"), dict):
            self.names(meta["endian"], "switch-on", kind)
        seen: set[str] = set()
        for field in kind.seq:
            self.field(field, kind, FIELD_KEYS)
            name = field.get("id")
            if name is not None and not isinstance(name, str):
                self.fail("id precisa ser texto", field, "id")
            if name in seen:
                self.fail(f"campo repetido no mesmo tipo: {name}", field, "id")
            seen.add(name) if name else None
        for name, field in kind.instances.items():
            if name in seen:
                self.fail(f"{name} já é um campo da seq", kind.spec["instances"], name)
            self.field(field, kind, INSTANCE_KEYS)
            if "value" in field:
                extra = set(field) - {"value", "if", "enum", "doc", "doc-ref", "-orig-id"}
                extra = {key for key in extra if not str(key).startswith("-")}
                if extra:
                    self.fail(f"instância com value não aceita {sorted(extra)[0]}", field, sorted(extra)[0])
            elif not {"pos", "io", "type", "size", "size-eos", "contents", "terminator"} & set(field):
                self.fail(f"a instância {name} não diz o que ler: falta value, ou pos com type ou size", kind.spec["instances"], name)
        for inner in kind.types.values():
            self.check(inner)

    def names(self, spec: _Map, key, kind: _Type, value=None) -> None:
        """Nome solto numa expressão precisa existir no próprio tipo."""
        for name in names_of(_parsed(spec[key] if value is None else value)):
            if name not in kind.known and name not in CONTEXT_NAMES:
                self.fail(f"nome desconhecido na expressão: {name}", spec, key)

    def field(self, field: _Map, kind: _Type, allowed: set[str]) -> None:
        self.keys(field, allowed, FA_FIELD)
        if field.get("process") is not None:
            self.fail("recurso não suportado: process. O conteúdo decifrado ou descomprimido não tem posição própria no arquivo", field, "process")
        if field.get("repeat") not in (None, "eos", "expr", "until"):
            self.fail("repeat precisa ser eos, expr ou until", field, "repeat")
        for mode, need in (("expr", "repeat-expr"), ("until", "repeat-until")):
            if (field.get("repeat") == mode) != (need in field):
                self.fail(f"repeat: {mode} e {need} precisam aparecer juntos", field, need if need in field else "repeat")
        for key in EXPRESSIONS:
            if key in field:
                self.expression(field, key)
                # Assim o erro aparece na linha do campo, como em qualquer outro nome errado.
                try:
                    self.names(field, key, kind)
                except KsyError as exc:
                    raise KsyError(exc.reason, line=field.line, feature=key) from exc
        self.encoding(field)
        if "contents" in field:
            self.contents(field)
        for key in ("terminator", "pad-right"):
            value = field.get(key)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 255):
                self.fail(f"{key} precisa ser um byte, de 0 a 255", field, key)
        for key in ("size-eos", "consume", "include", "eos-error"):
            if not isinstance(field.get(key, False), bool):
                self.fail(f"{key} precisa ser true ou false", field, key)
        if field.get("enum") is not None and not kind.find_enum(str(field["enum"])):
            self.fail(f"enum não encontrado: {field['enum']}", field, "enum")
        self.valid(field, kind)
        name = field.get("type")
        sized = "size" in field or field.get("size-eos") or "terminator" in field
        if isinstance(name, dict):
            self.switch(name, field, "type", lambda value: isinstance(value, str) and self.known_type(value, kind), "")
            self.names(name, "switch-on", kind)
        elif name is not None:
            if not isinstance(name, str) or not self.known_type(name, kind):
                self.fail(f"tipo não encontrado: {name}", field, "type")
            if "size" in field and (_NUMBER.fullmatch(name) or _BITS.fullmatch(name)):
                self.fail(f"size não se aplica a {name}, que já tem tamanho fixo", field, "size")
            if name == "str" and not sized:
                self.fail("str precisa de size, size-eos ou terminator", field, "type")
        elif not sized and "contents" not in field and "value" not in field:
            self.fail("campo sem type precisa de size, size-eos, terminator ou contents", field)

    def known_type(self, name: str, kind: _Type) -> bool:
        if _NUMBER.fullmatch(name) or name in ("str", "strz"):
            return True
        bits = _BITS.fullmatch(name)
        if bits:
            return int(bits[1]) <= 64
        call = _CALL.fullmatch(name)
        found = kind.find_type(call[1]) if call else None
        if not found:
            return False
        try:
            return len(parse_arguments(call[2] or "")) == len(found.params)
        except ExprError:
            return False

    def valid(self, field: _Map, kind: _Type) -> None:
        rule = field.get("valid")
        if isinstance(rule, dict):
            self.keys(rule, {"eq", "min", "max", "any-of", "in-enum", "expr"})
            for key, value in rule.items():
                for one in value if key == "any-of" and isinstance(value, list) else [value]:
                    if key != "in-enum":
                        self.expression(rule, key, one)
                        self.names(rule, key, kind, one)
        elif isinstance(rule, list):
            self.fail("valid não aceita lista solta; use any-of", field, "valid")
        elif rule is not None:
            self.expression(field, "valid")

    def contents(self, field: _Map) -> bytes:
        try:
            return _contents(field["contents"])
        except (ValueError, TypeError):
            self.fail("contents precisa ser texto ou lista de bytes e textos", field, "contents")


def _contents(value) -> bytes:
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, int) and not isinstance(value, bool):
        return bytes([value])
    out = b""
    for item in value:
        out += item.encode("utf-8") if isinstance(item, str) and not re.fullmatch(r"0x[0-9a-fA-F]{1,2}", item) else bytes([int(item, 16) if isinstance(item, str) else item])
    return out


@lru_cache(maxsize=4096)
def _parsed_text(text: str):
    return parse(text)


def _parsed(value):
    if isinstance(value, bool):
        return ("value", value)
    if isinstance(value, (int, float)):
        return ("value", value)
    return _parsed_text(str(value))


# Leitura


class _Io:
    """Janela do arquivo. Posições são relativas ao começo dela, como no Kaitai."""

    __slots__ = ("base", "size", "pos", "bit")

    def __init__(self, base: int, size: int):
        self.base, self.size, self.pos, self.bit = base, size, 0, 0

    @property
    def here(self) -> int:
        return self.base + self.pos

    def align(self) -> None:
        if self.bit:
            self.pos, self.bit = self.pos + 1, 0

    def attribute(self, name: str):
        if name == "pos":
            return self.pos + (1 if self.bit else 0)
        if name == "size":
            return self.size
        if name == "eof":
            return self.pos >= self.size and not self.bit
        raise ExprError(f"_io.{name} não existe")


class _Bytes:
    """Bytes do arquivo, carregados só quando a expressão precisa do conteúdo."""

    __slots__ = ("src", "at", "size")

    def __init__(self, src: ByteSource, at: int, size: int):
        self.src, self.at, self.size = src, at, size

    def __len__(self) -> int:
        return self.size

    def __getitem__(self, index: int) -> int:
        return self.src.read(self.at + index, 1)[0]

    def load(self) -> bytes:
        if self.size > MAX_LOAD:
            raise MissingValue("trecho grande demais para comparar numa expressão")
        return self.src.read(self.at, self.size)


class _Obj:
    """Um tipo já lido (ou em leitura), com os valores dos campos."""

    __slots__ = ("run", "type", "io", "parent", "root", "node", "depth", "values", "state", "endian", "index", "on", "item")

    def __init__(self, run: "_Run", kind: _Type, io: _Io, parent: "_Obj | None", node: int, depth: int):
        self.run, self.type, self.io, self.parent, self.node, self.depth = run, kind, io, parent, node, depth
        self.root: _Obj = parent.root if parent else self
        self.values: dict[str, Any] = {}
        # Instâncias: ausente, em leitura ("lendo") ou pronta.
        self.state: dict[str, str] = {}
        self.index = 0
        self.on = self.item = None
        self.endian = parent.endian if parent else "le"

    def settle_endian(self) -> None:
        found = self.type.inherited("endian")
        if isinstance(found, str):
            self.endian = found
        elif isinstance(self.type.endian, dict):
            chosen = self.run.choose(self, self.type.endian)
            if chosen is None:
                raise MissingValue("ordem dos bytes não definida para o valor lido")
            self.endian = chosen

    def name(self, name: str):
        if name == "_io":
            return self.io
        if name == "_root":
            return self.root
        if name == "_parent":
            if self.parent is None:
                raise ExprError("_parent não existe na raiz")
            return self.parent
        if name == "_index":
            return self.index
        if name == "_on":
            return self.on
        if name == "_":
            return self.item
        return self.attribute(name)

    def enum(self, path: str, member: str) -> EnumValue:
        found = self.type.find_enum(path)
        if not found:
            raise ExprError(f"enum não encontrado: {path}")
        for number, name in found[1].items():
            if enum_name(name) == member:
                return EnumValue(found[0], number, member)
        raise ExprError(f"o enum {path} não tem o nome {member}")

    def attribute(self, name: str):
        if name in ("_io", "_parent", "_root"):
            return self.name(name)
        if name in self.values:
            return self.values[name]
        if name in self.type.instances:
            return self.run.instance(self, name)
        if name in self.type.known:
            raise MissingValue(f"{name} não foi lido neste arquivo")
        raise ExprError(f"nome desconhecido na expressão: {name} (em {self.type.name})")


def enum_name(value) -> str:
    return str(value.get("id")) if isinstance(value, dict) else str(value)


def apply_template(src: ByteSource, text: str, builder: MapBuilder) -> None:
    _Run(src, _Schema(text), builder).start()


class _Run:
    def __init__(self, src: ByteSource, schema: _Schema, builder: MapBuilder):
        self.src, self.schema, self.b = src, schema, builder
        self.pending: deque[tuple[_Obj, str]] = deque()
        self.objects: list[_Obj] = []
        self.full = False

    def start(self) -> None:
        b, schema = self.b, self.schema
        first, name = schema.start, schema.name
        self.root = b.add(None, name, f"Template: {name}", "template", [[first, 1]] if first < self.src.size else [], paint=False, status="opaque", category="metadata")
        if first >= self.src.size:
            b.update(self.root, display="fora do arquivo", value="fora do arquivo")
            return
        io = _Io(0, self.src.size)
        io.pos = first
        for turn in range(schema.repeat):
            if turn and io.pos >= io.size:
                b.update(self.root, display=END_OF_FILE, value=END_OF_FILE)
                break
            node = self.root
            if schema.repeat > 1:
                node = b.add(self.root, f"registro_{turn + 1}", f"Registro {turn + 1}", "record", [[io.pos, 1]], paint=False, status="opaque", category="segment")
            before = io.pos
            obj = _Obj(self, schema.root, io, None, node, 0)
            stopped = None
            try:
                self.read(obj)
            except _Stop as exc:
                stopped = exc
            self.instances()
            io.align()
            if node != self.root:
                b.update(node, ranges=[[before, max(1, min(io.pos, io.size) - before)]])
            if stopped:
                self.halt(stopped)
                break
        b.update(self.root, ranges=[[first, max(1, min(io.pos, io.size) - first)]])
        self.describe()

    def halt(self, stop: _Stop) -> None:
        """Leitura interrompida: diz o motivo, a linha do template e a posição no arquivo."""
        b = self.b
        b.partial = True
        shown = stop.reason
        if stop.reason not in (END_OF_FILE, NODE_LIMIT):
            shown = f"parou em 0x{stop.at:X}: {stop.reason}"
        b.stop_reason = b.stop_reason or (f"{shown} (linha {stop.line} do template)" if stop.line else shown)
        b.update(self.root, display=shown, value=shown)

    def instances(self) -> None:
        """As instâncias são lidas no fim, quando todos os campos que elas citam já existem."""
        while self.pending and not self.full:
            obj, name = self.pending.popleft()
            if name in obj.state:
                continue
            try:
                self.instance(obj, name)
            except (_Stop, MissingValue):
                continue

    def describe(self) -> None:
        """Resumo de cada tipo: to-string, -webide-representation ou o tamanho."""
        for obj in self.objects:
            node = self.b.node(obj.node)
            if node is None or node["display"] or obj.node == self.root:
                continue
            spec, shown = obj.type.spec, ""
            try:
                if spec.get("to-string") is not None:
                    shown = str(self.calc(obj, spec, "to-string"))
                elif spec.get("-webide-representation"):
                    shown = _PLACEHOLDER.sub(lambda m, o=obj: self.shown(self.follow(o, m[1])), str(spec["-webide-representation"]))
            except (_Stop, MissingValue, KsyError, ExprError):
                shown = ""
            size = sum(length for _at, length in node["ranges"])
            node["display"] = shown[:300] or (f"{size} byte{'' if size == 1 else 's'}" if size else "")

    @staticmethod
    def follow(obj: _Obj, path: str):
        value: Any = obj
        for part in path.split("."):
            if not isinstance(value, (_Obj, _Io)):
                raise MissingValue(path)
            value = value.attribute(part)
        return value

    # Expressões

    def calc(self, obj: _Obj, spec: _Map, key, value=None):
        try:
            return evaluate(_parsed(spec[key] if value is None else value), obj)
        except ExprError as exc:
            raise KsyError(str(exc), line=spec.at(key), feature=str(key)) from exc

    def choose(self, obj: _Obj, spec: _Map):
        """Caso de `switch-on` que combina com o valor, o padrão `_`, ou None."""
        value = self.calc(obj, spec, "switch-on")
        cases = spec["cases"]
        for case, chosen in cases.items():
            if case != "_" and evaluate(("cmp", "==", ("value", value), _parsed(case)), obj):
                return chosen
        return cases.get("_")

    # Campos

    def read(self, obj: _Obj) -> None:
        self.objects.append(obj)
        try:
            obj.settle_endian()
        except MissingValue as exc:
            raise _Stop(str(exc), obj.io.here, (obj.type.spec.get("meta") or _Map()).line) from exc
        for turn, field in enumerate(obj.type.seq):
            name = field.get("id") or f"_unnamed{turn}"
            try:
                self.field(obj, name, field, obj.io)
            except MissingValue as exc:
                raise _Stop(str(exc), obj.io.here, field.line) from exc
        self.pending.extend((obj, name) for name in obj.type.instances)

    def field(self, obj: _Obj, name: str, field: _Map, io: _Io) -> Any:
        if "if" in field and not truth(self.calc(obj, field, "if")):
            obj.values[name] = None
            return None
        label = str(field.get("-fa-label") or name)
        mode = field.get("repeat")
        if not mode:
            value = self.one(obj, name, label, field, io, obj.node)
            obj.values[name] = value
            return value
        out: list[Any] = []
        # A lista já fica visível: a condição do until pode olhar para ela.
        obj.values[name] = out
        io.align()
        start = io.here
        group = self.b.add(obj.node, name, label, "list", [[start, 1]], paint=False, status="opaque", category="segment")
        outer = obj.index
        limit = MAX_ITEMS
        if mode == "expr":
            limit = whole(self.calc(obj, field, "repeat-expr"))
            if not 0 <= limit <= MAX_ITEMS:
                raise _Stop(f"quantidade de repetições fora do limite: {limit}", io.here, field.at("repeat-expr"))
        try:
            while len(out) < limit:
                if mode == "eos" and io.attribute("eof"):
                    break
                before = (io.pos, io.bit)
                obj.index = len(out)
                out.append(self.one(obj, name, f"{label}[{len(out)}]", field, io, group))
                if mode == "until":
                    obj.item = out[-1]
                    if truth(self.calc(obj, field, "repeat-until")):
                        break
                elif mode == "eos" and (io.pos, io.bit) == before:
                    raise KsyError("a repetição até o fim não avança: o item tem tamanho zero", line=field.line, feature="repeat")
        finally:
            obj.index = outer
            io.align()
            size = io.here - start
            self.b.update(group, ranges=[[start, size]] if size > 0 else [], display=f"{len(out)} {'item' if len(out) == 1 else 'itens'}")
        return out

    def add(self, parent: int, name: str, label: str, kind: str, ranges, field: _Map, **kw) -> int:
        if len(self.b.nodes) >= MAX_NODES:
            self.full = True
            raise _Stop(NODE_LIMIT, ranges[0][0] if ranges else 0, field.line)
        doc = " ".join(str(field.get("doc") or "").split())
        kw.setdefault("status", field.get("-fa-status") or "field")
        return self.b.add(parent, name, label, kind, ranges, spec_ref=field.get("-fa-spec-ref") or "", help=doc[:500], **kw)

    def one(self, obj: _Obj, name: str, label: str, field: _Map, io: _Io, parent: int):
        """Lê um valor e confere `valid` e `-fa-check`."""
        kind = field.get("type")
        if isinstance(kind, dict):
            obj.on = self.calc(obj, kind, "switch-on")
            kind = self.choose(obj, kind)
            if kind is None and not ("size" in field or field.get("size-eos") or "terminator" in field):
                return None
        if "contents" in field:
            return self.fixed(name, label, field, io, parent)
        bits = _BITS.fullmatch(kind) if isinstance(kind, str) else None
        if bits:
            value, node = self.bits(obj, name, label, field, io, parent, int(bits[1]), bits[2])
        else:
            io.align()
            digits = _NUMBER.fullmatch(kind) if isinstance(kind, str) else None
            if digits:
                value, node = self.digits(obj, name, label, field, io, parent, digits)
            elif kind in (None, "str", "strz"):
                value, node = self.chunk(obj, name, label, field, io, parent, kind)
            else:
                value, node = self.nested(obj, name, label, field, io, parent, kind)
        self.verify(obj, field, value, node)
        return value

    def verify(self, obj: _Obj, field: _Map, value, node: int) -> None:
        rule, check = field.get("valid"), field.get("-fa-check")
        if rule is None and not isinstance(check, dict):
            return
        obj.item = value
        item = self.b.node(node)
        ranges = item["ranges"]
        if isinstance(check, dict) and not truth(self.calc(obj, check, "expr", check.get("expr", "true"))):
            self.b.finding(check.get("code") or "GEN_SIZE", check.get("severity") or "medium", check.get("message") or "verificação do template falhou", ranges)
        if rule is None:
            return
        same = lambda one, sign="==": evaluate(("cmp", sign, ("value", value), _parsed(one)), obj)  # noqa: E731
        if not isinstance(rule, dict):
            good = same(rule)
        else:
            good = (
                ("eq" not in rule or same(rule["eq"]))
                and ("min" not in rule or same(rule["min"], ">="))
                and ("max" not in rule or same(rule["max"], "<="))
                and ("any-of" not in rule or any(same(one) for one in rule["any-of"]))
                and ("expr" not in rule or truth(self.calc(obj, rule, "expr")))
                and (not rule.get("in-enum") or (isinstance(value, EnumValue) and value.name is not None))
            )
        if not good:
            self.b.update(node, status="invalid")
            at = ranges[0][0] if ranges else 0
            self.b.finding("TPL_VALID", "medium", f"O campo {item['name']} não tem o valor que o template exige"[:200], ranges)
            raise _Stop(f"{item['name']} = {item['display']}, valor que o template não aceita", at, field.at("valid"))

    def enumerate(self, obj: _Obj, field: _Map, value):
        if field.get("enum") is None:
            return value
        path, table = obj.type.find_enum(str(field["enum"]))
        number = int(value)
        return EnumValue(path, number, enum_name(table[number]) if number in table else None)

    def shown(self, value, field: _Map | None = None) -> str:
        if field and field.get("-fa-display") == "unix_time" and isinstance(value, int):
            try:
                return f"{dt.datetime.fromtimestamp(value, dt.timezone.utc):%d/%m/%Y %H:%M:%S} UTC"
            except (OverflowError, ValueError, OSError):
                return f"{value} (data fora do intervalo)"
        if isinstance(value, bool):
            return "sim" if value else "não"
        if isinstance(value, float):
            return f"{value:.8g}"
        if isinstance(value, _Bytes):
            head = value.src.read(value.at, min(16, value.size)).hex(" ").upper()
            return head if value.size <= 16 else f"{head} … ({value.size} bytes)"
        if isinstance(value, bytes):
            return value[:16].hex(" ").upper()
        if isinstance(value, _Obj):
            node = self.b.node(value.node)
            return f"→ {node['label']}" if node else ""
        if isinstance(value, list):
            return f"{len(value)} {'item' if len(value) == 1 else 'itens'}"
        text = "" if value is None else str(value)
        return "".join(c if c.isprintable() else "·" for c in text[:300]) + ("…" if len(text) > 300 else "")

    @staticmethod
    def json(value):
        """Valor que cabe no JSON da resposta."""
        if isinstance(value, EnumValue):
            return value.number
        if isinstance(value, _Bytes):
            return value.src.read(value.at, min(64, value.size)).hex()
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return str(value)
        return value if isinstance(value, (int, float, str, bool)) else None

    def need(self, io: _Io, size: int, field: _Map) -> int:
        """Posição no arquivo, depois de conferir que cabem `size` bytes."""
        if size < 0:
            raise _Stop(f"tamanho negativo: {size}", io.here, field.at("size"))
        if io.pos + size > io.size or io.pos < 0:
            raise _Stop(END_OF_FILE if io.base + io.size >= self.src.size else "o campo passa do fim do trecho que o contém", io.here, field.line)
        return io.here

    def fixed(self, name: str, label: str, field: _Map, io: _Io, parent: int) -> bytes:
        io.align()
        expected = _contents(field["contents"])
        at = self.need(io, len(expected), field)
        found = self.src.read(at, len(expected))
        node = self.add(parent, name, label, "contents", [[at, len(expected)]], field, value=found.hex(), display=self.shown(found) + self.ascii(found))
        if found != expected:
            self.b.update(node, status="invalid")
            self.b.finding("GEN_CHECKSUM", "high", f"Conteúdo fixo não confere: esperado {expected[:16].hex(' ').upper()}, lido {found[:16].hex(' ').upper()}", [[at, len(expected)]])
            raise _Stop(f"{name} deveria ser {expected[:16].hex(' ').upper()} e é {found[:16].hex(' ').upper()}", at, field.line)
        io.pos += len(expected)
        return found

    @staticmethod
    def ascii(raw: bytes) -> str:
        return f" · {raw.decode('ascii')}" if len(raw) > 1 and all(31 < byte < 127 for byte in raw) else ""

    def digits(self, obj, name, label, field, io, parent, found):
        code = NUMBERS[found[1]]
        size = int(found[1][1])
        endian = found[2] or obj.endian
        at = self.need(io, size, field)
        value = struct.unpack(("<" if endian == "le" else ">") + code, self.src.read(at, size))[0]
        io.pos += size
        value = self.enumerate(obj, field, value)
        return value, self.add(parent, name, label, found[0], [[at, size]], field, value=self.json(value), display=self.shown(value, field))

    def bits(self, obj, name, label, field, io, parent, width, endian):
        little = (endian or obj.type.inherited("bits") or "be") == "le"
        first = io.bit
        size = (first + width + 7) // 8
        at = self.need(io, size, field)
        raw = self.src.read(at, size)
        if little:
            value = (int.from_bytes(raw, "little") >> first) & ((1 << width) - 1)
        else:
            value = (int.from_bytes(raw, "big") >> (size * 8 - first - width)) & ((1 << width) - 1)
        io.pos, io.bit = io.pos + (first + width) // 8, (first + width) % 8
        value = bool(value) if width == 1 and field.get("enum") is None else self.enumerate(obj, field, value)
        node = self.add(parent, name, label, f"b{width}", [[at, size]], field, value=self.json(value), display=self.shown(value, field), bits={"offset": first, "length": width})
        return value, node

    def extent(self, obj: _Obj, field: _Map, io: _Io) -> int | None:
        """Tamanho declarado por size ou size-eos."""
        if "size" in field:
            size = whole(self.calc(obj, field, "size"))
        elif field.get("size-eos"):
            size = max(0, io.size - io.pos)
        else:
            return None
        self.need(io, size, field)
        return size

    def search(self, at: int, end: int, mark: int) -> int:
        """Posição do byte procurado, ou `end`."""
        while at < end:
            piece = self.src.read(at, min(1 << 20, end - at))
            found = piece.find(bytes([mark]))
            if found >= 0:
                return at + found
            at += len(piece)
        return end

    def chunk(self, obj, name, label, field, io, parent, kind):
        """Bytes ou texto: por tamanho, até um byte marcador, ou os dois."""
        size = self.extent(obj, field, io)
        at = io.here
        mark = field.get("terminator", 0 if kind == "strz" else None)
        limit = at + size if size is not None else io.base + io.size
        stop = limit
        if mark is not None:
            stop = self.search(at, limit, mark)
            if size is None:
                if stop == limit and field.get("eos-error", True):
                    raise _Stop(f"{name}: não há o byte final {mark:02X} até o fim", at, field.line)
                closed = stop < limit
                size = stop - at + (1 if closed and field.get("consume", True) else 0)
        elif field.get("pad-right") is not None and size:
            tail = self.src.read(max(at, limit - 65536), min(size, 65536))
            stop = limit - (len(tail) - len(tail.rstrip(bytes([field["pad-right"]]))))
        if mark is not None and field.get("include") and stop < limit:
            stop += 1
        io.pos += size
        value: Any = _Bytes(self.src, at, stop - at)
        if kind:
            if stop - at > MAX_LOAD:
                raise _Stop(f"{name}: texto acima de 16 MB", at, field.line)
            value = value.load().decode(str(field.get("encoding") or obj.type.inherited("encoding") or "utf-8"), "replace")
        node = self.add(parent, name, label, kind or "bytes", [[at, size]] if size else [], field, value=self.json(value)[:2000], display=self.shown(value))
        return value, node

    def nested(self, obj, name, label, field, io, parent, kind):
        call = _CALL.fullmatch(kind)
        found = obj.type.find_type(call[1])
        size = self.extent(obj, field, io)
        inner = io
        if size is not None:
            inner = _Io(io.here, size)
        if obj.depth >= MAX_DEPTH:
            raise MissingValue(f"mais de {MAX_DEPTH} níveis de aninhamento")
        at = inner.here
        node = self.add(parent, name, label, found.name, [[at, size]] if size else [], field, paint=False, category="page")
        owner = obj
        if "parent" in field and field["parent"] is not False:
            owner = self.calc(obj, field, "parent")
        new = _Obj(self, found, inner, owner if isinstance(owner, _Obj) else obj, node, obj.depth + 1)
        for param, argument in zip(found.params, parse_arguments(call[2] or "")):
            try:
                new.values[param["id"]] = evaluate(argument, obj)
            except ExprError as exc:
                raise KsyError(str(exc), line=field.at("type"), feature="type") from exc
        try:
            self.read(new)
        finally:
            inner.align()
            if size is not None:
                left = size - inner.pos
                if left > 0 and inner.pos > 0:
                    self.b.update(node, help=" ".join(x for x in (self.b.node(node)["help"], f"O template não descreve os últimos {left} bytes deste trecho.") if x))
            else:
                used = inner.here - at
                self.b.update(node, ranges=[[at, used]] if used > 0 else [])
        if size is not None:
            io.pos += size
        return new, node

    def instance(self, obj: _Obj, name: str):
        """Valor de uma instância, lido na primeira vez em que alguém precisa dele."""
        if obj.state.get(name) == "lendo":
            raise MissingValue(f"{name} depende dele mesmo")
        if name in obj.state:
            if name not in obj.values:
                raise MissingValue(f"{name} não pôde ser lido")
            return obj.values[name]
        field = obj.type.instances[name]
        obj.state[name] = "lendo"
        kept = (obj.item, obj.on, obj.index)
        try:
            if "value" in field:
                value = self.computed(obj, name, field)
            else:
                io = self.calc(obj, field, "io") if "io" in field else obj.io
                if not isinstance(io, _Io):
                    raise KsyError("io precisa ser um _io", line=field.at("io"), feature="io")
                before = (io.pos, io.bit)
                try:
                    if "pos" in field:
                        io.pos, io.bit = whole(self.calc(obj, field, "pos")), 0
                        if not 0 <= io.pos <= io.size:
                            raise _Stop(f"a posição {io.pos} fica fora do arquivo" if io.base == 0 else f"a posição {io.pos} fica fora do trecho", io.base + min(max(io.pos, 0), io.size), field.at("pos"))
                    value = self.field(obj, name, field, io)
                finally:
                    io.pos, io.bit = before
        except (_Stop, MissingValue) as exc:
            obj.state[name] = "falhou"
            obj.values.pop(name, None)
            self.unread(obj, name, field, exc)
            raise
        finally:
            obj.item, obj.on, obj.index = kept
        obj.state[name] = "pronta"
        obj.values[name] = value
        return value

    def computed(self, obj: _Obj, name: str, field: _Map):
        if "if" in field and not truth(self.calc(obj, field, "if")):
            return None
        value = self.calc(obj, field, "value")
        if isinstance(value, (int, EnumValue)) and field.get("enum") is not None:
            value = self.enumerate(obj, field, value.number if isinstance(value, EnumValue) else value)
        self.add(obj.node, name, str(field.get("-fa-label") or name), "value", [], field, value=self.json(value), display=self.shown(value, field), view="derived", category="metadata")
        return value

    def unread(self, obj: _Obj, name: str, field: _Map, exc: Exception) -> None:
        """Instância que falhou aparece na árvore com o motivo, sem parar o resto."""
        reason = exc.reason if isinstance(exc, _Stop) else str(exc)
        b = self.b
        if reason == NODE_LIMIT:
            if not b.partial:
                self.halt(exc)
            return
        b.partial = True
        if b.stop_reason is None:
            b.stop_reason = f"{name}: {reason} (linha {field.line} do template)"
        if len(b.nodes) < MAX_NODES:
            b.add(obj.node, name, str(field.get("-fa-label") or name), "erro", [], view="derived", status="invalid", category="invalid", display=f"não lido: {reason}")
