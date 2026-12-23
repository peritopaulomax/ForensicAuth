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
REPEAT_MAX_RUNS = 20000
# Periódico: o trecho volta ao menos 3 vezes seguidas, sem nada diferente entre as voltas.
PERIODIC_MIN_OCCURRENCES = 3
REPEAT_FILTER = "silêncio e unidades de até 3 bytes excluídos; mínimo de 4 em sequência"


def unit_key(content: bytes) -> dict:
    """Assinatura da unidade. Unidade de até 3 bytes (silêncio) não inicia sequência."""
    return {
        "key": hashlib.blake2b(content, digest_size=16).digest(),
        "eligible": len(content) >= REPEAT_MIN_BYTES,
    }


def _diagonal_runs(units: list[dict], minimum_run: int, report=None) -> tuple[list[tuple[int, int, int]], bool]:
    """Cada sequência idêntica (início, defasagem, tamanho) uma única vez, sem cortar na sobreposição."""
    positions: dict[bytes, list[int]] = {}
    for index, item in enumerate(units):
        if item.get("eligible"):
            bucket = positions.setdefault(item.get("key"), [])
            if len(bucket) < REPEAT_MAX_POSITIONS:
                bucket.append(index)
    covered: dict[int, int] = {}
    total = len(units)
    runs: list[tuple[int, int, int]] = []
    for i, item in enumerate(units):
        if report is not None and i % 5000 == 0:
            report(i / total if total else 1.0)
        if not item.get("eligible"):
            continue
        for j in positions.get(item.get("key"), ()):
            lag = j - i
            if lag <= 0 or covered.get(lag, -1) > i:
                continue
            run = 0
            while j + run < total and units[i + run]["key"] == units[j + run]["key"]:
                run += 1
            covered[lag] = i + run
            if run >= minimum_run:
                runs.append((i, lag, run))
                if len(runs) >= REPEAT_MAX_RUNS:
                    return runs, True
    return runs, False


def _group_runs(runs: list[tuple[int, int, int]]) -> list[list[int]]:
    """Junta sequências cujos trechos se sobrepõem ou se encadeiam."""
    parent = list(range(len(runs)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    intervals = []
    for n, (start, lag, size) in enumerate(runs):
        intervals.append((start, start + size, n))
        intervals.append((start + lag, start + lag + size, n))
    intervals.sort()
    reach, owner = -1, -1
    for lo, hi, n in intervals:
        if lo < reach:
            parent[find(n)] = find(owner)
        if hi > reach:
            reach, owner = hi, n
    groups: dict[int, list[int]] = {}
    for n in range(len(runs)):
        groups.setdefault(find(n), []).append(n)
    return list(groups.values())


def _segments(runs: list[tuple[int, int, int]]) -> list[tuple[int, int]]:
    pieces = sorted(
        piece for start, lag, size in runs for piece in ((start, start + size), (start + lag, start + lag + size))
    )
    merged: list[list[int]] = []
    for lo, hi in pieces:
        if merged and lo < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return [(lo, hi) for lo, hi in merged]


def _period(runs: list[tuple[int, int, int]]) -> int | None:
    """Período do sinal, ou None quando é cópia.

    Periódico só quando a repetição preenche o intervalo inteiro: a sequência idêntica cobre
    ao menos duas voltas seguidas, sem conteúdo diferente entre as ocorrências. Trechos iguais
    separados por conteúdo diferente são cópia, mesmo em intervalo regular.
    """
    contiguous = [lag for _start, lag, size in runs if size >= (PERIODIC_MIN_OCCURRENCES - 1) * lag]
    return min(contiguous) if contiguous else None


def _point(units: list[dict], index: int) -> dict:
    unit = units[index]
    return {"offset": unit["offset"], "time": unit.get("time"), "node_id": unit.get("node_id")}


def _span_seconds(units: list[dict], lo: int, hi: int) -> float:
    first, last = units[lo], units[hi - 1]
    return round((last.get("time") or 0) + (last.get("duration") or 0) - (first.get("time") or 0), 6)


def structural_repeat(
    units: list[dict],
    minimum_run: int = REPEAT_MIN_RUN,
    limit: int = 200,
    report=None,
) -> dict:
    """Sequências de pacotes ou quadros idênticos byte a byte, agrupadas.

    units: dicts com key e eligible (de unit_key), offset, end, time, duration, node_id, na ordem do arquivo.
    Sequências sobrepostas ou encadeadas do mesmo trecho viram um grupo. Grupo em que o trecho
    volta 3 vezes ou mais seguidas, sem conteúdo diferente entre as voltas, é padrão periódico;
    os demais são cópias, mesmo quando as posições são equidistantes.
    """
    runs, limit_reached = _diagonal_runs(units, minimum_run, report)
    copies: list[dict] = []
    periodic: list[dict] = []
    candidates: list[tuple[list[tuple[int, int, int]], list[tuple[int, int]]]] = []
    spans: list[tuple[int, int, int]] = []

    def pattern(period: int, lo: int, hi: int, repetitions: int, partial: bool) -> dict:
        step_s = (units[lo + period].get("time") or 0) - (units[lo].get("time") or 0) if lo + period < len(units) else None
        return {
            "period_units": period,
            "period_s": round(step_s, 6) if step_s is not None else None,
            "repetitions": repetitions,
            "partial": partial,
            "start": _point(units, lo),
            "end": {"end": units[hi - 1]["end"], "time": units[hi - 1].get("time")},
            "duration": _span_seconds(units, lo, hi),
            "filter": REPEAT_FILTER,
        }

    for members in sorted(_group_runs(runs), key=lambda g: min(runs[n][0] for n in g)):
        group = [runs[n] for n in members]
        segments = _segments(group)
        period = _period(group)
        if period is not None:
            lo, hi = segments[0][0], segments[-1][1]
            periodic.append(pattern(period, lo, hi, (hi - lo) // period, False))
            spans.append((period, lo, hi))
        else:
            candidates.append((group, segments))

    # Parcial: só trecho curto dentro ou ao lado (até um período) de sinal periódico já
    # confirmado, que volta com o mesmo período. Trecho absorvido estende o alcance do sinal,
    # para cobrir o encoder que converge aos poucos. Fora disso é cópia.
    def fits(group: list[tuple[int, int, int]], segments: list[tuple[int, int]]) -> int | None:
        for n, (period, lo, hi) in enumerate(spans):
            same = all(lag == period and size < lag for _s, lag, size in group)
            near = segments[-1][1] >= lo - period and segments[0][0] <= hi + period
            if same and near:
                return n
        return None

    fragments: dict[int, list[tuple[int, int]]] = {}
    pending = candidates
    changed = True
    while changed:
        changed = False
        rest = []
        for group, segments in pending:
            n = fits(group, segments)
            if n is None:
                rest.append((group, segments))
                continue
            period, lo, hi = spans[n]
            spans[n] = (period, min(lo, segments[0][0]), max(hi, segments[-1][1]))
            fragments.setdefault(period, []).extend(segments)
            changed = True
        pending = rest
    isolated = [group for group, _segments in pending]
    for period, segments in fragments.items():
        lo, hi = min(s[0] for s in segments), max(s[1] for s in segments)
        periodic.append(pattern(period, lo, hi, len(segments), True))
    periodic.sort(key=lambda item: item["start"]["offset"])

    for group in isolated:
        segments = _segments(group)
        start, lag, size = max(group, key=lambda r: (r[2], -r[0]))
        j = start + lag
        copies.append(
            {
                "count": size,
                "first_index": start,
                "second_index": j,
                "first": {**_point(units, start), "end": units[start + size - 1]["end"]},
                "second": {**_point(units, j), "end": units[j + size - 1]["end"]},
                "occurrences": [
                    {**_point(units, lo), "end": units[hi - 1]["end"], "count": hi - lo} for lo, hi in segments
                ],
                "duration": _span_seconds(units, start, start + size),
                "filter": REPEAT_FILTER,
            }
        )
    return {
        "copies": copies[:limit],
        "periodic": periodic[:limit],
        "limit_reached": limit_reached or len(copies) > limit or len(periodic) > limit,
        "limit": limit,
        "max_runs": REPEAT_MAX_RUNS,
        "filter": REPEAT_FILTER,
    }
