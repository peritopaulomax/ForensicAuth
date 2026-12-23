"""Leitor ISO BMFF / HEIC: caixas e amostras de cada trilha.

As amostras saem de stsc + stsz + stco/co64, trilha por trilha. Só é
"sem referência" o byte de mdat que nenhuma amostra de nenhuma trilha cobre.
"""

from __future__ import annotations

import struct
from array import array

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.fmt import num
from forensics.binary_map.readers.isobmff_fields import describe
from forensics.binary_map.source import ByteSource

SPEC = "ISO/IEC 14496-12"
TABLE_LIMIT = 50_000_000
UNIT_LIMIT = 400_000

_CONTAINERS = {
    b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf", b"udta",
    b"meta", b"ipro", b"sinf", b"moof", b"traf", b"mvex", b"mfra",
}
_CATEGORY = {
    b"ftyp": "header",
    b"mdat": "payload",
    b"free": "payload",
    b"skip": "payload",
    b"udta": "metadata",
    b"meta": "metadata",
    b"uuid": "metadata",
}
_TABLES = (b"stsc", b"stsz", b"stz2", b"stco", b"co64", b"stts", b"mdhd", b"hdlr")


def read_isobmff(src: ByteSource, builder: MapBuilder, *, heic: bool = False) -> None:
    title = "HEIC/HEIF" if heic else "ISO BMFF"
    root = builder.add(
        None,
        "arquivo",
        "Arquivo",
        "container",
        [[0, src.size]],
        display=f"{num(src.size)} bytes · {title}",
        status="opaque",
        category="page",
        spec_ref=SPEC,
        paint=False,
    )
    ctx = {"tracks": [], "track": None, "mdat": [], "fragmented": False}
    _walk(src, builder, root, 0, src.size, ctx, depth=0)
    samples = _resolve_tracks(src, builder, ctx)
    builder._pending_unreferenced = None if ctx["fragmented"] else (ctx["mdat"], samples)
    builder.summary = {
        "format_label": title,
        "tracks": [
            {
                "handler": track.get("handler"),
                "samples": track.get("sample_count", 0),
                "duration_s": track.get("duration_s"),
            }
            for track in ctx["tracks"]
        ],
        "audio_units": sum(track.get("sample_count", 0) for track in ctx["tracks"]),
        "unit_label": "amostras",
        "fragmented": ctx["fragmented"],
    }


def _walk(src, builder, parent, start, end, ctx, depth) -> None:
    if depth > 32:
        builder.partial = True
        builder.stop_reason = "profundidade de caixas acima de 32"
        return
    offset = start
    while offset + 8 <= end:
        header = src.read(offset, 8)
        size = struct.unpack(">I", header[:4])[0]
        kind = header[4:8]
        header_len = 8
        if size == 1:
            large = src.read(offset + 8, 8)
            if len(large) < 8:
                _invalid(builder, parent, offset, end - offset, "Caixa com tamanho estendido truncada")
                return
            size = struct.unpack(">Q", large)[0]
            header_len = 16
        elif size == 0:
            size = end - offset
        name = kind.decode("latin-1", "replace")
        if size < header_len or offset + size > end:
            _invalid(
                builder,
                parent,
                offset,
                end - offset,
                f"Caixa {name!r} declara {num(size)} bytes; restam {num(end - offset)}",
                top=depth == 0,
                declared=size,
            )
            return
        category = _CATEGORY.get(kind, "header")
        is_mdat = kind == b"mdat"
        node = builder.add(
            parent,
            name,
            name,
            "box",
            [[offset, size]],
            value=size,
            display=f"{num(size)} bytes",
            status="opaque" if is_mdat else "field",
            category=category,
            spec_ref=SPEC,
            paint=False,
        )
        builder.add(node, "tamanho", "Tamanho", "u64be" if header_len == 16 else "u32be",
                    [[offset, 4]] if header_len == 8 else [[offset, 4], [offset + 8, 8]],
                    value=size, display=f"{num(size)} bytes", category=category, spec_ref=SPEC,
                    help="Tamanho total da caixa, com o cabeçalho.")
        builder.add(node, "tipo", "Tipo", "fourcc", [[offset + 4, 4]], value=name, category=category,
                    spec_ref=SPEC, help="Código de quatro letras da caixa.")
        body = offset + header_len
        body_len = size - header_len
        if is_mdat:
            builder.coverage.paint(body, body_len, "opaque")
            builder.add(node, "dados", "Dados de mídia", "bytes", [[body, body_len]],
                        display=f"{num(body_len)} bytes", status="opaque", category="payload",
                        spec_ref=SPEC, help="Amostras de áudio e vídeo apontadas pelas tabelas das trilhas.")
            ctx["mdat"].append((body, body + body_len))
        elif kind in (b"free", b"skip"):
            builder.coverage.paint(body, body_len, "padding")
        elif kind in _CONTAINERS:
            if kind == b"trak":
                ctx["track"] = {"node": node}
                ctx["handler"] = None
                ctx["tracks"].append(ctx["track"])
            if kind in (b"moof", b"mvex"):
                ctx["fragmented"] = True
            # No MOV da Apple, `meta` não tem versão e opções: a primeira caixa vem logo depois do tipo.
            versioned = kind == b"meta" and src.read(body + 4, 4) != b"hdlr"
            child = body + (4 if versioned else 0)
            if versioned:
                builder.add(node, "versao_flags", "Versão e flags", "u32be", [[body, 4]], category=category, spec_ref=SPEC)
            _walk(src, builder, node, child, offset + size, ctx, depth + 1)
            if kind == b"trak":
                ctx["track"] = None
        else:
            if kind in _TABLES and ctx["track"] is not None:
                ctx["track"].setdefault(kind.decode("ascii"), (body, body_len, node))
                if kind == b"hdlr":
                    ctx["handler"] = src.read(body + 8, 4).decode("latin-1", "replace")
            known = describe(src, builder, kind, node, body, body_len, category, SPEC, ctx,
                             lambda inner, a, b: _walk(src, builder, inner, a, b, ctx, depth + 2))
            if body_len > 0 and not known:
                builder.add(node, "conteudo", "Conteúdo", "bytes", [[body, body_len]],
                            display=f"{num(body_len)} bytes", category=category, spec_ref=SPEC)
        offset += size
    if offset < end:
        node = builder.add(parent, "sem_caixa", "Bytes fora de caixa", "bytes", [[offset, end - offset]],
                           display=f"{num(end - offset)} bytes", status="unknown", category="unknown",
                           help="Nenhuma caixa declara estes bytes.")
        builder.finding("BMFF_TRAILING", "high", f"{num(end - offset)} bytes fora de qualquer caixa",
                        [[offset, end - offset]], causes=["dados anexados", "caixa removida", "arquivo concatenado"],
                        node_id=node)


def _invalid(builder, parent, offset, length, message, *, top=False, declared=None) -> None:
    status = "unknown" if top else "invalid"
    node = builder.add(parent, "caixa_invalida", "Caixa com tamanho impossível", "bytes", [[offset, length]],
                       display=f"{num(length)} bytes", status=status, category=status,
                       help="O tamanho declarado não cabe no espaço disponível.")
    builder.finding("BMFF_SIZE", "high", message, [[offset, length]],
                    causes=["dados anexados", "arquivo truncado", "caixa editada"], node_id=node,
                    data={"declarado": declared, "restante": length})


def _u32_table(src, offset, count) -> array:
    data = src.read(offset, count * 4)
    table = array("I")
    table.frombytes(data[: (len(data) // 4) * 4])
    table.byteswap()
    return table


def _resolve_tracks(src, builder, ctx) -> list[tuple[int, int]]:
    """Intervalos [início, fim) de cada chunk, já somando as amostras."""
    chunks: list[tuple[int, int]] = []
    units = 0
    for track in ctx["tracks"]:
        try:
            info = _track_samples(src, track)
        except (struct.error, ValueError) as exc:
            builder.finding("BMFF_TABLE", "medium", f"Tabela de amostras ilegível: {exc}", [])
            continue
        if info is None:
            continue
        handler = track.get("handler") or "trilha"
        for start, end, first_sample, count in info["chunks"]:
            chunks.append((start, end))
            if end > src.size:
                builder.finding("BMFF_CHUNK_OUTSIDE", "high",
                                f"Chunk da trilha {handler} aponta para além do fim do arquivo ({num(start)})",
                                [[min(start, src.size - 1), 1]], causes=["arquivo truncado", "tabela editada"])
        times = info["times"]
        for index, (offset, size) in enumerate(info["samples"]):
            if units >= UNIT_LIMIT:
                break
            t0, dur = times[index] if index < len(times) else (None, None)
            if t0 is None:
                continue
            builder.add_unit(offset, size, t0, dur, track["node"], handler)
            units += 1
    return chunks


def _track_samples(src, track) -> dict | None:
    if "stsz" not in track or ("stco" not in track and "co64" not in track) or "stsc" not in track:
        return None
    if "hdlr" in track:
        body, _, _ = track["hdlr"]
        track["handler"] = src.read(body + 8, 4).decode("latin-1", "replace")
    timescale = None
    if "mdhd" in track:
        body, _, _ = track["mdhd"]
        version = src.read(body, 1)[0]
        timescale = struct.unpack(">I", src.read(body + (20 if version == 1 else 12), 4))[0] or None
    body, _, _ = track["stsz"]
    fixed, count = struct.unpack(">II", src.read(body + 4, 8))
    if count > TABLE_LIMIT:
        raise ValueError("stsz acima do limite")
    sizes = None if fixed else _u32_table(src, body + 12, count)
    wide = "co64" in track
    body, _, _ = track["co64" if wide else "stco"]
    nchunks = struct.unpack(">I", src.read(body + 4, 4))[0]
    if nchunks > TABLE_LIMIT:
        raise ValueError("tabela de chunks acima do limite")
    if wide:
        raw = array("Q")
        data = src.read(body + 8, nchunks * 8)
        raw.frombytes(data[: (len(data) // 8) * 8])
        raw.byteswap()
        offsets = raw
    else:
        offsets = _u32_table(src, body + 8, nchunks)
    body, _, _ = track["stsc"]
    nruns = struct.unpack(">I", src.read(body + 4, 4))[0]
    if nruns > TABLE_LIMIT:
        raise ValueError("stsc acima do limite")
    runs = _u32_table(src, body + 8, nruns * 3)
    samples: list[tuple[int, int]] = []
    chunks: list[tuple[int, int, int, int]] = []
    sample = 0
    for r in range(nruns):
        first_chunk, per_chunk = runs[r * 3], runs[r * 3 + 1]
        last_chunk = runs[(r + 1) * 3] - 1 if r + 1 < nruns else len(offsets)
        for chunk in range(first_chunk, last_chunk + 1):
            if chunk < 1 or chunk > len(offsets) or sample >= count:
                break
            pos = offsets[chunk - 1]
            start = pos
            first = sample
            for _ in range(per_chunk):
                if sample >= count:
                    break
                size = fixed if fixed else sizes[sample]
                samples.append((pos, size))
                pos += size
                sample += 1
            chunks.append((start, pos, first, sample - first))
    track["sample_count"] = sample
    times: list[tuple[float, float]] = []
    if "stts" in track and timescale:
        body, _, _ = track["stts"]
        nent = struct.unpack(">I", src.read(body + 4, 4))[0]
        if nent <= TABLE_LIMIT:
            table = _u32_table(src, body + 8, nent * 2)
            clock_ticks = 0
            for e in range(nent):
                n, delta = table[e * 2], table[e * 2 + 1]
                for _ in range(n):
                    if len(times) >= min(sample, UNIT_LIMIT):
                        break
                    times.append((clock_ticks / timescale, delta / timescale))
                    clock_ticks += delta
                if len(times) >= min(sample, UNIT_LIMIT):
                    break
            track["duration_s"] = round(clock_ticks / timescale, 6) if len(times) == sample else None
    return {"chunks": chunks, "samples": samples, "times": times}


def apply_unreferenced(builder: MapBuilder) -> None:
    pending = getattr(builder, "_pending_unreferenced", None)
    if not pending:
        return
    mdats, chunks = pending
    if not chunks:
        return
    merged: list[list[int]] = []
    for start, end in sorted(chunks):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for m_start, m_end in mdats:
        cursor = m_start
        for c_start, c_end in merged:
            if c_end <= cursor or c_start >= m_end:
                continue
            if c_start > cursor:
                builder.coverage.paint(cursor, c_start - cursor, "unreferenced")
            cursor = max(cursor, c_end)
            if cursor >= m_end:
                break
        if cursor < m_end:
            builder.coverage.paint(cursor, m_end - cursor, "unreferenced")
