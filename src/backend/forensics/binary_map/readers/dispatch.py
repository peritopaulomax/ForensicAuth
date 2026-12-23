"""Escolhe o leitor a partir da identificação."""

from __future__ import annotations

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.identify import identify
from forensics.binary_map.readers import (
    asf,
    audio_frames,
    bitmap,
    gif,
    isobmff,
    jpeg,
    jpeg2000,
    matroska,
    mp3,
    mpegts,
    nal,
    ogg_opus,
    pdf,
    riff,
    simple,
    textual,
    tiff,
    ziparchive,
)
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
        bitmap.read_png(src, builder)
    elif fmt == "tiff":
        tiff.read_tiff(src, builder)
    elif fmt == "bmp":
        bitmap.read_bmp(src, builder)
    elif fmt == "aac":
        audio_frames.read_aac(src, builder)
    elif fmt == "mpegts":
        mpegts.read_mpegts(src, builder)
    elif fmt == "jp2":
        jpeg2000.read_jpeg2000(src, builder)
    elif fmt == "jbig2":
        simple.read_jbig2(src, builder)
    elif fmt == "pdf":
        pdf.read_pdf(src, builder)
    elif fmt in ("wav", "avi", "riff"):
        riff.read_riff(src, builder, fmt)
    elif fmt == "zip":
        ziparchive.read_zip(src, builder)
    elif fmt == "gif":
        gif.read_gif(src, builder)
    elif fmt == "flac":
        audio_frames.read_flac(src, builder)
    elif fmt == "amr":
        audio_frames.read_amr(src, builder)
    elif fmt == "matroska":
        matroska.read_matroska(src, builder)
    elif fmt == "asf":
        asf.read_asf(src, builder)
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
