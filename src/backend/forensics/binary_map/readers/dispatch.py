"""Escolhe o leitor a partir da identificação."""

from __future__ import annotations

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.identify import identify
from forensics.binary_map.readers import isobmff, jpeg, mp3, nal, ogg_opus, pdf, simple, textual
from forensics.binary_map.source import ByteSource


def read_structure(src: ByteSource, filename: str = "") -> tuple[MapBuilder, dict]:
    info = identify(src, filename)
    builder = MapBuilder(src.size)
    fmt = info["format"]
    if info["extension_mismatch"]:
        builder.finding(
            "GEN_EXT_MISMATCH",
            "low",
            f"A extensão {info['extension']} não corresponde ao conteúdo identificado como {fmt}",
            [[0, min(16, src.size)]],
            nature="interpretation",
            causes=["arquivo renomeado", "extensão genérica"],
        )
    if fmt == "ogg_opus":
        ogg_opus.read_ogg_opus(src, builder)
    elif fmt == "mp3":
        mp3.read_mp3(src, builder)
    elif fmt in ("isobmff", "heic"):
        isobmff.read_isobmff(src, builder, heic=fmt == "heic")
        isobmff.apply_unreferenced(builder)
        _scan_mdat_nals(src, builder)
    elif fmt == "jpeg":
        jpeg.read_jpeg(src, builder)
    elif fmt == "png":
        simple.read_png(src, builder)
    elif fmt == "tiff":
        simple.read_tiff(src, builder)
    elif fmt == "bmp":
        simple.read_bmp(src, builder)
    elif fmt == "aac":
        simple.read_aac(src, builder)
    elif fmt == "mpegts":
        simple.read_mpegts(src, builder)
    elif fmt == "jp2":
        simple.read_jp2(src, builder)
    elif fmt == "jbig2":
        simple.read_jbig2(src, builder)
    elif fmt == "pdf":
        pdf.read_pdf(src, builder)
    elif fmt == "zip":
        simple.read_zip(src, builder)
    elif fmt == "xml":
        textual.read_xml(src, builder)
    elif fmt == "json":
        textual.read_json(src, builder)
    else:
        simple.read_unknown(src, builder)
    return builder, info


def _scan_mdat_nals(src: ByteSource, builder: MapBuilder) -> None:
    for node in builder.nodes:
        if node["name"] == "mdat" and node["ranges"]:
            offset, length = node["ranges"][0]
            sample = src.read(offset + 8, min(64, max(0, length - 8)))
            hevc = b"hvc1" in sample or b"hev1" in sample
            nal.scan_annex_b(src, builder, node["id"], offset + 8, max(0, length - 8), hevc=hevc)
            break
