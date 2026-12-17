"""Fluxo de desenho por página (paint_flow)."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from forensics.pdf.inspector.materialize import export_filename, materialize_to_job
from forensics.pdf.inspector.paint_flow import (
    analyze_page_paint_flow,
    build_construction_layers,
    parse_visible_ords,
    render_paint_flow_overlay_png,
)


def _pdf_with_text(text: str) -> bytes:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=300, height=300)
        page.insert_text((40, 80), text, fontsize=14)
        return doc.tobytes()
    finally:
        doc.close()


def test_analyze_paint_flow_default_layers():
    data = _pdf_with_text("CDC VEICULOS")
    out = analyze_page_paint_flow(data, 0)
    assert out["page"] == 1
    assert out["view"] == "layers"
    assert out["run_count"] >= 1
    assert out["layer_count"] == out["run_count"]
    assert out["grouped_run_count"] <= out["raw_run_count"]
    assert out["summary_text"]
    assert "disclaimer" in out
    assert any(r.get("suggested_label") for r in out["runs"])
    assert any(r.get("kind") == "camada" for r in out["runs"])


def test_analyze_raw_view_has_more_or_equal_runs():
    data = _pdf_with_text("AAA BBB")
    layers = analyze_page_paint_flow(data, 0, view="layers")
    grouped = analyze_page_paint_flow(data, 0, view="grouped")
    raw = analyze_page_paint_flow(data, 0, view="raw")
    assert raw["view"] == "raw"
    assert layers["view"] == "layers"
    assert raw["raw_run_count"] >= grouped["grouped_run_count"]
    assert layers["layer_count"] <= raw["raw_run_count"]


def test_construction_layers_merge_by_role():
    raw = [
        {
            "ord": 1,
            "kind": "texto",
            "resource": "TT0",
            "basefont": "ABCDEE+ArialNarrow",
            "font_embedded": True,
            "flags": [],
            "sample": "A",
            "op_count": 1,
            "text_op_count": 1,
            "bbox_pdf": [10, 10, 20, 20],
            "bbox_px": [10, 10, 20, 20],
        },
        {
            "ord": 2,
            "kind": "texto",
            "resource": "C2_0",
            "basefont": "UOATGZ+ArialNarrow",
            "font_embedded": True,
            "flags": [],
            "sample": "x",
            "op_count": 1,
            "text_op_count": 1,
            "bbox_pdf": [30, 10, 40, 20],
            "bbox_px": [30, 10, 40, 20],
        },
        {
            "ord": 3,
            "kind": "touchup",
            "resource": "TT1",
            "basefont": "ABCDEE+ArialNarrow",
            "font_embedded": True,
            "flags": ["TouchUp_TextEdit"],
            "sample": "",
            "op_count": 1,
            "text_op_count": 0,
            "bbox_pdf": None,
            "bbox_px": None,
        },
        {
            "ord": 4,
            "kind": "texto",
            "resource": "F22",
            "basefont": "Helvetica",
            "font_embedded": False,
            "flags": [],
            "sample": "IMPORTANTE",
            "op_count": 1,
            "text_op_count": 1,
            "bbox_pdf": [10, 100, 80, 120],
            "bbox_px": [10, 100, 80, 120],
        },
        {
            "ord": 5,
            "kind": "imagem",
            "resource": "Im6",
            "basefont": "",
            "font_embedded": None,
            "flags": [],
            "sample": "",
            "op_count": 1,
            "text_op_count": 0,
            "bbox_pdf": [0, 0, 10, 200],
            "bbox_px": [0, 0, 10, 200],
        },
        {
            "ord": 6,
            "kind": "form_xobject",
            "resource": "Form9",
            "basefont": "",
            "font_embedded": None,
            "flags": [],
            "sample": "",
            "op_count": 1,
            "text_op_count": 0,
            "bbox_pdf": [50, 50, 60, 60],
            "bbox_px": [50, 50, 60, 60],
        },
        {
            "ord": 7,
            "kind": "form_xobject",
            "resource": "Fm0",
            "basefont": "",
            "font_embedded": None,
            "flags": [],
            "sample": "",
            "op_count": 1,
            "text_op_count": 0,
            "bbox_pdf": [70, 70, 90, 90],
            "bbox_px": [70, 70, 90, 90],
        },
        {
            "ord": 8,
            "kind": "touchup",
            "resource": "F3",
            "basefont": "Helvetica",
            "font_embedded": False,
            "flags": ["TouchUp_TextEdit"],
            "sample": "Fl. 189 2021.0091600 DPF/PGZ/PR",
            "op_count": 1,
            "text_op_count": 1,
            "bbox_pdf": [5, 280, 100, 295],
            "bbox_px": [5, 280, 100, 295],
        },
    ]
    layers = build_construction_layers(raw)
    keys = [L["layer_key"] for L in layers]
    assert keys == [
        "template",
        "fonte_externa",
        "imagens_tardias",
        "form_n",
        "form_fm",
        "foliacao",
    ]
    form = layers[0]
    assert form["raw_count"] == 3  # TT0 + C2_0 + touchup TT1
    assert "embutidas" in form["suggested_label"].lower()
    assert "folia" in layers[-1]["suggested_label"].lower()


def test_paint_flow_overlay_png():
    data = _pdf_with_text("amostra")
    png, analysis = render_paint_flow_overlay_png(data, 0, view="layers")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert analysis["run_count"] >= 1
    assert analysis["view"] == "layers"


def test_parse_visible_ords():
    assert parse_visible_ords(None) is None
    assert parse_visible_ords("") == set()
    assert parse_visible_ords("1, 3,x,2") == {1, 2, 3}


def test_paint_flow_overlay_respects_visible_ords():
    data = _pdf_with_text("amostra")
    analysis = analyze_page_paint_flow(data, 0, view="layers")
    png_none, _ = render_paint_flow_overlay_png(
        data, 0, view="layers", analysis=analysis, visible_ords=set()
    )
    png_all, _ = render_paint_flow_overlay_png(
        data, 0, view="layers", analysis=analysis, visible_ords=None
    )
    assert png_none[:8] == b"\x89PNG\r\n\x1a\n"
    assert png_all[:8] == b"\x89PNG\r\n\x1a\n"
    # Página sem hachura tende a ser menor ou diferente da com overlay.
    assert png_none != png_all or analysis["run_count"] == 0


def test_materialize_paint_flow_kinds(tmp_path: Path):
    pdf_bytes = _pdf_with_text("X")

    class Doc:
        def __init__(self, blob: bytes):
            self.data = blob
            self.password = ""

    doc = Doc(pdf_bytes)
    assert (
        export_filename("paint_flow_json", page_index=0) == "exports/paint-flow-p1.json"
    )
    assert export_filename("paint_flow_png", page_index=0) == "exports/paint-flow-p1.png"
    out_json = materialize_to_job(
        tmp_path, kind="paint_flow_json", doc=doc, page_index=0
    )
    out_png = materialize_to_job(
        tmp_path, kind="paint_flow_png", doc=doc, page_index=0
    )
    assert (tmp_path / out_json["artifact_filename"]).is_file()
    assert (tmp_path / out_png["artifact_filename"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
