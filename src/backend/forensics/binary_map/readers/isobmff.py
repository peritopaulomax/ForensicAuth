"""Leitor ISO BMFF / HEIC: caixas e amostras referenciadas pelo stco/co64."""

from __future__ import annotations

import struct

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource

_CONTAINERS = {
    b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf", b"udta",
    b"meta", b"ipro", b"sinf", b"moof", b"traf", b"mvex", b"mfra",
}


def read_isobmff(src: ByteSource, builder: MapBuilder, *, heic: bool = False) -> None:
    title = "HEIC/HEIF" if heic else "ISO BMFF"
    root = builder.add(None, "isobmff", title, "container", [[0, src.size]], status="opaque", paint=False, spec_ref="ISO/IEC 14496-12")
    referenced: list[tuple[int, int]] = []
    _walk(src, builder, root, 0, src.size, referenced, depth=0)
    _mark_unreferenced(src, builder, referenced)


def _walk(src, builder, parent, start, end, referenced, depth) -> None:
    if depth > 32:
        builder.partial = True
        builder.stop_reason = "profundidade de caixas"
        return
    offset = start
    while offset + 8 <= end:
        header = src.read(offset, 8)
        if len(header) < 8:
            break
        size = struct.unpack(">I", header[:4])[0]
        kind = header[4:8]
        header_len = 8
        if size == 1:
            large = src.read(offset + 8, 8)
            if len(large) < 8:
                builder.finding("GEN_SIZE", "high", "Caixa com tamanho estendido truncada", [[offset, end - offset]])
                builder.coverage.paint(offset, end - offset, "invalid")
                return
            size = struct.unpack(">Q", large)[0]
            header_len = 16
        elif size == 0:
            size = end - offset
        if size < header_len or offset + size > end:
            builder.finding("GEN_SIZE", "high", f"Caixa {kind!r} declara tamanho inválido", [[offset, min(size, end - offset)]])
            builder.coverage.paint(offset, end - offset, "invalid")
            return
        name = kind.decode("latin-1", "replace")
        status = "opaque" if kind == b"mdat" else "field"
        node = builder.add(
            parent,
            name,
            name,
            "box",
            [[offset, size]],
            value=size,
            display=f"{name} ({size} bytes)",
            status=status,
            spec_ref="ISO/IEC 14496-12",
            paint=kind != b"mdat",
        )
        if kind == b"mdat":
            builder.coverage.paint(offset, header_len, "field")
            builder.coverage.paint(offset + header_len, size - header_len, "opaque")
        if kind in _CONTAINERS:
            child_start = offset + header_len
            if kind == b"meta":
                child_start += 4  # versão e flags
            _walk(src, builder, node, child_start, offset + size, referenced, depth + 1)
        elif kind in (b"stco", b"co64"):
            _read_chunk_offsets(src, builder, node, offset, size, header_len, wide=kind == b"co64", referenced=referenced)
        elif kind == b"stsz":
            _read_stsz(src, offset, size, header_len, referenced)
        offset += size
    if offset < end:
        builder.coverage.paint(offset, end - offset, "unknown")
        builder.finding("GEN_UNKNOWN", "medium", f"{end - offset} bytes sem caixa a partir de {offset}", [[offset, end - offset]])


def _read_chunk_offsets(src, builder, node, offset, size, header_len, wide, referenced) -> None:
    body = offset + header_len + 4
    if body + 4 > offset + size:
        return
    count = struct.unpack(">I", src.read(body, 4))[0]
    width = 8 if wide else 4
    table = body + 4
    builder.add(node, "entry_count", "Quantidade", "u32be", [[body, 4]], value=count, spec_ref="ISO/IEC 14496-12")
    limit = min(count, 100000)
    for i in range(limit):
        pos = table + i * width
        if pos + width > offset + size:
            builder.finding("GEN_SIZE", "high", "Tabela de chunks truncada", [[pos, offset + size - pos]])
            break
        raw = src.read(pos, width)
        chunk_off = struct.unpack(">Q" if wide else ">I", raw)[0]
        referenced.append((chunk_off, -1))  # tamanho resolvido depois se stsz existir
        if i < 20:
            builder.add(node, f"chunk_{i}", f"Chunk {i}", "u64be" if wide else "u32be", [[pos, width]], value=chunk_off)
    if count > limit:
        builder.partial = True
        builder.stop_reason = "tabela de chunks acima do limite de nós"


def _read_stsz(src, offset, size, header_len, referenced) -> None:
    body = offset + header_len + 4
    if body + 8 > offset + size:
        return
    sample_size = struct.unpack(">I", src.read(body, 4))[0]
    count = struct.unpack(">I", src.read(body + 4, 4))[0]
    # Sem mapa stsc completo, marca o início de cada chunk com tamanho mínimo 1
    # e, se sample_size fixo, usa esse tamanho como referência aproximada do primeiro sample.
    span = sample_size if sample_size else 1
    for i, (chunk_off, _) in enumerate(list(referenced)):
        if chunk_off >= 0:
            referenced[i] = (chunk_off, span)


def _mark_unreferenced(src, builder, referenced) -> None:
    spans = sorted((off, max(length, 1)) for off, length in referenced if 0 <= off < src.size)
    # Percorre regiões opaque de mdat e marca o que nenhum chunk cobre.
    # Sem stsc, a cobertura de referência é parcial: só o início de cada chunk.
    # Bytes de mdat fora de qualquer caixa já foram tratados. Aqui, lacunas entre
    # offsets de chunk dentro do arquivo, quando há tabela, viram unreferenced
    # apenas se o byte está em mdat e nenhum intervalo de chunk o cobre de forma contínua.
    if not spans:
        return
    # Marca como unreferenced os bytes de mdat anteriores ao primeiro chunk e posteriores ao último,
    # quando a tabela de chunks existe.
    first = spans[0][0]
    last = spans[-1][0] + spans[-1][1]
    # Não rebaixa cabeçalhos: só pinta unreferenced sobre opaque.
    regions = builder.coverage.finalize()
    # finalize consome o mapa; repintar a partir das regiões seria perder o estado.
    # Em vez disso, a pintura unreferenced ocorre antes do finalize do engine.
    # Como finalize altera overlaps, o engine chama finalize uma vez. Então não chamar aqui.
    builder._pending_unreferenced = (regions, first, last, spans)


def apply_unreferenced(builder: MapBuilder) -> None:
    pending = getattr(builder, "_pending_unreferenced", None)
    if not pending:
        return
    regions, first, last, spans = pending
    covered = []
    for off, length in spans:
        covered.append((off, off + length))
    covered.sort()
    merged = []
    for start, end in covered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    for region in regions:
        if region["status"] != "opaque":
            continue
        start = region["start"]
        end = start + region["length"]
        cursor = start
        for c0, c1 in merged:
            if c1 <= cursor or c0 >= end:
                continue
            if c0 > cursor:
                builder.coverage.paint(cursor, min(c0, end) - cursor, "unreferenced")
            cursor = max(cursor, c1)
            if cursor >= end:
                break
        if cursor < end:
            builder.coverage.paint(cursor, end - cursor, "unreferenced")
    if first or last:
        builder.finding(
            "GEN_UNREFERENCED",
            "medium",
            "Há bytes de mídia fora dos trechos apontados pela tabela de chunks",
            [[first, 0]],
            causes=["amostra retirada da tabela", "folga de alinhamento", "caixa mdat maior que as amostras"],
        )
