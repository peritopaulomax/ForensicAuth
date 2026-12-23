"""Histograma e entropia por blocos, em fluxo."""

from __future__ import annotations

import math

from forensics.binary_map.source import ByteSource

RANDOM_REF = {
    256: (7.17, 0.056),
    1024: (7.81, 0.017),
    4096: (7.95, 0.004),
    65536: (8.00, 0.001),
}


def histogram(src: ByteSource, offset: int, length: int) -> dict:
    counts = [0] * 256
    remaining = length
    pos = offset
    while remaining > 0:
        chunk = src.read(pos, min(1024 * 1024, remaining))
        if not chunk:
            break
        for byte in chunk:
            counts[byte] += 1
        pos += len(chunk)
        remaining -= len(chunk)
    total = sum(counts)
    mean = (sum(i * c for i, c in enumerate(counts)) / total) if total else 0.0
    expected = total / 256 if total else 0
    chi = sum(((c - expected) ** 2) / expected for c in counts) if expected else 0.0
    missing = [i for i, c in enumerate(counts) if c == 0]
    return {
        "offset": offset,
        "length": total,
        "counts": counts,
        "mean": mean,
        "chi_square_uniform": chi,
        "missing": missing[:64],
        "missing_count": len(missing),
    }


def entropy_blocks(src: ByteSource, offset: int, length: int, block: int) -> dict:
    block = max(16, min(block, 1024 * 1024))
    values = []
    pos = offset
    end = min(src.size, offset + length)
    while pos < end:
        data = src.read(pos, min(block, end - pos))
        values.append({"offset": pos, "length": len(data), "entropy": _shannon(data)})
        pos += len(data)
    ref = RANDOM_REF.get(block)
    return {
        "block": block,
        "random_reference": None if ref is None else {"mean": ref[0], "stdev": ref[1]},
        "blocks": values,
    }


def _shannon(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for byte in data:
        counts[byte] += 1
    total = len(data)
    ent = 0.0
    for count in counts:
        if count:
            p = count / total
            ent -= p * math.log2(p)
    return ent


def byte_classes(counts: list[int]) -> dict:
    nulls = counts[0]
    printable = sum(counts[i] for i in range(32, 127))
    high = sum(counts[i] for i in range(128, 256))
    ff = counts[255]
    control = sum(counts) - nulls - printable - high
    return {"null": nulls, "printable": printable, "control": control, "high": high, "ff": ff}
