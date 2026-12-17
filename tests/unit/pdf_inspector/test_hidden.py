"""Conteúdo oculto por página."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from PIL import Image

from forensics.pdf.inspector.hidden import (
    analyze_page_hidden,
    parse_visible_ords,
    render_hidden_overlay_png,
    render_hidden_reconstruct_png,
)
from forensics.pdf.inspector.materialize import export_filename, materialize_to_job


def _pdf_hidden() -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=300, height=400)
        page.insert_text((20, 40), "oculto", render_mode=3)
        page.insert_text((20, 80), "alpha", fill_opacity=0)
        page.insert_text((20, 140), "visivel")
        page.insert_text((20, 180), "branco", color=(1, 1, 1))
        return doc.tobytes()
    finally:
        doc.close()


def test_detects_invisible_and_transparent_not_visible():
    data = _pdf_hidden()
    out = analyze_page_hidden(data, 0)
    samples = {it.get("sample") for it in out["items"]}
    mechs = {m for it in out["items"] for m in (it.get("mechanisms") or [])}
    assert "oculto" in samples
    assert "alpha" in samples
    assert "visivel" not in samples
    assert "invisivel_tr3" in mechs
    assert "transparente" in mechs
    assert "disclaimer" in out
    assert out["page"] == 1


def test_white_on_white_flagged():
    data = _pdf_hidden()
    out = analyze_page_hidden(data, 0)
    white = [it for it in out["items"] if it.get("sample") == "branco"]
    assert white
    assert "cor_fundo" in (white[0].get("mechanisms") or [])


def _ink(im: Image.Image, box: tuple[int, int, int, int]) -> int:
    crop = im.crop(box)
    n = 0
    pix = crop.load()
    w, h = crop.size
    for y in range(h):
        for x in range(w):
            px = pix[x, y]
            if px[0] > 140 and px[1] < 170 and px[2] > 80:
                n += 1
    return n


def test_reconstruct_keeps_spaces_and_sits_on_region():
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=400, height=300)
        page.insert_text((40, 80), "ola mundo oculto", fontsize=14, render_mode=3)
        data = doc.tobytes()
    finally:
        doc.close()

    analysis = analyze_page_hidden(data, 0)
    item = analysis["items"][0]
    assert item["sample"] == "ola mundo oculto"
    glyphs = item.get("glyphs") or []
    assert any(g.get("ch") == " " for g in glyphs)

    rec, _ = render_hidden_reconstruct_png(data, 0, analysis=analysis)
    im = Image.open(io.BytesIO(rec)).convert("RGB")
    x0, y0, x1, y1 = [int(v) for v in item["bbox_px"]]
    inside = _ink(im, (x0, y0, x1, y1))
    assert inside > 20
    above_top = max(16, y0 - 12)
    above = _ink(im, (x0, above_top, x1, y0))
    assert above < inside * 0.25

    space = next(g for g in glyphs if g.get("ch") == " ")
    sx0, sy0, sx1, sy1 = [int(v) for v in space["bbox_px"]]
    gap = max(1, (sx1 - sx0) * (sy1 - sy0))
    assert _ink(im, (sx0, sy0, sx1, sy1)) < gap * 0.2


def _png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color).save(buf, format="PNG")
    return buf.getvalue()


def test_shared_resource_painted_elsewhere_not_hidden():
    doc = pymupdf.open()
    try:
        doc.new_page(width=200, height=200)
        doc.new_page(width=200, height=200)
        page1_xref = doc[0].xref
        xref = doc[1].insert_image(doc[1].rect, stream=_png_bytes((200, 30, 30)))
        # Replica o XObject nos recursos da página 1, sem pintá-lo nela.
        doc.xref_set_key(
            page1_xref,
            "Resources",
            f"<< /XObject << /ImShared {xref} 0 R >> >>",
        )
        data = doc.tobytes()
    finally:
        doc.close()

    page1_hidden = analyze_page_hidden(data, 0)
    assert all(it.get("xref") != xref for it in page1_hidden["items"])
    page2_hidden = analyze_page_hidden(data, 1)
    assert all(it.get("xref") != xref for it in page2_hidden["items"])


def test_unused_resource_image_still_flagged():
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=200, height=200)
        xref = page.insert_image(page.rect, stream=_png_bytes((20, 80, 180)))
        contents = page.get_contents()
        assert contents
        # Mantém o recurso e remove a pintura da página.
        doc.update_stream(contents[0], b"q Q\n")
        data = doc.tobytes()
    finally:
        doc.close()

    out = analyze_page_hidden(data, 0)
    flagged = [it for it in out["items"] if it.get("xref") == xref]
    assert flagged
    assert "imagem_nao_pintada" in (flagged[0].get("mechanisms") or [])


def test_overlay_and_reconstruct_png():
    data = _pdf_hidden()
    analysis = analyze_page_hidden(data, 0)
    png, _ = render_hidden_overlay_png(data, 0, analysis=analysis)
    rec, _ = render_hidden_reconstruct_png(data, 0, analysis=analysis)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert rec[:8] == b"\x89PNG\r\n\x1a\n"
    assert png != rec


def test_parse_visible_ords():
    assert parse_visible_ords(None) is None
    assert parse_visible_ords("") == set()
    assert parse_visible_ords("1,3") == {1, 3}


def test_materialize_hidden_kinds(tmp_path: Path):
    pdf_bytes = _pdf_hidden()

    class Doc:
        def __init__(self, blob: bytes):
            self.data = blob
            self.password = ""

    doc = Doc(pdf_bytes)
    assert export_filename("hidden_json", page_index=0) == "exports/oculto-p1.json"
    assert (
        export_filename("hidden_overlay_png", page_index=0)
        == "exports/oculto-p1-overlay.png"
    )
    assert (
        export_filename("hidden_reconstruct_png", page_index=0)
        == "exports/oculto-p1-reconstrucao.png"
    )
    out_json = materialize_to_job(
        tmp_path, kind="hidden_json", doc=doc, page_index=0
    )
    out_png = materialize_to_job(
        tmp_path, kind="hidden_overlay_png", doc=doc, page_index=0
    )
    assert (tmp_path / out_json["artifact_filename"]).is_file()
    assert (tmp_path / out_png["artifact_filename"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
