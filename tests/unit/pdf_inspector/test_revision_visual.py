"""Comparação visual de páginas entre revisões."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from forensics.pdf.inspector.materialize import export_filename, materialize_to_job
from forensics.pdf.inspector.revision_visual import (
    connected_component_bboxes,
    pixel_diff_component_bboxes,
    render_object_overlay_png,
    render_revision_diff_png,
    render_revision_object_overlay_png,
    render_revision_trio_png,
    resolve_object_bboxes_on_page,
    summarize_visual_revision_diff,
)


def _pdf_with_text(text: str) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=200, height=200)
        page.insert_text((40, 100), text, fontsize=16)
        return doc.tobytes()
    finally:
        doc.close()


def test_identical_pages_no_changes():
    data = _pdf_with_text("mesmo")
    out = summarize_visual_revision_diff(data, data)
    assert out["changed_count"] == 0
    assert out["pages_before"] == 1
    assert out["pages_after"] == 1


def test_changed_text_detected():
    before = _pdf_with_text("antes")
    after = _pdf_with_text("depois")
    out = summarize_visual_revision_diff(before, after)
    assert out["changed_count"] == 1
    assert out["changed_pages"][0]["status"] == "changed"
    assert out["changed_pages"][0]["diff_ratio"] > 0


def test_page_only_on_one_side():
    before = _pdf_with_text("só uma")
    after_doc = pymupdf.open()
    try:
        after_doc.new_page(width=200, height=200)
        after_doc.new_page(width=200, height=200)
        after = after_doc.tobytes()
    finally:
        after_doc.close()
    out = summarize_visual_revision_diff(before, after)
    statuses = {p["page"]: p["status"] for p in out["changed_pages"]}
    assert statuses[1] in {"changed", "only_before"} or out["changed_count"] >= 1
    assert any(p["status"] == "only_after" for p in out["changed_pages"])


def test_diff_and_trio_png_bytes():
    before = _pdf_with_text("antes")
    after = _pdf_with_text("depois")
    diff = render_revision_diff_png(before, after, 0)
    trio = render_revision_trio_png(before, after, 0)
    assert diff[:8] == b"\x89PNG\r\n\x1a\n"
    assert trio[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(trio) > len(diff)


def _make_stream_pdf(text: str) -> bytes:
    import io

    import pikepdf

    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(200, 200))
    page.Contents = pikepdf.Stream(
        pdf, f"BT /F1 12 Tf 40 100 Td ({text}) Tj ET".encode()
    )
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def test_object_driven_maps_content_stream_to_page():
    from forensics.pdf.inspector import forensics as fx
    from forensics.pdf.inspector.revision_visual import summarize_object_driven_revision_diff

    before, after = _make_stream_pdf("AAA"), _make_stream_pdf("BBB")
    od = fx.compare(("B", before, ""), ("A", after, ""))
    out = summarize_object_driven_revision_diff(before, after, od)
    assert out["mode"] == "object"
    assert out["changed_count"] >= 1
    assert out["changed_pages"][0]["page"] == 1
    assert out["changed_pages"][0]["changed_objects"]
    assert out["unmapped_objects"] == []
    assert "object_bboxes" in out["changed_pages"][0]
    assert out["changed_pages"][0]["bbox_count"] >= 0
    assert "overlay_legend" in out


def _contents_key(pdf_bytes: bytes) -> str:
    import io

    import pikepdf

    with pikepdf.open(io.BytesIO(pdf_bytes)) as pdf:
        contents = pdf.pages[0].Contents
        streams = contents if isinstance(contents, pikepdf.Array) else [contents]
        for stream in streams:
            if getattr(stream, "is_indirect", False):
                num, gen = stream.objgen
                return f"{num} {gen}"
        raise AssertionError("Página sem /Contents indireto")


def test_resolve_contents_defers_to_pixel_localize():
    data = _make_stream_pdf("hello")
    key = _contents_key(data)
    boxes = resolve_object_bboxes_on_page(data, 0, [key])
    assert boxes
    assert boxes[0]["kind"] in {"contents", "stream"}
    assert boxes[0].get("needs_pixel_localize") is True
    assert boxes[0]["bbox_px"] is None
    png, meta = render_object_overlay_png(data, 0, [key])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert meta[0]["bbox_px"] is None


def _pdf_text_at(text: str, x: float = 40, y: float = 60, w: float = 400, h: float = 400) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=w, height=h)
        page.insert_text((x, y), text, fontsize=14)
        return doc.tobytes()
    finally:
        doc.close()


def test_pixel_blobs_localized_for_text_change():
    before = _pdf_text_at("AAA", 40, 60)
    after = _pdf_text_at("BBB", 40, 60)
    blobs = pixel_diff_component_bboxes(before, after, 0)
    assert blobs, "esperava componentes do Δ pixel na região do texto"
    page_area = 400 * 400
    for bbox in blobs:
        x0, y0, x1, y1 = bbox
        area = (x1 - x0) * (y1 - y0)
        assert area < 0.5 * page_area, f"blob grande demais: {bbox} area={area}"
    key = _contents_key(after)
    png, boxes = render_revision_object_overlay_png(before, after, 0, [key])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pixel_boxes = [b for b in boxes if b.get("source") == "pixel_visual" and b.get("bbox_px")]
    assert pixel_boxes
    assert all(b.get("source") != "typed" or b.get("bbox_px") is None for b in boxes if b.get("kind") in {"contents", "stream"})


def test_metadata_only_no_pixel_blobs():
    import io

    import pikepdf

    from forensics.pdf.inspector import forensics as fx
    from forensics.pdf.inspector.revision_visual import summarize_object_driven_revision_diff

    def with_title(title: str) -> bytes:
        pdf = pikepdf.Pdf.new()
        pdf.add_blank_page(page_size=(200, 200))
        pdf.docinfo["/Title"] = title
        buf = io.BytesIO()
        pdf.save(buf)
        return buf.getvalue()

    before, after = with_title("Antes"), with_title("Depois")
    assert pixel_diff_component_bboxes(before, after, 0) == []
    od = fx.compare(("B", before, ""), ("A", after, ""))
    out = summarize_object_driven_revision_diff(before, after, od)
    assert all((p.get("pixel_bbox_count") or 0) == 0 for p in out["changed_pages"])
    # /Info (ou metadados) tipicamente sem vínculo a página
    if out["changed_count"] == 0:
        assert out["unmapped_objects"] or out["changed_object_count"] >= 0
    else:
        assert out["unmapped_objects"] or all(
            (p.get("pixel_bbox_count") or 0) == 0 for p in out["changed_pages"]
        )


def test_connected_components_skips_full_page_blob():
    import numpy as np

    mask = np.ones((100, 100), dtype=bool)
    assert connected_component_bboxes(mask) == []
    mask2 = np.zeros((100, 100), dtype=bool)
    mask2[10:25, 10:40] = True
    boxes = connected_component_bboxes(mask2)
    assert len(boxes) == 1
    assert boxes[0][2] - boxes[0][0] < 50


def test_materialize_revision_page_kinds(tmp_path: Path, monkeypatch):
    before = _pdf_with_text("A")
    after = _pdf_with_text("B")

    def fake_revision(doc, rev):
        return before if rev == 1 else after

    def fake_compare_revisions(doc, a, b):
        return {"Alterações por objeto": {}}

    monkeypatch.setattr(
        "forensics.pdf.inspector.materialize.fx.revision", fake_revision
    )
    monkeypatch.setattr(
        "forensics.pdf.inspector.materialize.fx.compare_revisions",
        fake_compare_revisions,
    )
    doc = object()
    assert (
        export_filename(
            "revision_page_diff",
            revision_before=1,
            revision_after=2,
            page_index=0,
        )
        == "exports/revisao-1-2-p1-diff.png"
    )
    assert (
        export_filename(
            "revision_page_overlay",
            revision_before=1,
            revision_after=2,
            page_index=0,
        )
        == "exports/revisao-1-2-p1-overlay.png"
    )
    out_diff = materialize_to_job(
        tmp_path,
        kind="revision_page_diff",
        doc=doc,
        revision_before=1,
        revision_after=2,
        page_index=0,
    )
    out_trio = materialize_to_job(
        tmp_path,
        kind="revision_page_trio",
        doc=doc,
        revision_before=1,
        revision_after=2,
        page_index=0,
    )
    out_overlay = materialize_to_job(
        tmp_path,
        kind="revision_page_overlay",
        doc=doc,
        revision_before=1,
        revision_after=2,
        page_index=0,
    )
    assert (tmp_path / out_diff["artifact_filename"]).is_file()
    assert (tmp_path / out_trio["artifact_filename"]).is_file()
    assert (tmp_path / out_overlay["artifact_filename"]).is_file()
    assert (tmp_path / out_diff["artifact_filename"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert (tmp_path / out_overlay["artifact_filename"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
