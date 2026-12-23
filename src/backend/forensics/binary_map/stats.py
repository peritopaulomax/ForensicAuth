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


def profile_block(size: int, points: int = 2000) -> int:
    block = 256
    while block * points < size:
        block *= 2
    return block


def random_reference(block: int) -> dict:
    ref = RANDOM_REF.get(block)
    if ref is not None:
        return {"mean": ref[0], "stdev": ref[1], "approximate": False}
    return {"mean": round(8 - 255 / (2 * block * math.log(2)), 3), "stdev": None, "approximate": True}


def file_profile(src: ByteSource, points: int = 2000, report=None) -> dict:
    """Entropia e histograma do arquivo inteiro, em até `points` blocos."""
    import numpy as np

    block = profile_block(src.size, points)
    chunk = max(block, 4 * 1024 * 1024)
    total = np.zeros(256, dtype=np.int64)
    entropy: list[float] = []
    pos = 0
    while pos < src.size:
        data = src.read(pos, min(chunk, src.size - pos))
        if not data:
            break
        arr = np.frombuffer(data, dtype=np.uint8)
        total += np.bincount(arr, minlength=256)
        nblocks = -(-len(arr) // block)
        idx = (np.arange(len(arr), dtype=np.int64) // block) * 256 + arr
        counts = np.bincount(idx, minlength=nblocks * 256).reshape(nblocks, 256).astype(np.float64)
        sizes = counts.sum(axis=1, keepdims=True)
        p = np.divide(counts, sizes, out=np.zeros_like(counts), where=sizes > 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            ent = -(np.where(p > 0, p * np.log2(p), 0.0)).sum(axis=1)
        entropy.extend(round(float(v), 4) for v in ent)
        pos += len(data)
        if report is not None:
            report(pos / src.size if src.size else 1.0, f"{pos} de {src.size} bytes")
    counts_list = [int(v) for v in total]
    n = sum(counts_list)
    expected = n / 256 if n else 0
    return {
        "file_size": src.size,
        "block": block,
        "random_reference": random_reference(block),
        "entropy": entropy,
        "histogram": {
            "counts": counts_list,
            "length": n,
            "mean": (sum(i * c for i, c in enumerate(counts_list)) / n) if n else 0.0,
            "chi_square_uniform": sum(((c - expected) ** 2) / expected for c in counts_list) if expected else 0.0,
            "missing_count": sum(1 for c in counts_list if c == 0),
            "classes": byte_classes(counts_list),
        },
    }


def byte_classes(counts: list[int]) -> dict:
    nulls = counts[0]
    printable = sum(counts[i] for i in range(32, 127))
    high = sum(counts[i] for i in range(128, 256))
    ff = counts[255]
    control = sum(counts) - nulls - printable - high
    return {"null": nulls, "printable": printable, "control": control, "high": high, "ff": ff}
