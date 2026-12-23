"""Comparação byte a byte e alinhada."""

from __future__ import annotations

import difflib
import hashlib
import json
import re

from forensics.binary_map.fmt import clock
from forensics.binary_map.source import ByteSource

MAX_ALIGN = 8 * 1024 * 1024


def compare_bytes(a: ByteSource, b: ByteSource, shift: int = 0) -> dict:
    diffs = []
    size = max(a.size, b.size)
    pos = 0
    while pos < size and len(diffs) < 10000:
        left = a.read(pos, 1) if pos < a.size else b""
        right_pos = pos + shift
        right = b.read(right_pos, 1) if 0 <= right_pos < b.size else b""
        if left != right:
            diffs.append({"offset": pos, "a": left.hex(), "b": right.hex()})
        pos += 1
    return {"mode": "bytes", "differences": diffs, "partial": len(diffs) >= 10000}


def compare_aligned(a: ByteSource, b: ByteSource) -> dict:
    if a.size > MAX_ALIGN or b.size > MAX_ALIGN:
        return {
            "mode": "aligned",
            "partial": True,
            "reason": "alinhamento completo limitado a 8 MB; use comparação por blocos",
            "blocks": _block_diff(a, b),
        }
    left = a.read(0, a.size)
    right = b.read(0, b.size)
    matcher = difflib.SequenceMatcher(a=left, b=right, autojunk=False)
    changes = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        changes.append({"op": tag, "a": [i1, i2 - i1], "b": [j1, j2 - j1]})
    return {"mode": "aligned", "changes": changes, "partial": False}


SUMMARY_ROWS = (
    ("format_label", "Formato"),
    ("vendor", "Vendor"),
    ("channels", "Canais"),
    ("input_rate", "Taxa de entrada"),
    ("pre_skip", "Pre-skip"),
    ("pages", "Páginas"),
    ("frames", "Quadros"),
    ("audio_units", "Unidades de áudio"),
    ("duration_s", "Duração estrutural"),
    ("crc_errors", "Páginas com CRC inválido"),
    ("unknown_bytes", "Bytes não identificados"),
    ("repeats", "Trechos repetidos"),
)
FIELD_DIFF_CAP = 2000


def first_difference(a: ByteSource, b: ByteSource, chunk: int = 1024 * 1024) -> int | None:
    size = min(a.size, b.size)
    pos = 0
    while pos < size:
        left = a.read(pos, min(chunk, size - pos))
        right = b.read(pos, len(left))
        if left != right:
            for i, (x, y) in enumerate(zip(left, right)):
                if x != y:
                    return pos + i
        pos += len(left)
    return None if a.size == b.size else size


def _summary_value(key: str, summary: dict, coverage: dict):
    if key == "unknown_bytes":
        return (coverage or {}).get("bytes", {}).get("unknown", 0)
    value = summary.get(key)
    if key == "duration_s" and isinstance(value, (int, float)):
        return clock(value)
    if key == "input_rate" and isinstance(value, int):
        return f"{value} Hz"
    return value


UNIT_CAP = 200_000
UNIT_CHANGE_CAP = 5_000
_HASH_FULL = 1 << 20
_HASH_EDGE = 64 << 10
_MAX_DEPTH = 8
_ORDINAL = re.compile(r"\s*#?\d+$")


def _kind(label: str | None) -> str:
    return _ORDINAL.sub("", label or "").strip()


class _Tree:
    """Nós de um índice com assinaturas de bytes, para alinhar unidades e campos."""

    def __init__(self, conn, src: ByteSource):
        self.conn = conn
        self.src = src

    def children(self, parent_id: int | None, cap: int = UNIT_CAP) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, label, display, children_count, ranges, category FROM nodes "
            "WHERE view = 'file' AND parent_id IS ? ORDER BY id LIMIT ?",
            (parent_id, cap),
        )
        out = []
        for row in rows:
            item = dict(row)
            item["ranges"] = json.loads(item["ranges"] or "[]")
            out.append(item)
        return out

    def units(self) -> tuple[list[dict], bool]:
        """Unidades do arquivo: desce enquanto houver um único invólucro (ex.: 'Arquivo')."""
        level = self.children(None, UNIT_CAP + 1)
        while len(level) == 1 and level[0]["children_count"]:
            level = self.children(level[0]["id"], UNIT_CAP + 1)
        return level[:UNIT_CAP], len(level) > UNIT_CAP

    def digest(self, ranges: list[list[int]]) -> str:
        h = hashlib.sha256()
        for offset, length in ranges:
            if length <= _HASH_FULL:
                h.update(self.src.read(offset, length))
            else:
                h.update(length.to_bytes(8, "big"))
                h.update(self.src.read(offset, _HASH_EDGE))
                h.update(self.src.read(offset + length - _HASH_EDGE, _HASH_EDGE))
        return h.hexdigest()

    def exact_sig(self, node: dict) -> str:
        return f"{_kind(node['label'])}:{self.digest(node['ranges'])}"

    def content_sig(self, node: dict) -> str:
        """Carga da unidade (ex.: pacotes da página), sem numeração, tempo e CRC do cabeçalho."""
        ranges = []
        if node["children_count"]:
            for child in self.children(node["id"]):
                if child["category"] == "payload":
                    ranges.extend(child["ranges"])
        return f"{_kind(node['label'])}:{self.digest(ranges or node['ranges'])}"


def _start(node: dict) -> int | None:
    return node["ranges"][0][0] if node["ranges"] else None


def _length(node: dict) -> int:
    return sum(length for _, length in node["ranges"])


class _FieldDiffs:
    def __init__(self, a: _Tree, b: _Tree):
        self.a, self.b = a, b
        self.items: list[dict] = []
        self.counts = {"different": 0, "only_a": 0, "only_b": 0, "consequence": 0}
        self.truncated = False

    def _add(self, kind: str, path: str, a: dict | None, b: dict | None, consequence: bool) -> None:
        self.counts["consequence" if consequence else kind] += 1
        if len(self.items) >= FIELD_DIFF_CAP:
            self.truncated = True
            return
        self.items.append(
            {
                "path": path,
                "kind": kind,
                "consequence": consequence,
                "a": None if a is None else (a["display"] or f"{_length(a)} bytes"),
                "b": None if b is None else (b["display"] or f"{_length(b)} bytes"),
                "a_offset": None if a is None else _start(a),
                "b_offset": None if b is None else _start(b),
            }
        )

    def pair(self, a: dict, b: dict, path: str, consequence: bool, depth: int = 0) -> None:
        if not a["children_count"] or not b["children_count"] or depth >= _MAX_DEPTH:
            if a["display"] != b["display"] or self.a.digest(a["ranges"]) != self.b.digest(b["ranges"]):
                self._add("different", path, a, b, consequence)
            return
        ca, cb = self.a.children(a["id"]), self.b.children(b["id"])
        sa = [self.a.exact_sig(n) for n in ca]
        sb = [self.b.exact_sig(n) for n in cb]
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=sa, b=sb, autojunk=False).get_opcodes():
            if tag == "equal":
                if not consequence:
                    # Mesmos bytes, valor interpretado diferente (ex.: CRC que deixou de conferir).
                    for x, y in zip(ca[i1:i2], cb[j1:j2]):
                        self.same_bytes(x, y, f"{path} › {x['label']}", depth + 1)
                continue
            pairs = min(i2 - i1, j2 - j1) if tag == "replace" else 0
            for k in range(pairs):
                x, y = ca[i1 + k], cb[j1 + k]
                name = x["label"] if x["label"] == y["label"] else f"{x['label']} ↔ {y['label']}"
                if _kind(x["label"]) == _kind(y["label"]):
                    self.pair(x, y, f"{path} › {name}", consequence, depth + 1)
                else:
                    self._add("only_a", f"{path} › {x['label']}", x, None, consequence)
                    self._add("only_b", f"{path} › {y['label']}", None, y, consequence)
            for x in ca[i1 + pairs : i2]:
                self._add("only_a", f"{path} › {x['label']}", x, None, consequence)
            for y in cb[j1 + pairs : j2]:
                self._add("only_b", f"{path} › {y['label']}", None, y, consequence)


    def same_bytes(self, a: dict, b: dict, path: str, depth: int) -> None:
        if not a["children_count"] or not b["children_count"] or depth >= _MAX_DEPTH:
            if a["display"] != b["display"]:
                self._add("different", path, a, b, False)
            return
        for x, y in zip(self.a.children(a["id"]), self.b.children(b["id"])):
            self.same_bytes(x, y, f"{path} › {x['label']}", depth + 1)


def _align_units(a: _Tree, b: _Tree, diffs: _FieldDiffs) -> dict:
    ua, a_cut = a.units()
    ub, b_cut = b.units()
    sa = [a.content_sig(n) for n in ua]
    sb = [b.content_sig(n) for n in ub]
    b_by_sig: dict[str, dict] = {}
    for node, sig in zip(ub, sb):
        b_by_sig.setdefault(sig, node)
    counts = {"equal": 0, "shifted": 0, "changed": 0, "inserted": 0, "removed": 0}
    changes: list[dict] = []

    def record(op: str, x: dict | None, y: dict | None, copy_of: dict | None = None) -> None:
        counts[op] += 1
        if len(changes) >= UNIT_CHANGE_CAP:
            return
        changes.append(
            {
                "op": op,
                "a_label": x and x["label"],
                "b_label": y and y["label"],
                "a_offset": x and _start(x),
                "b_offset": y and _start(y),
                "a_length": x and _length(x),
                "b_length": y and _length(y),
                "copy_of": copy_of and {"label": copy_of["label"], "offset": _start(copy_of)},
            }
        )

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=sa, b=sb, autojunk=False).get_opcodes():
        if tag == "equal":
            for x, y in zip(ua[i1:i2], ub[j1:j2]):
                if a.digest(x["ranges"]) == b.digest(y["ranges"]):
                    counts["equal"] += 1
                    continue
                record("shifted", x, y)
                diffs.pair(x, y, x["label"] if x["label"] == y["label"] else f"{x['label']} ↔ {y['label']}", True)
            continue
        pairs = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        for k in range(pairs):
            x, y = ua[i1 + k], ub[j1 + k]
            if _kind(x["label"]) != _kind(y["label"]):
                record("inserted", x, None, b_by_sig.get(sa[i1 + k]))
                record("removed", None, y)
                continue
            record("changed", x, y)
            diffs.pair(x, y, x["label"] if x["label"] == y["label"] else f"{x['label']} ↔ {y['label']}", False)
        for k in range(i1 + pairs, i2):
            record("inserted", ua[k], None, b_by_sig.get(sa[k]))
        for y in ub[j1 + pairs : j2]:
            record("removed", None, y)
    return {
        "unit_counts": counts,
        "unit_changes": changes,
        "units_partial": a_cut or b_cut or len(changes) >= UNIT_CHANGE_CAP,
    }


def compare_structure(
    a_conn, a_meta: dict, b_conn, b_meta: dict, a_src: ByteSource, b_src: ByteSource
) -> dict:
    """Comparação alinhada: unidades (páginas, quadros, caixas) pareadas pela carga antes dos campos.

    A é o arquivo questionado; B, o padrão. Unidade inserida existe só em A.
    """
    a_summary, b_summary = a_meta.get("summary") or {}, b_meta.get("summary") or {}
    a_cov, b_cov = a_meta.get("coverage_summary") or {}, b_meta.get("coverage_summary") or {}
    rows = []
    for key, label in SUMMARY_ROWS:
        left, right = _summary_value(key, a_summary, a_cov), _summary_value(key, b_summary, b_cov)
        if left is None and right is None:
            continue
        rows.append(
            {
                "key": key,
                "label": label,
                "a": "ausente" if left is None else left,
                "b": "ausente" if right is None else right,
                "different": str(left) != str(right),
            }
        )
    a_tree, b_tree = _Tree(a_conn, a_src), _Tree(b_conn, b_src)
    diffs = _FieldDiffs(a_tree, b_tree)
    units = _align_units(a_tree, b_tree, diffs)
    return {
        "mode": "structure",
        "aligned": True,
        "summary_rows": rows,
        **units,
        "field_counts": diffs.counts,
        "field_differences": diffs.items,
        "partial": diffs.truncated or units["units_partial"],
        "note": (
            "Unidades alinhadas pela carga antes de comparar os campos. Diferenças de numeração, tempo e CRC "
            "em unidades com a mesma carga aparecem separadas, como consequência de inserção ou remoção."
        ),
    }


def _block_diff(a: ByteSource, b: ByteSource, block: int = 65536) -> list[dict]:
    diffs = []
    pos = 0
    while pos < max(a.size, b.size) and len(diffs) < 1000:
        left = a.read(pos, block)
        right = b.read(pos, block)
        if left != right:
            diffs.append({"offset": pos, "length": max(len(left), len(right))})
        pos += block
    return diffs
