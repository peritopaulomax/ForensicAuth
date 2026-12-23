"""Comparação byte a byte e alinhada."""

from __future__ import annotations

import difflib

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
