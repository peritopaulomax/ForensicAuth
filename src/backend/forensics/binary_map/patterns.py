"""Padrões repetitivos. Bloco repetido só entra após confirmação byte a byte."""

from __future__ import annotations

import hashlib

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


IDENTICAL_CHUNK = 4 * 1024 * 1024
IDENTICAL_MAX_POSITIONS = 20
IDENTICAL_MAX_ANCHORS = 12_000_000
IDENTICAL_EXTEND_LIMIT = 64 * 1024 * 1024
_B = 0x9E3779B97F4A7C15
_B_INV = pow(_B, -1, 1 << 64)


def _powers(base: int, n: int):
    import numpy as np

    out = np.empty(n, dtype=np.uint64)
    out[0] = 1
    if n > 1:
        out[1:] = np.cumprod(np.full(n - 1, base, dtype=np.uint64))
    return out


def _extend(src: ByteSource, offsets: list[int], start: int, end: int) -> tuple[int, int]:
    """Estende o trecho [start, end) da primeira posição enquanto todas as cópias concordam."""
    shifts = [o - offsets[0] for o in offsets]
    lo_room = min(start + d for d in shifts)
    hi_room = min(src.size - (end + d) for d in shifts)
    grown = 0
    while lo_room > 0 and grown < IDENTICAL_EXTEND_LIMIT:
        n = min(65536, lo_room)
        pieces = [src.read(start - n + d, n) for d in shifts]
        k = 0
        while k < n and all(p[n - 1 - k] == pieces[0][n - 1 - k] for p in pieces[1:]):
            k += 1
        start -= k
        lo_room -= k
        grown += k
        if k < n:
            break
    grown = 0
    while hi_room > 0 and grown < IDENTICAL_EXTEND_LIMIT:
        n = min(65536, hi_room)
        pieces = [src.read(end + d, n) for d in shifts]
        k = 0
        while k < n and all(p[k] == pieces[0][k] for p in pieces[1:]):
            k += 1
        end += k
        hi_room -= k
        grown += k
        if k < n:
            break
    return start, end


def identical_blocks(src: ByteSource, block: int = 64, limit: int = 100, report=None) -> dict:
    """Trechos idênticos no arquivo inteiro, a qualquer distância.

    Âncoras definidas pelo conteúdo: um resumo polinomial de `block` bytes é calculado em
    toda posição, e a posição vira âncora quando o resumo cai em 1 de `step` valores. Conteúdo
    igual gera as mesmas âncoras onde quer que esteja. Até 2 MB, toda posição é âncora.
    Janela de um só valor fica de fora (é sequência constante). Âncoras iguais são conferidas
    byte a byte, unidas e estendidas até onde as cópias deixam de coincidir.
    Uma cópia de `block + 4·step` bytes ou mais tem ≥ 98% de chance de conter uma âncora.
    """
    import numpy as np

    size = src.size
    step = 1 if size <= 2 * 1024 * 1024 else max(1, block // 4, -(-size // (IDENTICAL_MAX_ANCHORS * 2 // 3)))
    pow_inv = _powers(_B_INV, IDENTICAL_CHUNK + block)
    pow_b = _powers(_B, IDENTICAL_CHUNK + block)
    offs_parts: list = []
    dig_parts: list = []
    anchors = 0
    uniform = 0
    partial = False
    offset = 0
    while offset + block <= size:
        data = src.read(offset, min(IDENTICAL_CHUNK + block - 1, size - offset))
        n = len(data)
        a = np.frombuffer(data, dtype=np.uint8)
        q = np.zeros(n + 1, dtype=np.uint64)
        np.cumsum(a.astype(np.uint64) * pow_inv[:n], out=q[1:])
        h = (q[block:] - q[: n - block + 1]) * pow_b[block - 1 : n]
        sel = np.ones(len(h), dtype=bool) if step == 1 else ((h >> np.uint64(32)) % np.uint64(step) == 0)
        changes = np.zeros(n, dtype=np.int64)
        np.cumsum(a[1:] != a[:-1], out=changes[1:])
        flat = (changes[block - 1 :] - changes[: n - block + 1]) == 0
        uniform += int(np.count_nonzero(sel & flat))
        sel &= ~flat
        pos = np.nonzero(sel)[0]
        offs_parts.append(pos.astype(np.int64) + offset)
        dig_parts.append(h[pos])
        anchors += len(pos)
        offset += n - block + 1
        if report is not None:
            report(0.85 * offset / size)
        if anchors > IDENTICAL_MAX_ANCHORS:
            partial = True
            break
    scanned = min(size, offset + block - 1) if offset else 0
    del pow_inv, pow_b

    offs = np.concatenate(offs_parts) if offs_parts else np.empty(0, dtype=np.int64)
    digs = np.concatenate(dig_parts) if dig_parts else np.empty(0, dtype=np.uint64)
    del offs_parts, dig_parts
    order = np.argsort(digs, kind="stable")
    sorted_d = digs[order]
    del digs
    # Só resumos que aparecem duas vezes ou mais saem do numpy.
    same = sorted_d[1:] == sorted_d[:-1]
    del sorted_d
    in_group = np.zeros(len(order), dtype=bool)
    in_group[1:] |= same
    in_group[:-1] |= same
    first_of_group = np.zeros(len(order), dtype=bool)
    first_of_group[0:1] = in_group[0:1]
    first_of_group[1:] = in_group[1:] & ~same
    del same
    members = offs[order[in_group]]
    starts = np.nonzero(first_of_group[in_group])[0].tolist() + [len(members)]
    del order, in_group, first_of_group, offs
    groups: list[list[int]] = []
    for a_, b_ in zip(starts, starts[1:]):
        positions = sorted(members[a_:b_].tolist())
        base = src.read(positions[0], block)
        confirmed = [p for p in positions if p == positions[0] or src.read(p, block) == base]
        if len(confirmed) >= 2:
            groups.append(confirmed)
    if report is not None:
        report(0.9)

    # Âncoras da mesma cópia têm as mesmas distâncias e janelas que se tocam.
    groups.sort()
    chains: list[dict] = []
    open_chains: dict[tuple[int, ...], dict] = {}
    for offsets in groups:
        key = tuple(o - offsets[0] for o in offsets)
        chain = open_chains.get(key)
        if chain is not None and offsets[0] <= chain["end"]:
            chain["end"] = max(chain["end"], offsets[0] + block)
            continue
        chain = {"offsets": offsets, "start": offsets[0], "end": offsets[0] + block}
        open_chains[key] = chain
        chains.append(chain)
    seen: set[tuple] = set()
    runs: list[dict] = []
    for chain in chains:
        lo, hi = _extend(src, chain["offsets"], chain["start"], chain["end"])
        shift = lo - chain["start"]
        offsets = [o + shift for o in chain["offsets"]]
        key = (tuple(offsets), hi - lo)
        if key in seen:
            continue
        seen.add(key)
        runs.append({"offsets": offsets, "length": hi - lo})
    total = len(runs)
    runs.sort(key=lambda r: (-r["length"], r["offsets"][0]))
    found = [
        {
            "length": r["length"],
            "offsets": r["offsets"][:IDENTICAL_MAX_POSITIONS],
            "positions": len(r["offsets"]),
            "sha256": hashlib.sha256(src.read(r["offsets"][0], r["length"])).hexdigest(),
        }
        for r in runs[:limit]
    ]
    if report is not None:
        report(1.0)
    return {
        "blocks": found,
        "total": total,
        "limit_reached": total > limit,
        "block": block,
        "step": step,
        "anchors": anchors,
        "min_reliable_length": block + 4 * step if step > 1 else block,
        "scanned": scanned,
        "partial": partial,
        "uniform_skipped": uniform,
    }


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
