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


def structural_repeat(units: list[tuple[int, bytes]], minimum_run: int = 4) -> list[dict]:
    """units: (offset, conteúdo). Silêncio (todos zero ou todos iguais curtos) é descartado."""
    hashes = []
    for offset, content in units:
        if not content or content == bytes(len(content)) or len(set(content)) == 1:
            hashes.append((offset, None, len(content)))
        else:
            hashes.append((offset, hashlib.sha256(content).hexdigest(), len(content)))
    found = []
    n = len(hashes)
    for i in range(n):
        if hashes[i][1] is None:
            continue
        for j in range(i + minimum_run, n):
            run = 0
            while (
                i + run < n
                and j + run < n
                and hashes[i + run][1]
                and hashes[i + run][1] == hashes[j + run][1]
            ):
                run += 1
            if run >= minimum_run:
                found.append(
                    {
                        "count": run,
                        "first": hashes[i][0],
                        "second": hashes[j][0],
                        "filter": "silêncio e unidade constante excluídos",
                    }
                )
                if len(found) >= 50:
                    return found
    return found
