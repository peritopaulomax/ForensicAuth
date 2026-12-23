"""Leitor MP3: tags, quadros MPEG 1, 2 e 2.5, lacunas e truncamento.

A varredura é a do parser da spec 16 (`MP3Analyzer`), com confirmação por
quadros seguintes e ressincronização. Aqui só se monta a árvore do painel.
"""

from __future__ import annotations

from forensics.audio.mp3_parser import MP3Analyzer
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.fmt import clock, num
from forensics.binary_map.source import ByteSource

SPEC_FRAME = "ISO/IEC 11172-3 e 13818-3, seção 2.4.1"
SPEC_ID3V2 = "ID3v2.3/2.4, seção 3"
SPEC_ID3V1 = "ID3v1"
SPEC_APE = "APEv2"
FRAME_DETAIL_LIMIT = 200_000
UNIT_LIMIT = 400_000

_CODES = {
    "gap": ("MP3_GAP", "Lacuna entre quadros", "high"),
    "trailing": ("MP3_TRAILING", "Bytes após o último quadro", "high"),
    "unconfirmed_frame": ("MP3_UNCONFIRMED", "Quadro sem confirmação", "medium"),
    "truncated": ("MP3_TRUNCATED", "Quadro incompleto", "medium"),
}


def read_mp3(src: ByteSource, builder: MapBuilder) -> None:
    analyzer = MP3Analyzer(str(src.path))
    with open(src.path, "rb") as handle:
        analyzer.parse_id3v2(handle)
        analyzer.parse_id3v1(handle)
        analyzer.parse_frames(handle)
    root = builder.add(
        None,
        "arquivo",
        "Arquivo",
        "container",
        [[0, src.size]],
        display=f"{num(src.size)} bytes",
        status="opaque",
        category="page",
        spec_ref="MPEG-1/2 áudio",
        paint=False,
    )
    state = {"index": 0, "time": 0.0, "detailed": 0, "group": None, "group_frames": 0, "units": 0}
    for region in analyzer.regions:
        kind = region["kind"]
        start = region["start"]
        length = min(region["length"], src.size - start)
        if length <= 0:
            continue
        if length < region["length"]:
            builder.finding("GEN_SIZE", "medium", f"Bloco {kind} passa do fim: faltam {num(region['length'] - length)} bytes",
                            [[start, length]], causes=["arquivo cortado", "tamanho alterado"])
        if kind == "id3v2":
            _emit_id3v2(src, builder, root, analyzer, start, length)
        elif kind == "id3v1":
            _emit_id3v1(src, builder, root, start)
        elif kind in ("apev2", "lyrics3"):
            builder.add(
                root,
                kind,
                "APEv2" if kind == "apev2" else "Lyrics3",
                "struct",
                [[start, length]],
                display=f"{num(length)} bytes",
                category="metadata",
                spec_ref=SPEC_APE if kind == "apev2" else "Lyrics3 v2",
                help="Bloco de metadados anexado ao áudio.",
            )
        elif kind in ("mp3_frame", "xing"):
            _emit_frames(src, builder, root, analyzer, start, length, state)
        else:
            _emit_unrecognized(builder, root, analyzer, kind, start, length)
    for item in analyzer.findings_v2:
        if item["code"] in ("MP3_GAP", "MP3_TRUNCATED") or item["severity"] == "info":
            continue
        builder.finding(
            item["code"],
            item["severity"],
            item["message"],
            item.get("ranges") or [],
            causes=item.get("possible_causes") or [],
        )
        for off, size in (item.get("ranges") or [])[:1]:
            builder.flag_nodes_covering(off, min(size, 1))
    first = analyzer.frames.sample[0] if analyzer.frames.sample else None
    builder.summary = {
        "format_label": "MP3",
        "audio_units": analyzer._audio_frame_count,
        "frames": len(analyzer.frames),
        "unit_label": "quadros de áudio",
        "duration_s": round(analyzer.duration_structural or 0.0, 6),
        "version": first.version if first else None,
        "layer": first.layer if first else None,
        "sample_rate": first.samplerate if first else None,
        "gaps": [dict(item) for item in analyzer.gaps],
        "truncated": analyzer.truncated,
        "detail_limit": FRAME_DETAIL_LIMIT if state["detailed"] >= FRAME_DETAIL_LIMIT else None,
    }


def _emit_unrecognized(builder, root, analyzer, kind, start, length) -> None:
    code, label, severity = _CODES.get(kind, ("GEN_UNKNOWN", "Bytes não reconhecidos", "medium"))
    status = "invalid" if kind == "truncated" else "unknown"
    node = builder.add(
        root,
        kind,
        label,
        "bytes",
        [[start, length]],
        display=f"{num(length)} bytes",
        status=status,
        category=status,
        help="Nenhuma estrutura do formato explica estes bytes."
        if status == "unknown"
        else "O cabeçalho declara um quadro maior do que os bytes presentes.",
    )
    if kind == "truncated" and analyzer.truncated:
        message = (
            f"Último quadro incompleto: esperados {num(analyzer.truncated['expected'])} bytes, "
            f"presentes {num(analyzer.truncated['present'])}"
        )
        causes = ["arquivo truncado", "gravação interrompida"]
    elif kind == "trailing":
        message = f"{num(length)} bytes não reconhecidos após o último quadro"
        causes = ["dados anexados", "cópia de setor", "formato proprietário"]
    elif kind == "unconfirmed_frame":
        message = f"Cabeçalho de quadro sem quadro seguinte que o confirme: {num(length)} bytes"
        causes = ["inserção", "corrupção", "dados estranhos"]
    else:
        message = f"{num(length)} bytes não reconhecidos entre quadros"
        causes = ["inserção", "corrupção", "dados estranhos"]
    builder.finding(code, severity, message, [[start, length]], causes=causes, node_id=node)


def _emit_id3v2(src, builder, root, analyzer, start, length) -> None:
    raw = src.read(start, min(10, length))
    midstream = start > 0
    tag = builder.add(
        root,
        "id3v2",
        "ID3v2" + (" no meio do áudio" if midstream else ""),
        "struct",
        [[start, length]],
        display=f"{num(length)} bytes",
        category="metadata",
        spec_ref=SPEC_ID3V2,
        paint=False,
    )
    builder.coverage.paint(start, length, "field")
    if len(raw) < 10:
        return
    header = builder.add(tag, "cabecalho", "Cabeçalho ID3v2", "struct", [[start, 10]], category="metadata", spec_ref=SPEC_ID3V2)
    builder.add(header, "assinatura", "Assinatura", "bytes", [[start, 3]], value="ID3", category="metadata", spec_ref=SPEC_ID3V2, help="Marca que inicia a tag.")
    builder.add(
        header,
        "versao",
        "Versão",
        "u8",
        [[start + 3, 2]],
        value=f"2.{raw[3]}.{raw[4]}",
        category="metadata",
        spec_ref=SPEC_ID3V2,
        help="Versão principal e revisão.",
    )
    builder.add(header, "flags", "Flags", "u8", [[start + 5, 1]], value=raw[5], category="metadata", spec_ref=SPEC_ID3V2, help="Dessincronização, cabeçalho estendido, rodapé.")
    size = ((raw[6] & 0x7F) << 21) | ((raw[7] & 0x7F) << 14) | ((raw[8] & 0x7F) << 7) | (raw[9] & 0x7F)
    builder.add(
        header,
        "tamanho",
        "Tamanho",
        "syncsafe",
        [[start + 6, 4]],
        value=size,
        display=f"{num(size)} bytes",
        category="metadata",
        spec_ref=SPEC_ID3V2,
        help="Inteiro de 28 bits, 7 por byte, sem o cabeçalho.",
    )
    info = analyzer.id3v2 if start == 0 else None
    if not info or info.get("unsync") or info.get("extended_header"):
        return
    body = start + 10
    end = start + length
    for frame in info.get("frames_ordered") or []:
        frame_start = body + int(frame["offset"])
        header_len = 10 if info["version"] >= "2.3" else 6
        frame_len = header_len + int(frame["size"])
        if frame_start + frame_len > end:
            frame_len = end - frame_start
        if frame_len <= 0:
            continue
        text = frame.get("text")
        display = text if text else f"{num(int(frame['size']))} bytes"
        builder.add(
            tag,
            f"frame_{frame['id']}",
            frame["id"],
            "id3_frame",
            [[frame_start, frame_len]],
            value=text,
            display=str(display)[:200],
            category="metadata",
            spec_ref=SPEC_ID3V2,
            help="Quadro de metadados ID3v2.",
        )


def _emit_id3v1(src, builder, root, start) -> None:
    raw = src.read(start, 128)
    tag = builder.add(root, "id3v1", "ID3v1", "struct", [[start, 128]], category="metadata", spec_ref=SPEC_ID3V1, paint=False)

    def text(rel, length):
        return raw[rel:rel + length].split(b"\x00", 1)[0].decode("latin-1", errors="replace").strip()

    for name, label, rel, length in (
        ("assinatura", "Assinatura", 0, 3),
        ("titulo", "Título", 3, 30),
        ("artista", "Artista", 33, 30),
        ("album", "Álbum", 63, 30),
        ("ano", "Ano", 93, 4),
        ("comentario", "Comentário", 97, 30),
    ):
        value = text(rel, length)
        builder.add(tag, name, label, "string", [[start + rel, length]], value=value, category="metadata", spec_ref=SPEC_ID3V1)
    builder.add(tag, "genero", "Gênero", "u8", [[start + 127, 1]], value=raw[127], category="metadata", spec_ref=SPEC_ID3V1)


def _emit_frames(src, builder, root, analyzer, start, length, state) -> None:
    end = start + length
    offset = start
    group = builder.add(
        root,
        "quadros",
        "Quadros",
        "series",
        [[start, length]],
        status="opaque",
        category="payload",
        spec_ref=SPEC_FRAME,
        paint=False,
    )
    first_index = state["index"]
    while offset + 4 <= end:
        header = analyzer.parse_frame_header(src.read(offset, 4))
        if header is None or offset + header["size"] > end:
            builder.coverage.paint(offset, end - offset, "opaque")
            break
        size = header["size"]
        samples = 384 if header["layer"] == "I" else 1152 if header["layer"] == "II" or header["version"] == "1" else 576
        duration = samples / header["samplerate"]
        builder.coverage.paint(offset, 4, "field")
        builder.coverage.paint(offset + 4, size - 4, "opaque")
        index = state["index"]
        is_xing = False
        if index == 0:
            side = (17 if header["channel"] == "Mono" else 32) if header["version"] == "1" else (9 if header["channel"] == "Mono" else 17)
            window = src.read(offset + 4 + side, 8)
            is_xing = window[:4] in (b"Xing", b"Info") or src.read(offset + 36, 4) == b"VBRI"
        if state["detailed"] < FRAME_DETAIL_LIMIT:
            _emit_frame(builder, group, offset, header, index, state["time"], duration, is_xing)
            state["detailed"] += 1
        if not is_xing:
            if state["units"] < UNIT_LIMIT:
                builder.add_unit(offset, size, state["time"], duration, 0, "quadro")
                state["units"] += 1
            state["time"] += duration
        state["index"] += 1
        offset += size
    count = state["index"] - first_index
    builder.update(group, display=f"{num(count)} quadros", label=f"Quadros {first_index} a {state['index'] - 1}")


def _emit_frame(builder, group, offset, header, index, time, duration, is_xing) -> None:
    label = "Quadro Xing/Info" if is_xing else f"Quadro {index}"
    frame = builder.add(
        group,
        f"quadro_{index}",
        label,
        "mp3_frame",
        [[offset, header["size"]]],
        value=index,
        display=(
            "cabeçalho VBR" if is_xing else f"{clock(time)} · {header['bitrate']} kbps"
        ),
        status="opaque",
        category="payload",
        spec_ref=SPEC_FRAME,
        paint=False,
        time=None if is_xing else time,
        duration=None if is_xing else duration,
    )
    builder.add(
        frame,
        "cabecalho",
        "Cabeçalho do quadro",
        "u32be",
        [[offset, 4]],
        value=f"MPEG {header['version']} camada {header['layer']}",
        display=f"MPEG {header['version']}, camada {header['layer']}, {num(header['samplerate'])} Hz, {header['bitrate']} kbps, {header['channel']}",
        category="codec",
        spec_ref=SPEC_FRAME,
        help="Sincronismo de 11 bits, versão, camada, taxa de bits, frequência, preenchimento e modo de canal.",
        bits={
            "offset": 0,
            "length": 32,
            "groups": [
                {"bits": 11, "label": "sincronismo", "value": 0x7FF},
                {"bits": 2, "label": f"versão {header['version']}", "value": header["version"]},
                {"bits": 2, "label": f"camada {header['layer']}", "value": header["layer"]},
                {"bits": 1, "label": "sem CRC" if not header["protection"] else "com CRC", "value": int(header["protection"])},
                {"bits": 4, "label": f"{header['bitrate']} kbps", "value": header["bitrate"]},
                {"bits": 2, "label": f"{num(header['samplerate'])} Hz", "value": header["samplerate"]},
                {"bits": 1, "label": f"preenchimento {header['padding']}", "value": header["padding"]},
                {"bits": 1, "label": "privado", "value": 0},
                {"bits": 2, "label": header["channel"], "value": header["channel"]},
                {"bits": 6, "label": "extensão e ênfase", "value": header.get("mode_extension", 0)},
            ],
        },
        time=None if is_xing else time,
        duration=None if is_xing else duration,
    )
    body = 4
    if header["protection"]:
        builder.add(frame, "crc", "CRC", "u16be", [[offset + 4, 2]], category="crc", spec_ref=SPEC_FRAME, help="CRC-16 do cabeçalho e da informação lateral.")
        body = 6
    if header["size"] > body:
        builder.add(
            frame,
            "xing" if is_xing else "audio",
            "Cabeçalho Xing/Info" if is_xing else "Áudio comprimido",
            "bytes",
            [[offset + body, header["size"] - body]],
            display=f"{num(header['size'] - body)} bytes",
            status="field" if is_xing else "opaque",
            category="header" if is_xing else "payload",
            spec_ref=SPEC_FRAME,
            help="Total de quadros e bytes declarado pelo codificador." if is_xing else "Conteúdo conhecido, não decodificado aqui.",
        )
