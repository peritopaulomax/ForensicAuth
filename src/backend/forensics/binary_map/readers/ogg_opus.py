"""Leitor Ogg/Opus: páginas, cabeçalhos, pacotes, lacunas e repetições.

A varredura e a ressincronização são as do parser da spec 16
(`OggOpusAnalyzer`). Aqui só se monta a árvore exibida no painel.
"""

from __future__ import annotations

import struct

from forensics.audio.opus_parser import OggOpusAnalyzer, opus_packet_samples
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.fmt import clock, dec, hex_upper, num
from forensics.binary_map.patterns import structural_repeat, unit_key
from forensics.binary_map.source import ByteSource

SPEC_PAGE = "RFC 3533, seção 6"
SPEC_PACKET = "RFC 3533, seção 5"
SPEC_HEAD = "RFC 7845, seção 5.1"
SPEC_TAGS = "RFC 7845, seção 5.2"
SPEC_TOC = "RFC 6716, seção 3.1"

BANDWIDTHS = ("Narrowband", "Mediumband", "Wideband", "Super-wideband", "Fullband")


def toc_info(byte: int) -> dict:
    config = byte >> 3
    if config < 12:
        mode, band, ms = "SILK", config >> 2, (10, 20, 40, 60)[config & 3]
    elif config < 16:
        mode, band, ms = "Híbrido", 3 + ((config - 12) >> 1), (10, 20)[config & 1]
    else:
        mode, band, ms = "CELT", (0, 2, 3, 4)[(config - 16) >> 2], (2.5, 5, 10, 20)[config & 3]
    return {
        "config": config,
        "mode": mode,
        "bandwidth": BANDWIDTHS[band],
        "frame_ms": ms,
        "stereo": (byte >> 2) & 1,
        "code": byte & 3,
    }


class _Logical:
    """Pacote lógico espalhado em trechos do arquivo."""

    def __init__(self, src: ByteSource, ranges: list[list[int]]):
        self.ranges = ranges
        self.size = sum(length for _, length in ranges)
        self._src = src
        self._cache: bytes | None = None

    def data(self) -> bytes:
        if self._cache is None:
            self._cache = b"".join(self._src.read(off, length) for off, length in self.ranges)
        return self._cache

    def span(self, start: int, length: int) -> list[list[int]]:
        out: list[list[int]] = []
        pos = 0
        end = start + length
        for off, size in self.ranges:
            lo = max(start, pos)
            hi = min(end, pos + size)
            if hi > lo:
                out.append([off + lo - pos, hi - lo])
            pos += size
            if pos >= end:
                break
        return out


def read_ogg_opus(src: ByteSource, builder: MapBuilder) -> None:
    analyzer = OggOpusAnalyzer(str(src.path))
    analyzer.parse_all_pages()
    root = builder.add(
        None,
        "arquivo",
        "Arquivo",
        "container",
        [[0, src.size]],
        display=f"{num(src.size)} bytes",
        status="opaque",
        category="page",
        spec_ref="RFC 3533",
        paint=False,
    )
    state = {
        "time": 0.0,
        "pending": [],
        "audio": [],
        "head": None,
        "vendor": None,
        "header_packets": 0,
    }
    gaps = [region for region in analyzer.regions if region["status"] != "recognized"]
    events: list[tuple[int, str, object]] = [(page.offset, "page", page) for page in analyzer.pages]
    events += [(gap["start"], "gap", gap) for gap in gaps]
    events.sort(key=lambda item: item[0])
    page_nodes: dict[int, int] = {}
    prev_seq: int | None = None
    prev_serial: int | None = None
    for _, kind, item in events:
        if kind == "gap":
            _emit_gap(builder, root, item, has_pages=bool(analyzer.pages))
            continue
        page = item
        page_id = _emit_page(src, builder, root, page, state)
        page_nodes[page.offset] = page_id
        if prev_seq is not None and page.serial_number == prev_serial and page.page_sequence != prev_seq + 1:
            builder.finding(
                "OGG_SEQ",
                "high",
                f"Numeração salta de {prev_seq} para {page.page_sequence}",
                [[page.offset + 18, 4]],
                causes=["página perdida", "junção de arquivos"],
                node_id=page_id,
                data={"anterior": prev_seq, "atual": page.page_sequence},
            )
        prev_seq = page.page_sequence
        prev_serial = page.serial_number
    if state["pending"]:
        builder.finding(
            "OGG_TRUNCATED",
            "medium",
            "Pacote termina sem fechar o último segmento",
            state["pending"],
            causes=["arquivo truncado", "gravação interrompida"],
        )
    _structure_findings(analyzer, builder, page_nodes)
    _repeat_findings(builder, state["audio"])
    head = state["head"] or {}
    granule_duration = None
    last = next((p.granule_position for p in reversed(analyzer.pages) if p.granule_position not in (0, -1)), None)
    if last is not None:
        granule_duration = round(max(0, last - (head.get("pre_skip") or 0)) / 48000.0, 6)
    builder.summary = {
        "duration_granule_s": granule_duration,
        "format_label": "Ogg/Opus",
        "pages": len(analyzer.pages),
        "audio_units": len(state["audio"]),
        "unit_label": "pacotes de áudio",
        "duration_s": round(state["time"], 6),
        "vendor": state["vendor"],
        "channels": head.get("channels"),
        "input_rate": head.get("rate"),
        "pre_skip": head.get("pre_skip"),
        "crc_errors": sum(1 for page in analyzer.pages if not page.crc_ok),
        "repeats": sum(1 for item in builder.findings if item["code"] == "OPUS_REPEAT"),
        "periodic": sum(1 for item in builder.findings if item["code"] == "OPUS_PERIODIC"),
        "repeat_limit_reached": any(item["code"] == "OPUS_REPEAT_LIMIT" for item in builder.findings),
    }


def _emit_gap(builder: MapBuilder, root: int, gap: dict, *, has_pages: bool) -> None:
    start, length = gap["start"], gap["length"]
    kind = gap["kind"]
    if kind == "truncated":
        node = builder.add(
            root,
            "pagina_incompleta",
            "Página incompleta",
            "bytes",
            [[start, length]],
            display=f"{num(length)} bytes",
            status="invalid",
            category="invalid",
            help="Começa como página Ogg, mas o arquivo termina antes do fim declarado.",
        )
        builder.finding(
            "OGG_TRUNCATED",
            "medium",
            f"Página incompleta: {num(length)} bytes até o fim do arquivo",
            [[start, length]],
            causes=["arquivo truncado", "gravação interrompida"],
            node_id=node,
        )
        return
    trailing = kind == "trailing"
    leading = not has_pages or start == 0
    if trailing:
        label, code = "Bytes após a última página", "OGG_TRAILING"
        message = f"{num(length)} bytes não reconhecidos após a última página Ogg"
        causes = ["dados anexados", "cópia de setor", "formato proprietário"]
    elif leading:
        label, code = "Bytes antes da primeira página", "OGG_GAP"
        message = f"{num(length)} bytes não reconhecidos antes da primeira página Ogg"
        causes = ["cabeçalho de outro formato", "cópia de setor", "inserção"]
    else:
        label, code = "Lacuna entre páginas", "OGG_GAP"
        message = f"{num(length)} bytes não reconhecidos entre duas páginas"
        causes = ["falha de gravação", "perda na transferência", "inserção"]
    node = builder.add(
        root,
        "lacuna" if not trailing else "bytes_finais",
        label,
        "bytes",
        [[start, length]],
        display=f"{num(length)} bytes",
        status="unknown",
        category="unknown",
        help="Nenhuma estrutura do formato explica estes bytes.",
    )
    builder.finding(code, "high", message, [[start, length]], causes=causes, node_id=node)


def _emit_page(src: ByteSource, builder: MapBuilder, root: int, page, state: dict) -> int:
    off = page.offset
    nseg = len(page.segments)
    size = page.total_size
    page_id = builder.add(
        root,
        f"pagina_{page.page_sequence}",
        f"Página {page.page_sequence}",
        "ogg_page",
        [[off, size]],
        value=page.page_sequence,
        status="opaque",
        category="page",
        spec_ref=SPEC_PAGE,
        paint=False,
    )
    head_id = builder.add(
        page_id,
        "cabecalho",
        "Cabeçalho da página",
        "struct",
        [[off, 27 + nseg]],
        category="page",
        spec_ref=SPEC_PAGE,
        paint=False,
    )

    def field(name, label, rel, length, value, display, help_text, category="page", **extra):
        return builder.add(
            head_id,
            name,
            label,
            extra.pop("type_name", "u8"),
            [[off + rel, length]],
            value=value,
            display=display,
            category=category,
            spec_ref=SPEC_PAGE,
            help=help_text,
            **extra,
        )

    field("captura", "Captura", 0, 4, "OggS", "OggS", "Marca que inicia toda página Ogg.", type_name="bytes")
    field("versao", "Versão", 4, 1, page.version, str(page.version), "Sempre 0 na norma.")
    flags = [
        text
        for bit, text in ((1, "continuação"), (2, "início do fluxo"), (4, "fim do fluxo"))
        if page.header_type & bit
    ]
    field("tipo", "Tipo", 5, 1, page.header_type, ", ".join(flags) or "normal", "Indica início, fim ou continuação do fluxo.")
    granule = page.granule_position
    granule_text = str(granule) + (f" ({clock(granule / 48000)})" if granule > 0 else "")
    field(
        "granule",
        "Granule",
        6,
        8,
        granule,
        granule_text,
        "Total de amostras de 48 kHz até o fim desta página.",
        type_name="i64le",
    )
    field(
        "serial",
        "Serial",
        14,
        4,
        page.serial_number,
        "0x" + hex_upper(page.serial_number),
        "Identifica o fluxo lógico.",
        type_name="u32le",
    )
    field("sequencia", "Sequência", 18, 4, page.page_sequence, str(page.page_sequence), "Número da página no fluxo.", type_name="u32le")
    if page.crc_ok:
        crc_id = field(
            "crc",
            "CRC",
            22,
            4,
            page.checksum,
            f"0x{hex_upper(page.checksum)} confere",
            "Calculado igual ao gravado. CRC correto não prova autenticidade.",
            category="crc",
            type_name="u32le",
        )
    else:
        crc_id = field(
            "crc",
            "CRC",
            22,
            4,
            page.checksum,
            f"0x{hex_upper(page.checksum)} não confere",
            f"Calculado: 0x{hex_upper(page.crc_computed)}. Algum byte desta página mudou depois da gravação do CRC.",
            category="invalid",
            status="invalid",
            type_name="u32le",
        )
        builder.finding(
            "OGG_CRC",
            "high",
            f"CRC da página {page.page_sequence} não confere: gravado 0x{hex_upper(page.checksum)}, "
            f"calculado 0x{hex_upper(page.crc_computed)}",
            [[off + 22, 4]],
            causes=["erro de cópia", "mídia defeituosa", "edição de byte"],
            node_id=crc_id,
            data={
                "pagina": page.page_sequence,
                "gravado": "0x" + hex_upper(page.checksum),
                "calculado": "0x" + hex_upper(page.crc_computed),
            },
        )
    field("segmentos", "Segmentos", 26, 1, nseg, str(nseg), "Quantidade de entradas na tabela a seguir.")
    if nseg:
        field(
            "tabela_segmentos",
            "Tabela de segmentos",
            27,
            nseg,
            nseg,
            f"{nseg} tamanhos",
            "Tamanhos que, somados, delimitam cada pacote.",
            category="segment",
            type_name="bytes",
        )
    body = off + 27 + nseg
    body_len = size - 27 - nseg
    builder.coverage.paint(body, body_len, "opaque")
    cursor = body
    packets = 0
    pending: list[list[int]] = state["pending"]
    for seg in page.segments:
        if seg:
            if pending and pending[-1][0] + pending[-1][1] == cursor:
                pending[-1][1] += seg
            else:
                pending.append([cursor, seg])
        cursor += seg
        if seg < 255:
            ranges = pending
            state["pending"] = pending = []
            if ranges:
                _emit_packet(src, builder, page_id, ranges, state)
                packets += 1
    builder.update(
        page_id,
        display=("nenhum pacote" if packets == 0 else "1 pacote" if packets == 1 else f"{packets} pacotes"),
    )
    return page_id


def _emit_packet(src: ByteSource, builder: MapBuilder, page_id: int, ranges: list[list[int]], state: dict) -> None:
    pkt = _Logical(src, ranges)
    if pkt.size >= 8:
        magic = src.read(ranges[0][0], min(8, ranges[0][1]))
        if len(magic) < 8:
            magic = pkt.data()[:8]
    else:
        magic = pkt.data()[:8]
    if magic == b"OpusHead" and state["header_packets"] == 0:
        state["header_packets"] += 1
        _emit_head(builder, page_id, pkt, state)
        return
    if magic == b"OpusTags" and state["header_packets"] == 1:
        state["header_packets"] += 1
        _emit_tags(builder, page_id, pkt, state)
        return
    raw = pkt.data()
    toc = toc_info(raw[0])
    samples = opus_packet_samples(raw)
    duration = samples / 48000.0
    index = len(state["audio"])
    start = state["time"]
    category = "payload"
    pkt_id = builder.add(
        page_id,
        f"pacote_{index}",
        f"Pacote {index}",
        "ogg_packet",
        ranges,
        value=index,
        display=f"{clock(start)} · {toc['mode']}",
        status="opaque",
        category=category,
        spec_ref=SPEC_PACKET,
        paint=False,
        time=start,
        duration=duration,
    )
    ms = dec(toc["frame_ms"], 1)
    builder.add(
        pkt_id,
        "toc",
        "TOC",
        "u8",
        pkt.span(0, 1),
        value=raw[0],
        display=f"{toc['mode']}, {toc['bandwidth']}, {ms} ms",
        category="codec",
        spec_ref=SPEC_TOC,
        help="Primeiro byte do pacote. Diz modo, largura de banda, duração, canais e quantidade de quadros.",
        bits={
            "offset": 0,
            "length": 8,
            "groups": [
                {"bits": 5, "label": f"configuração {toc['config']}", "value": toc["config"]},
                {"bits": 1, "label": "estéreo" if toc["stereo"] else "mono", "value": toc["stereo"]},
                {"bits": 2, "label": f"quadros {toc['code']}", "value": toc["code"]},
            ],
        },
        time=start,
        duration=duration,
    )
    if pkt.size > 1:
        for off, length in pkt.span(1, pkt.size - 1):
            builder.add(
                pkt_id,
                "audio",
                "Áudio comprimido",
                "bytes",
                [[off, length]],
                display=f"{num(length)} bytes",
                status="opaque",
                category="payload",
                help="Conteúdo conhecido, não decodificado aqui.",
            )
    state["audio"].append(
        {
            "index": index,
            "offset": ranges[0][0],
            "end": ranges[-1][0] + ranges[-1][1],
            "size": pkt.size,
            "time": start,
            "duration": duration,
            "node_id": pkt_id,
            **unit_key(raw),
        }
    )
    builder.add_unit(ranges[0][0], pkt.size, start, duration, pkt_id, "pacote")
    state["time"] = start + duration
    pkt._cache = None


def _emit_head(builder: MapBuilder, page_id: int, pkt: _Logical, state: dict) -> None:
    raw = pkt.data()
    head_id = builder.add(
        page_id,
        "opus_head",
        "OpusHead",
        "struct",
        pkt.ranges,
        category="header",
        spec_ref=SPEC_HEAD,
        paint=False,
    )

    def field(name, label, rel, length, value, display, help_text, type_name="u8"):
        if rel + length > len(raw):
            return
        builder.add(
            head_id,
            name,
            label,
            type_name,
            pkt.span(rel, length),
            value=value,
            display=display,
            category="header",
            spec_ref=SPEC_HEAD,
            help=help_text,
        )

    if len(raw) < 19:
        builder.finding(
            "OPUS_HEAD_SHORT",
            "high",
            f"OpusHead com {len(raw)} bytes; a norma exige ao menos 19",
            pkt.ranges,
            node_id=head_id,
        )
    field("assinatura", "Assinatura", 0, 8, "OpusHead", "OpusHead", "Identifica o cabeçalho Opus.", "bytes")
    if len(raw) >= 19:
        pre = struct.unpack_from("<H", raw, 10)[0]
        rate = struct.unpack_from("<I", raw, 12)[0]
        gain = struct.unpack_from("<h", raw, 16)[0]
        field("version", "Versão", 8, 1, raw[8], str(raw[8]), "Versão do cabeçalho; a norma define 1.")
        field("channels", "Canais", 9, 1, raw[9], str(raw[9]), "1 é mono, 2 é estéreo.")
        field(
            "pre_skip",
            "Pre-skip",
            10,
            2,
            pre,
            f"{pre} amostras ({dec(pre / 48, 2)} ms)",
            "Amostras de 48 kHz descartadas no início da reprodução.",
            "u16le",
        )
        field("input_sample_rate", "Taxa de entrada", 12, 4, rate, f"{num(rate)} Hz", "Taxa do áudio original. É informativa.", "u32le")
        field("output_gain", "Ganho", 16, 2, gain, f"{dec(gain / 256, 2)} dB", "Ponto fixo 8.8.", "i16le")
        field("mapping", "Mapeamento", 18, 1, raw[18], str(raw[18]), "Família de mapeamento de canais.")
        if len(raw) > 19:
            for off, length in pkt.span(19, len(raw) - 19):
                builder.add(
                    head_id,
                    "tabela_canais",
                    "Tabela de canais",
                    "bytes",
                    [[off, length]],
                    display=f"{length} bytes",
                    category="header",
                    spec_ref=SPEC_HEAD,
                    help="Mapeamento de canais para famílias diferentes de 0.",
                )
        state["head"] = {"channels": raw[9], "rate": rate, "pre_skip": pre}


def _emit_tags(builder: MapBuilder, page_id: int, pkt: _Logical, state: dict) -> None:
    raw = pkt.data()
    tags_id = builder.add(
        page_id,
        "opus_tags",
        "OpusTags",
        "struct",
        pkt.ranges,
        category="metadata",
        spec_ref=SPEC_TAGS,
        paint=False,
    )

    def field(name, label, rel, length, value, display, help_text="", type_name="u32le"):
        builder.add(
            tags_id,
            name,
            label,
            type_name,
            pkt.span(rel, length),
            value=value,
            display=display,
            category="metadata",
            spec_ref=SPEC_TAGS,
            help=help_text,
        )

    field("assinatura", "Assinatura", 0, 8, "OpusTags", "OpusTags", "Identifica o bloco de comentários.", "bytes")
    pos = 8
    if pos + 4 > len(raw):
        return
    vlen = struct.unpack_from("<I", raw, pos)[0]
    field("vendor_length", "Tamanho do vendor", pos, 4, vlen, str(vlen))
    pos += 4
    if pos + vlen > len(raw):
        builder.finding("OPUS_TAGS_SHORT", "medium", "Vendor do OpusTags ultrapassa o pacote", pkt.span(pos - 4, 4), node_id=tags_id)
        return
    vendor = raw[pos:pos + vlen].decode("utf-8", errors="replace")
    state["vendor"] = vendor
    field(
        "vendor",
        "Vendor",
        pos,
        vlen,
        vendor,
        vendor,
        "Biblioteca que codificou o arquivo. Pode ser alterado por qualquer programa.",
        "string",
    )
    pos += vlen
    if pos + 4 > len(raw):
        return
    count = struct.unpack_from("<I", raw, pos)[0]
    field("comment_count", "Quantidade de comentários", pos, 4, count, str(count))
    pos += 4
    for i in range(min(count, 10000)):
        if pos + 4 > len(raw):
            break
        clen = struct.unpack_from("<I", raw, pos)[0]
        field(f"comment_length_{i + 1}", f"Tamanho do comentário {i + 1}", pos, 4, clen, str(clen))
        pos += 4
        if pos + clen > len(raw):
            builder.finding("OPUS_TAGS_SHORT", "medium", f"Comentário {i + 1} ultrapassa o pacote", pkt.span(pos - 4, 4), node_id=tags_id)
            return
        text = raw[pos:pos + clen].decode("utf-8", errors="replace")
        field(f"comment_{i + 1}", f"Comentário {i + 1}", pos, clen, text, text, "Metadado em texto livre.", "string")
        pos += clen
    if pos < len(raw):
        rest = len(raw) - pos
        field("preenchimento", "Preenchimento", pos, rest, rest, f"{rest} bytes", "Bytes após os comentários.", "bytes")


def _structure_findings(analyzer: OggOpusAnalyzer, builder: MapBuilder, page_nodes: dict[int, int]) -> None:
    """Serial, granule e fim de fluxo, pela validação da spec 16."""
    analyzer.findings_v2 = []
    analyzer.validate_structure()
    for item in analyzer.findings_v2:
        if item["code"] == "OGG_SEQ" or item["severity"] == "info":
            continue
        ranges = item.get("ranges") or []
        node_id = page_nodes.get(ranges[0][0]) if ranges else None
        builder.finding(
            item["code"],
            item["severity"],
            item["message"],
            ranges,
            causes=item.get("possible_causes") or [],
            node_id=node_id,
        )


REPEAT_FILTER_TEXT = "silêncio e pacotes de até 3 bytes excluídos; mínimo de 4 em sequência"


def _repeat_findings(builder: MapBuilder, audio: list[dict]) -> None:
    """Pacotes seguidos idênticos byte a byte. Silêncio (até 3 bytes) fica de fora.

    Cópia isolada para outra posição é "high". Trecho que volta em intervalo regular é
    padrão periódico, informativo: sinal periódico legítimo produz o mesmo efeito.
    """
    found = structural_repeat(audio)
    for rep in found["copies"]:
        first, second = rep["first"], rep["second"]
        others = [
            occ for occ in rep["occurrences"] if occ["offset"] not in (first["offset"], second["offset"])
        ]
        if others:
            moments = ", ".join(clock(occ["time"]) for occ in rep["occurrences"][:6])
            message = f"{rep['count']} pacotes seguidos se repetem em {len(rep['occurrences'])} posições: {moments}"
        else:
            message = f"{rep['count']} pacotes seguidos são idênticos em {clock(first['time'])} e {clock(second['time'])}"
        builder.finding(
            "OPUS_REPEAT",
            "high",
            message,
            [
                [second["offset"], second["end"] - second["offset"]],
                [first["offset"], first["end"] - first["offset"]],
                *[[occ["offset"], occ["end"] - occ["offset"]] for occ in others[:18]],
            ],
            causes=["cópia de trecho sem recodificação", "conteúdo digital repetido. Silêncio já foi excluído"],
            node_id=second["node_id"],
            data={
                "pacotes": rep["count"],
                "primeiro_offset": first["offset"],
                "segundo_offset": second["offset"],
                "primeiro_fim": first["end"],
                "segundo_fim": second["end"],
                "tempos_s": [round(first["time"], 6), round(second["time"], 6)],
                "duracao_s": rep["duration"],
                "ocorrencias": len(rep["occurrences"]),
                "filtro": REPEAT_FILTER_TEXT,
            },
        )
    for pat in found["periodic"]:
        start, end = pat["start"], pat["end"]
        period = f"{pat['period_units']} pacotes"
        if pat["period_s"] is not None:
            period += f" ({pat['period_s']:.2f} s)".replace(".", ",")
        if pat["partial"]:
            message = (
                f"Padrão periódico, trechos parciais: {pat['repetitions']} trechos curtos voltam a cada {period} "
                f"entre {clock(start['time'])} e {clock(end['time'])}, o mesmo período do sinal"
            )
        else:
            message = (
                f"Padrão periódico: trecho de {period} volta {pat['repetitions']} vezes "
                f"entre {clock(start['time'])} e {clock(end['time'])}"
            )
        builder.finding(
            "OPUS_PERIODIC",
            "info",
            message,
            [[start["offset"], end["end"] - start["offset"]]],
            causes=[
                "sinal periódico (tom, bipe, música em laço)",
                "fundo constante codificado de forma idêntica",
                "cópia repetida de trecho",
            ],
            node_id=start["node_id"],
            data={
                "periodo_pacotes": pat["period_units"],
                "periodo_s": pat["period_s"],
                "repeticoes": pat["repetitions"],
                "parcial": pat["partial"],
                "inicio_offset": start["offset"],
                "fim_offset": end["end"],
                "tempos_s": [round(start["time"] or 0, 6), round(end["time"] or 0, 6)],
                "duracao_s": pat["duration"],
                "filtro": REPEAT_FILTER_TEXT,
            },
        )
    if found["limit_reached"]:
        builder.finding(
            "OPUS_REPEAT_LIMIT",
            "info",
            f"A busca de repetições parou no teto ({found['limit']} grupos ou {found['max_runs']} sequências). "
            "Pode haver repetições além das relatadas",
            [],
            causes=["arquivo com muitas repetições", "sinal periódico longo"],
            data={"teto_grupos": found["limit"], "teto_sequencias": found["max_runs"]},
        )
