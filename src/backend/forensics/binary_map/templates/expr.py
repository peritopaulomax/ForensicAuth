"""Expressões da linguagem Kaitai: análise e cálculo, sem usar eval.

Quem calcula informa como resolver nomes (`Scope`). Nada aqui lê o arquivo.
"""

from __future__ import annotations

import operator
import re
from functools import lru_cache
from typing import Any, Protocol

MAX_SHIFT = 4096
MAX_EXPR = 4000


class ExprError(ValueError):
    """Erro do template: expressão ou nome que não existe."""


class MissingValue(ValueError):
    """O valor existe no template, mas não neste arquivo (pulado por `if`, fora do alcance...)."""


class EnumValue:
    """Número com nome. Compara com outro valor do mesmo enum ou com o número."""

    __slots__ = ("enum", "number", "name")

    def __init__(self, enum: str, number: int, name: str | None):
        self.enum, self.number, self.name = enum, number, name

    def __eq__(self, other) -> bool:
        if isinstance(other, EnumValue):
            return self.enum == other.enum and self.number == other.number
        return isinstance(other, int) and self.number == other

    def __hash__(self) -> int:
        return hash(self.number)

    def __str__(self) -> str:
        number = f"{self.number} (0x{self.number:X})" if self.number > 9 else str(self.number)
        return f"{number} · {self.name or 'sem nome no template'}"


class Scope(Protocol):
    def name(self, name: str) -> Any: ...
    def enum(self, path: str, member: str) -> EnumValue: ...


_TOKEN = re.compile(
    r"\s*(?:(?P<num>0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*(?:\.\d+(?:[eE][+-]?\d+)?|[eE][+-]?\d+)?)"
    r"|(?P<name>[A-Za-z_]\w*)|(?P<str>'[^']*'|\"(?:[^\"\\]|\\.)*\")"
    r"|(?P<op>::|<<|>>|<=|>=|==|!=|//|[-+*/%&|^~<>()\[\]?:.,]))"
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "e": "\x1b"}
# Da menor para a maior precedência.
_LEVELS = (("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/", "//", "%"))
_COMPARE = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


def _tokens(text: str) -> list[tuple[str, str]]:
    out = []
    pos = 0
    text = text.rstrip()
    while pos < len(text):
        found = _TOKEN.match(text, pos)
        if not found:
            raise ExprError(f"expressão inválida: {text.strip()}")
        out.append((found.lastgroup, found[found.lastgroup]))
        pos = found.end()
    return out


class _Parser:
    def __init__(self, text: str):
        self.text = text.strip()
        self.items = _tokens(text)
        self.at = 0

    def fail(self):
        raise ExprError(f"expressão inválida: {self.text}")

    def peek(self) -> str:
        return self.items[self.at][1] if self.at < len(self.items) and self.items[self.at][0] != "str" else ""

    def take(self, *wanted: str) -> str:
        found = self.peek()
        if found and found in wanted:
            self.at += 1
            return found
        return ""

    def need(self, wanted: str) -> None:
        if not self.take(wanted):
            self.fail()

    def whole(self):
        node = self.ternary()
        if self.at != len(self.items):
            self.fail()
        return node

    def ternary(self):
        node = self.either()
        if self.take("?"):
            yes = self.ternary()
            self.need(":")
            return ("if", node, yes, self.ternary())
        return node

    def either(self):
        node = self.both()
        while self.take("or"):
            node = ("or", node, self.both())
        return node

    def both(self):
        node = self.negate()
        while self.take("and"):
            node = ("and", node, self.negate())
        return node

    def negate(self):
        return ("not", self.negate()) if self.take("not") else self.compare()

    def compare(self):
        node = self.level(0)
        sign = self.take(*_COMPARE)
        return ("cmp", sign, node, self.level(0)) if sign else node

    def level(self, depth: int):
        if depth == len(_LEVELS):
            return self.unary()
        node = self.level(depth + 1)
        while sign := self.take(*_LEVELS[depth]):
            node = ("math", sign, node, self.level(depth + 1))
        return node

    def unary(self):
        sign = self.take("-", "+", "~")
        return ("sign", sign, self.unary()) if sign else self.postfix(self.atom())

    def items_until(self, end: str) -> list:
        out = []
        while not self.take(end):
            out.append(self.ternary())
            if not self.take(","):
                self.need(end)
                break
        return out

    def atom(self):
        if self.at >= len(self.items):
            self.fail()
        kind, raw = self.items[self.at]
        self.at += 1
        if kind == "num":
            raw = raw.replace("_", "")
            return ("value", float(raw) if re.fullmatch(r"\d+(\.\d+)?([eE][+-]?\d+)?", raw) and not raw.isdigit() else int(raw, 0 if raw[:1] == "0" and len(raw) > 1 and not raw.isdigit() else 10))
        if kind == "str":
            body = raw[1:-1]
            if raw[0] == '"':
                body = re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda m: chr(int(m[1][1:], 16)) if len(m[1]) == 5 else _ESCAPES.get(m[1], m[1]), body)
            return ("value", body)
        if kind == "name":
            if raw in ("true", "false"):
                return ("value", raw == "true")
            if self.peek() == "::":
                path = [raw]
                while self.take("::"):
                    path.append(self.word())
                return ("enum", "::".join(path[:-1]), path[-1])
            return ("name", raw)
        if raw == "(":
            node = self.ternary()
            self.need(")")
            return node
        if raw == "[":
            return ("list", self.items_until("]"))
        return self.fail()

    def word(self) -> str:
        if self.at >= len(self.items) or self.items[self.at][0] != "name":
            self.fail()
        self.at += 1
        return self.items[self.at - 1][1]

    def postfix(self, node):
        while True:
            if self.take("."):
                name = self.word()
                if name == "as" and self.take("<"):
                    # Conversão de tipo não muda o valor aqui.
                    while not self.take(">"):
                        if self.at >= len(self.items):
                            self.fail()
                        self.at += 1
                    continue
                node = ("attr", node, name, self.items_until(")") if self.take("(") else [])
            elif self.take("["):
                index = self.ternary()
                self.need("]")
                node = ("index", node, index)
            else:
                return node


@lru_cache(maxsize=4096)
def parse(text: str):
    if len(text) > MAX_EXPR:
        raise ExprError("expressão longa demais")
    try:
        return _Parser(text).whole()
    except RecursionError as exc:
        raise ExprError("expressão aninhada demais") from exc


def parse_arguments(text: str) -> list:
    """Argumentos de `tipo(a, b)`."""
    return parse(f"[{text}]")[1]


def names_of(node) -> set[str]:
    """Nomes usados pela expressão, para conferir o template antes de ler."""
    if not isinstance(node, tuple):
        return set().union(*(names_of(x) for x in node)) if isinstance(node, list) else set()
    if node[0] == "name":
        return {node[1]}
    if node[0] in ("value", "enum"):
        return set()
    return set().union(set(), *(names_of(x) for x in node[1:] if isinstance(x, (tuple, list))))


def evaluate(node, scope: Scope) -> Any:
    kind = node[0]
    if kind == "value":
        return node[1]
    if kind == "name":
        return scope.name(node[1])
    if kind == "enum":
        return scope.enum(node[1], node[2])
    if kind == "list":
        return [evaluate(x, scope) for x in node[1]]
    if kind == "if":
        return evaluate(node[2] if truth(evaluate(node[1], scope)) else node[3], scope)
    if kind == "and":
        return truth(evaluate(node[1], scope)) and truth(evaluate(node[2], scope))
    if kind == "or":
        return truth(evaluate(node[1], scope)) or truth(evaluate(node[2], scope))
    if kind == "not":
        return not truth(evaluate(node[1], scope))
    if kind == "sign":
        value = number(evaluate(node[2], scope))
        return -value if node[1] == "-" else +value if node[1] == "+" else ~whole(value)
    if kind == "cmp":
        return _compare(node[1], evaluate(node[2], scope), evaluate(node[3], scope))
    if kind == "math":
        return _math(node[1], evaluate(node[2], scope), evaluate(node[3], scope))
    if kind == "index":
        items, at = evaluate(node[1], scope), whole(evaluate(node[2], scope))
        if not hasattr(items, "__getitem__") or isinstance(items, str):
            raise ExprError("só lista ou bytes aceitam [posição]")
        if not 0 <= at < len(items):
            raise MissingValue(f"posição {at} fora da lista de {len(items)}")
        return items[at]
    return _attribute(evaluate(node[1], scope), node[2], [evaluate(x, scope) for x in node[3]])


def truth(value) -> bool:
    if value is None:
        raise MissingValue("condição depende de um campo que não foi lido")
    return bool(value)


def number(value) -> int | float:
    if isinstance(value, EnumValue):
        return value.number
    if value is None:
        raise MissingValue("conta depende de um campo que não foi lido")
    if not isinstance(value, (int, float)):
        raise ExprError("conta com valor que não é número")
    return value


def whole(value) -> int:
    value = number(value)
    if isinstance(value, float) and not value.is_integer():
        raise ExprError("esperado número inteiro")
    return int(value)


def _plain(value):
    return value.load() if hasattr(value, "load") else bytes(value) if isinstance(value, list) and value and all(isinstance(x, int) and 0 <= x < 256 for x in value) else value


def _compare(sign: str, a, b) -> bool:
    a, b = _plain(a), _plain(b)
    if sign in ("==", "!="):
        return _COMPARE[sign](a, b)
    if isinstance(a, (str, bytes)) and type(a) is type(b):
        return _COMPARE[sign](a, b)
    return _COMPARE[sign](number(a), number(b))


def _math(sign: str, a, b):
    if sign == "+" and isinstance(a, str) and isinstance(b, str):
        return a + b
    a, b = number(a), number(b)
    if sign == "+":
        return a + b
    if sign == "-":
        return a - b
    if sign == "*":
        return a * b
    if sign in ("/", "//", "%"):
        if b == 0:
            raise MissingValue("divisão por zero na expressão")
        # Kaitai: divisão entre inteiros é inteira.
        if sign == "%":
            return a % b
        return a // b if sign == "//" or (isinstance(a, int) and isinstance(b, int)) else a / b
    a, b = whole(a), whole(b)
    if sign in ("<<", ">>"):
        if not 0 <= b <= MAX_SHIFT:
            raise MissingValue("deslocamento de bits fora do limite")
        return a << b if sign == "<<" else a >> b
    return a & b if sign == "&" else a | b if sign == "|" else a ^ b


def _attribute(value, name: str, args: list):
    if value is None:
        raise MissingValue(f"'.{name}' depende de um campo que não foi lido")
    if hasattr(value, "attribute"):
        return value.attribute(name)
    if name == "to_i":
        if isinstance(value, str):
            try:
                return int(value.strip(), whole(args[0]) if args else 10)
            except ValueError as exc:
                raise MissingValue(f"texto '{value[:20]}' não é número") from exc
        return int(number(value))
    if name == "to_s":
        if hasattr(value, "load"):
            return value.load().decode(args[0] if args else "utf-8", "replace")
        return str(number(value))
    if name in ("length", "size") and hasattr(value, "__len__"):
        return len(value)
    if name in ("first", "last") and hasattr(value, "__getitem__"):
        if not len(value):
            raise MissingValue("lista vazia")
        return value[0 if name == "first" else len(value) - 1]
    if name in ("min", "max") and isinstance(value, list) and value:
        return (min if name == "min" else max)(number(x) for x in value)
    if name == "reverse" and isinstance(value, str):
        return value[::-1]
    if name == "substring" and isinstance(value, str) and len(args) == 2:
        return value[whole(args[0]) : whole(args[1])]
    raise ExprError(f"'.{name}' não existe para este valor")
