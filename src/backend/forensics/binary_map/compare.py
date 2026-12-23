"""Comparação byte a byte e alinhada."""

from __future__ import annotations

import difflib
import json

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


def _leaf_fields(conn, cap: int) -> dict[str, tuple[str, int]]:
    """Campos folha por caminho de nomes. Nomes repetidos entre irmãos ganham ordinal."""
    labels: dict[int, tuple[int | None, str]] = {}
    out: dict[str, tuple[str, int]] = {}
    rows = conn.execute(
        "SELECT id, parent_id, label, display, children_count, ranges FROM nodes WHERE view = 'file' ORDER BY id LIMIT ?",
        (cap,),
    )
    seen: dict[tuple[int | None, str], int] = {}
    for row in rows:
        parent = row["parent_id"]
        key = (parent, row["label"])
        n = seen.get(key, 0)
        seen[key] = n + 1
        name = row["label"] if n == 0 else f"{row['label']} #{n + 1}"
        prefix = labels[parent][1] + " › " if parent in labels else ""
        labels[row["id"]] = (parent, prefix + name)
        if row["children_count"] == 0:
            ranges = json.loads(row["ranges"])
            out[prefix + name] = (row["display"], ranges[0][0] if ranges else 0)
    return out


def compare_structure(a_conn, a_meta: dict, b_conn, b_meta: dict, cap: int = 500_000) -> dict:
    """Comparação por campo. O conteúdo do áudio fica de fora."""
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
    left_fields = _leaf_fields(a_conn, cap)
    right_fields = _leaf_fields(b_conn, cap)
    diffs = []
    counts = {"equal": 0, "different": 0, "only_a": 0, "only_b": 0}
    for path, (value, offset) in left_fields.items():
        other = right_fields.get(path)
        if other is None:
            counts["only_a"] += 1
            kind = "only_a"
        elif other[0] == value:
            counts["equal"] += 1
            continue
        else:
            counts["different"] += 1
            kind = "different"
        if len(diffs) < FIELD_DIFF_CAP:
            diffs.append({"path": path, "kind": kind, "a": value, "b": None if other is None else other[0], "a_offset": offset, "b_offset": None if other is None else other[1]})
    for path, (value, offset) in right_fields.items():
        if path in left_fields:
            continue
        counts["only_b"] += 1
        if len(diffs) < FIELD_DIFF_CAP:
            diffs.append({"path": path, "kind": "only_b", "a": None, "b": value, "a_offset": None, "b_offset": offset})
    return {
        "mode": "structure",
        "summary_rows": rows,
        "field_counts": counts,
        "field_differences": diffs,
        "partial": len(diffs) >= FIELD_DIFF_CAP or len(left_fields) >= cap or len(right_fields) >= cap,
        "note": "Comparação de estrutura. O conteúdo do áudio fica de fora.",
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
