"""Leitor Ogg/Opus com faixas por página e pacote."""

from __future__ import annotations

import struct

from forensics.audio.opus_parser import ogg_crc
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource


def read_ogg_opus(src: ByteSource, builder: MapBuilder) -> None:
    root = builder.add(None, "ogg", "Ogg/Opus", "container", [[0, src.size]], status="opaque", spec_ref="RFC 3533", paint=False)
    offset = 0
    page_index = 0
    pending: list[list[int]] = []
    pending_start_page = None
    packets_for_time: list[tuple[int, float]] = []
    granule_base = 0
    while offset < src.size:
        head = src.read(offset, 27)
        if len(head) < 27 or head[:4] != b"OggS":
            builder.coverage.paint(offset, src.size - offset, "unknown")
            builder.finding(
                "GEN_TRAILING" if page_index else "GEN_UNKNOWN",
                "high",
                f"{src.size - offset} bytes não formam página Ogg a partir de {offset}",
                [[offset, src.size - offset]],
                causes=["dados anexados", "arquivo truncado", "outro formato"],
            )
            break
        nseg = head[26]
        segtab = src.read(offset + 27, nseg)
        if len(segtab) < nseg:
            builder.coverage.paint(offset, src.size - offset, "invalid")
            builder.finding("GEN_SIZE", "high", "Tabela de segmentos Ogg truncada", [[offset, src.size - offset]])
            break
        body_len = sum(segtab)
        page_size = 27 + nseg + body_len
        if offset + page_size > src.size:
            builder.coverage.paint(offset, src.size - offset, "invalid")
            builder.finding("GEN_SIZE", "high", "Página Ogg declara tamanho maior que o arquivo", [[offset, src.size - offset]])
            break
        page = src.read(offset, page_size)
        stored_crc = struct.unpack_from("<I", page, 22)[0]
        check = bytearray(page)
        check[22:26] = b"\x00\x00\x00\x00"
        computed = ogg_crc(bytes(check))
        granule = struct.unpack_from("<Q", page, 6)[0]
        serial = struct.unpack_from("<I", page, 14)[0]
        seq = struct.unpack_from("<I", page, 18)[0]
        status = "field" if stored_crc == computed else "invalid"
        page_id = builder.add(
            root,
            f"page_{page_index}",
            f"Página {page_index}",
            "ogg_page",
            [[offset, page_size]],
            value=seq,
            display=f"sequência {seq}, serial {serial}",
            status=status,
            spec_ref="RFC 3533 §6",
            paint=False,
        )
        builder.add(page_id, "capture", "Captura", "bytes", [[offset, 4]], value="OggS", spec_ref="RFC 3533")
        builder.add(page_id, "crc", "CRC", "u32le", [[offset + 22, 4]], value=stored_crc, status=status, spec_ref="RFC 3533")
        builder.add(page_id, "segments", "Segmentos", "bytes", [[offset + 27, nseg]], value=nseg, spec_ref="RFC 3533")
        if stored_crc != computed:
            builder.finding("GEN_CHECKSUM", "high", f"CRC da página {page_index} não confere", [[offset + 22, 4]])
        body_off = offset + 27 + nseg
        cursor = body_off
        packet_index = 0
        for seg in segtab:
            if seg:
                pending.append([cursor, seg])
            cursor += seg
            if seg < 255:
                packet_ranges = pending or [[cursor, 0]]
                _emit_packet(src, builder, page_id, packet_index, packet_ranges, page_index, pending_start_page)
                if packet_ranges and packet_ranges[0][1]:
                    packets_for_time.append((packet_ranges[0][0], 0.0))
                pending = []
                pending_start_page = None
                packet_index += 1
            elif pending_start_page is None:
                pending_start_page = page_index
        if granule != 0xFFFFFFFFFFFFFFFF and granule >= granule_base:
            seconds = granule / 48000.0
            builder.mark_time(offset, seconds, "página Ogg; granule em amostras de 48 kHz")
            granule_base = granule
        # corpo ainda não pintado pelos pacotes fica opaco
        builder.coverage.paint(body_off, body_len, "opaque")
        offset += page_size
        page_index += 1
    if pending:
        builder.finding("GEN_SIZE", "medium", "Pacote Ogg termina sem fechar o último segmento", pending)


def _emit_packet(src, builder, page_id, packet_index, ranges, page_index, start_page) -> None:
    raw = b"".join(src.read(off, length) for off, length in ranges if length)
    label = f"Pacote {packet_index}"
    if start_page is not None and start_page != page_index:
        label += f" (páginas {start_page}–{page_index})"
    pkt_id = builder.add(
        page_id,
        f"packet_{packet_index}",
        label,
        "ogg_packet",
        ranges,
        status="opaque",
        spec_ref="RFC 3533 §3",
        paint=False,
    )
    if raw.startswith(b"OpusHead") and len(raw) >= 19:
        head_id = builder.add(pkt_id, "opus_head", "OpusHead", "struct", ranges, spec_ref="RFC 7845 §5.1", paint=False)
        base = ranges[0][0]
        # Campos só são contíguos quando o pacote não atravessa páginas.
        if len(ranges) == 1:
            builder.add(head_id, "magic", "Assinatura", "bytes", [[base, 8]], value="OpusHead", spec_ref="RFC 7845 §5.1")
            builder.add(head_id, "version", "Versão", "u8", [[base + 8, 1]], value=raw[8], spec_ref="RFC 7845 §5.1")
            builder.add(head_id, "channels", "Canais", "u8", [[base + 9, 1]], value=raw[9], spec_ref="RFC 7845 §5.1")
            pre = struct.unpack_from("<H", raw, 10)[0]
            builder.add(
                head_id,
                "pre_skip",
                "Pre-skip",
                "u16le",
                [[base + 10, 2]],
                value=pre,
                display=f"{pre} amostras",
                spec_ref="RFC 7845 §5.1",
            )
            rate = struct.unpack_from("<I", raw, 12)[0]
            builder.add(head_id, "input_sample_rate", "Taxa de entrada", "u32le", [[base + 12, 4]], value=rate, spec_ref="RFC 7845 §5.1")
    elif raw.startswith(b"OpusTags"):
        builder.add(pkt_id, "opus_tags", "OpusTags", "struct", ranges, spec_ref="RFC 7845 §5.2", paint=False)
    elif raw:
        toc = raw[0]
        builder.add(
            pkt_id,
            "toc",
            "TOC",
            "u8",
            ranges[:1],
            value=toc,
            display=f"config {(toc >> 3) & 0x1F}, estéreo {(toc >> 2) & 1}, quadros {toc & 0x03}",
            bits={"offset": 0, "length": 8},
            spec_ref="RFC 6716 §3.1",
            paint=False,
        )
        builder.coverage.paint(ranges[0][0], ranges[0][1], "opaque")
