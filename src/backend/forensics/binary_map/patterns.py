"""Padrões repetitivos. Bloco repetido só entra após confirmação byte a byte."""

from __future__ import annotations

import hashlib
from collections import defaultdict

from forensics.binary_map.source import ByteSource


def constant_runs(src: ByteSource, minimum: int = 16) -> list[dict]:
    runs = []
    offset = 0
    while offset < src.size:
        chunk = src.read(offset, min(1024 * 1024, src.size - offset))
        i = 0
        while i < len(chunk):
            byte = chunk[i]
            j = i + 1
            while j < len(chunk) and chunk[j] == byte:
                j += 1
            # estende além do bloco
            abs_start = offset + i
            abs_end = offset + j
            if j == len(chunk):
                while abs_end < src.size and src.read(abs_end, 1) == bytes([byte]):
                    abs_end += 1
            if abs_end - abs_start >= minimum:
                runs.append({"offset": abs_start, "length": abs_end - abs_start, "byte": byte})
            i = j if abs_end == offset + j else (abs_end - offset)
            if abs_end > offset + len(chunk):
                offset = abs_end
                break
        else:
            offset += len(chunk)
        if len(runs) >= 1000:
            break
    return runs


def periodicity(src: ByteSource, offset: int, length: int, max_period: int = 256) -> dict:
    data = src.read(offset, min(length, 1024 * 1024))
    if len(data) < 8:
        return {"period": None, "score": 0}
    best_k = None
    best = 0.0
    sample = data[: min(len(data), 65536)]
    for k in range(1, min(max_period, len(sample) // 2) + 1):
        same = sum(1 for i in range(len(sample) - k) if sample[i] == sample[i + k])
        score = same / (len(sample) - k)
        if score > best:
            best = score
            best_k = k
    return {"period": best_k, "score": best, "sample": len(sample)}


def identical_blocks(src: ByteSource, block: int = 64, limit: int = 100) -> list[dict]:
    table: dict[str, list[int]] = defaultdict(list)
    offset = 0
    # Passo 1 encontra cópia fora de alinhamento. Arquivo grande usa janela rolante.
    step = 1 if src.size <= 2 * 1024 * 1024 else max(1, block // 4)
    while offset + block <= src.size and len(table) < 200000:
        piece = src.read(offset, block)
        digest = hashlib.sha256(piece).hexdigest()
        table[digest].append(offset)
        offset += step
    found = []
    for digest, positions in table.items():
        if len(positions) < 2:
            continue
        first = positions[0]
        base = src.read(first, block)
        confirmed = [first]
        for pos in positions[1:]:
            if src.read(pos, block) == base:
                confirmed.append(pos)
        if len(confirmed) >= 2:
            found.append({"length": block, "offsets": confirmed[:20], "sha256": digest})
        if len(found) >= limit:
            break
    return found


REPEAT_MIN_BYTES = 4
REPEAT_MIN_RUN = 4
REPEAT_MAX_POSITIONS = 64
REPEAT_FILTER = "silêncio e unidades de até 3 bytes excluídos; mínimo de 4 em sequência"


def unit_key(content: bytes) -> dict:
    """Assinatura da unidade. Unidade de até 3 bytes (silêncio) não inicia sequência."""
    return {
        "key": hashlib.blake2b(content, digest_size=16).digest(),
        "eligible": len(content) >= REPEAT_MIN_BYTES,
    }


def structural_repeat(
    units: list[dict],
    minimum_run: int = REPEAT_MIN_RUN,
    limit: int = 200,
    report=None,
) -> list[dict]:
    """Sequências de pacotes ou quadros idênticos byte a byte.

    units: dicts com key e eligible (de unit_key), offset, end, time, duration, node_id, na ordem do arquivo.
    Cada sequência sai com os dois intervalos em bytes e em tempo.
    """
    positions: dict[bytes, list[int]] = {}
    for index, item in enumerate(units):
        key = item.get("key")
        if item.get("eligible"):
            bucket = positions.setdefault(key, [])
            if len(bucket) < REPEAT_MAX_POSITIONS:
                bucket.append(index)
    seen: set[tuple[int, int]] = set()
    total = len(units)
    found: list[dict] = []
    for i, item in enumerate(units):
        if report is not None and i % 5000 == 0:
            report(i / total if total else 1.0)
        key = item.get("key")
        if not item.get("eligible"):
            continue
        for j in positions.get(key, []):
            if j <= i or (i, j) in seen:
                continue
            run = 0
            while j + run < total and i + run < j and units[i + run]["key"] == units[j + run]["key"]:
                seen.add((i + run, j + run))
                run += 1
            if run < minimum_run:
                continue
            first, first_end = units[i], units[i + run - 1]
            second, second_end = units[j], units[j + run - 1]
            span = (first_end.get("time") or 0) + (first_end.get("duration") or 0) - (first.get("time") or 0)
            found.append(
                {
                    "count": run,
                    "first_index": i,
                    "second_index": j,
                    "first": {"offset": first["offset"], "end": first_end["end"], "time": first.get("time"), "node_id": first.get("node_id")},
                    "second": {"offset": second["offset"], "end": second_end["end"], "time": second.get("time"), "node_id": second.get("node_id")},
                    "duration": round(span, 6),
                    "filter": REPEAT_FILTER,
                }
            )
            if len(found) >= limit:
                return found
    return found
