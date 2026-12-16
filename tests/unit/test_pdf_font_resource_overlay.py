"""Testes do overlay por recurso de fonte (instrumentação pikepdf + texttrace)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import fitz
import pikepdf
import pytest

from core.plugins.pdf_font_color_overlay_plugin import PDFFontColorOverlayPlugin
from forensics.pdf.pdf_font_color_overlay import run_font_color_overlay
from forensics.pdf.pdf_font_resource_overlay import color_for_key_index, run_resource_overlay


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _helvetica_font(pdf: pikepdf.Pdf) -> pikepdf.Object:
    return pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )


def _make_two_resources_same_basefont(path: Path) -> None:
    """
    PDF com dois recursos (TT0 e C2_8) compartilhando o mesmo /BaseFont,
    mas objetos distintos — cenário que família/subset colapsam.
    """
    pdf = pikepdf.Pdf.new()
    tt0 = _helvetica_font(pdf)
    c28 = _helvetica_font(pdf)
    page = pdf.add_blank_page(page_size=(400, 300))
    page.Resources = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/TT0": tt0, "/C2_8": c28})}
    )
    page.Contents = pdf.make_stream(
        b"""BT
/TT0 14 Tf
50 220 Td
(ORIGINAL_MODEL) Tj
0 -60 Td
/C2_8 14 Tf
(EDITED_ACROBAT) Tj
ET
"""
    )
    pdf.save(path)
    pdf.close()


def _make_form_xobject_pdf(path: Path) -> None:
    """Página com Form XObject que tem /Resources próprios (Helv)."""
    pdf = pikepdf.Pdf.new()
    form_font = _helvetica_font(pdf)
    form_res = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/Helv": form_font})})
    form_stream = pdf.make_stream(b"BT /Helv 10 Tf 0 0 Td (FORM_TEXT) Tj ET")
    form_stream["/Type"] = pikepdf.Name("/XObject")
    form_stream["/Subtype"] = pikepdf.Name("/Form")
    form_stream["/BBox"] = pikepdf.Array([0, 0, 200, 50])
    form_stream["/Resources"] = form_res
    form_ind = pdf.make_indirect(form_stream)

    page_font = _helvetica_font(pdf)
    page = pdf.add_blank_page(page_size=(400, 300))
    page.Resources = pikepdf.Dictionary(
        {
            "/Font": pikepdf.Dictionary({"/F1": page_font}),
            "/XObject": pikepdf.Dictionary({"/Form9": form_ind}),
        }
    )
    page.Contents = pdf.make_stream(
        b"BT /F1 12 Tf 40 200 Td (PAGE_TEXT) Tj ET\n"
        b"q 1 0 0 1 40 120 cm /Form9 Do Q\n"
    )
    pdf.save(path)
    pdf.close()


def _make_two_pages_same_resource_name(path: Path) -> None:
    """Mesmo nome de recurso em 2 páginas, objetos diferentes."""
    pdf = pikepdf.Pdf.new()
    for text in ("PAGE1", "PAGE2"):
        font = _helvetica_font(pdf)
        page = pdf.add_blank_page(page_size=(300, 200))
        page.Resources = pikepdf.Dictionary(
            {"/Font": pikepdf.Dictionary({"/F1": font})}
        )
        page.Contents = pdf.make_stream(
            f"BT /F1 12 Tf 40 100 Td ({text}) Tj ET".encode()
        )
    pdf.save(path)
    pdf.close()


class TestColorPalette:
    def test_no_color_repeat_beyond_palette(self):
        colors = [color_for_key_index(i) for i in range(40)]
        assert len(set(colors)) == 40


class TestResourceOverlayCore:
    def test_two_resources_same_basefont_two_keys(self, tmp_path):
        pdf_path = tmp_path / "same_bf.pdf"
        _make_two_resources_same_basefont(pdf_path)
        sha_before = _sha256(pdf_path)

        out_pdf = tmp_path / "font_overlay.pdf"
        out_txt = tmp_path / "font_legend.txt"
        out_csv = tmp_path / "font_overlay.csv"
        meta = run_resource_overlay(
            pdf_path,
            out_pdf,
            out_txt,
            key_mode="resource",
            csv_path=out_csv,
        )
        assert meta["fonts_count"] >= 2
        keys = meta["fonts"]
        assert any("TT0" in k for k in keys)
        assert any("C2_8" in k for k in keys)
        legend = out_txt.read_text(encoding="utf-8")
        assert "ATENÇÃO: mesmo BaseFont" in legend
        assert out_csv.exists()
        assert _sha256(pdf_path) == sha_before
        assert out_pdf.exists()

    def test_family_collapses_same_basefont(self, tmp_path):
        """Modo família/subset não separa TT0 vs C2_8 com mesmo BaseFont."""
        pdf_path = tmp_path / "same_bf.pdf"
        _make_two_resources_same_basefont(pdf_path)
        out_pdf = tmp_path / "fam.pdf"
        out_txt = tmp_path / "fam.txt"
        meta_fam = run_font_color_overlay(
            pdf_path, out_pdf, out_txt, key_mode="family"
        )
        meta_res = run_font_color_overlay(
            pdf_path,
            tmp_path / "res.pdf",
            tmp_path / "res.txt",
            key_mode="resource",
            csv_path=tmp_path / "res.csv",
        )
        assert meta_res["fonts_count"] > meta_fam["fonts_count"]

    def test_form_xobject_scope(self, tmp_path):
        pdf_path = tmp_path / "form.pdf"
        _make_form_xobject_pdf(pdf_path)
        meta = run_resource_overlay(
            pdf_path,
            tmp_path / "o.pdf",
            tmp_path / "o.txt",
            key_mode="resource",
            csv_path=tmp_path / "o.csv",
        )
        keys = meta["fonts"]
        assert any(k.startswith("p1:") and "F1" in k for k in keys)
        assert any("Form9" in k and "Helv" in k for k in keys)

    def test_same_resource_name_two_pages(self, tmp_path):
        pdf_path = tmp_path / "two_pages.pdf"
        _make_two_pages_same_resource_name(pdf_path)
        meta = run_resource_overlay(
            pdf_path,
            tmp_path / "o.pdf",
            tmp_path / "o.txt",
            key_mode="resource",
            csv_path=tmp_path / "o.csv",
        )
        keys = set(meta["fonts"])
        assert "p1:F1" in keys
        assert "p2:F1" in keys

        meta_obj = run_resource_overlay(
            pdf_path,
            tmp_path / "obj.pdf",
            tmp_path / "obj.txt",
            key_mode="object",
            csv_path=tmp_path / "obj.csv",
        )
        assert meta_obj["fonts_count"] >= 2

    def test_class_mode_groups_acrobat(self, tmp_path):
        pdf_path = tmp_path / "same_bf.pdf"
        _make_two_resources_same_basefont(pdf_path)
        meta = run_resource_overlay(
            pdf_path,
            tmp_path / "o.pdf",
            tmp_path / "o.txt",
            key_mode="class",
            csv_path=tmp_path / "o.csv",
        )
        keys = meta["fonts"]
        assert any("Acrobat" in k for k in keys)
        assert any("Demais" in k for k in keys)

    def test_plugin_resource_mode(self, tmp_path):
        pdf_path = tmp_path / "same_bf.pdf"
        _make_two_resources_same_basefont(pdf_path)
        plugin = PDFFontColorOverlayPlugin()
        ok, msg = plugin.validate_parameters(
            {"opacity": 0.4, "mode": "font", "key_mode": "resource"}
        )
        assert ok, msg
        result = plugin.analyze(
            str(pdf_path),
            {"opacity": 0.4, "mode": "font", "key_mode": "resource"},
        )
        assert result["success"] is True
        assert result["mode"] == "resource"
        assert result["fonts_count"] >= 2
        assert Path(result["overlay_pdf_path"]).exists()
        assert Path(result["legend_txt_path"]).exists()
        assert result.get("overlay_csv_path")
        assert Path(result["overlay_csv_path"]).exists()

    def test_plugin_keeps_family_subset(self, tmp_path):
        pdf_path = tmp_path / "simple.pdf"
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Hello family")
        doc.save(str(pdf_path))
        doc.close()
        plugin = PDFFontColorOverlayPlugin()
        r1 = plugin.analyze(str(pdf_path), {"opacity": 0.4, "by_subset": False})
        r2 = plugin.analyze(
            str(pdf_path), {"opacity": 0.4, "key_mode": "subset"}
        )
        assert r1["success"] and r1["mode"] == "family"
        assert r2["success"] and r2["mode"] == "subset"


class TestTr2NoDuplicate:
    def test_tr2_single_csv_row(self, tmp_path):
        """Tr 2 não deve duplicar texto no CSV (só type 0 do texttrace)."""
        pdf = pikepdf.Pdf.new()
        font = _helvetica_font(pdf)
        page = pdf.add_blank_page(page_size=(300, 200))
        page.Resources = pikepdf.Dictionary(
            {"/Font": pikepdf.Dictionary({"/F1": font})}
        )
        page.Contents = pdf.make_stream(
            b"BT /F1 12 Tf 2 Tr 40 100 Td (STROKE_FILL) Tj ET"
        )
        path = tmp_path / "tr2.pdf"
        pdf.save(path)
        pdf.close()

        csv_path = tmp_path / "o.csv"
        run_resource_overlay(
            path,
            tmp_path / "o.pdf",
            tmp_path / "o.txt",
            key_mode="resource",
            csv_path=csv_path,
        )
        rows = [
            ln
            for ln in csv_path.read_text(encoding="utf-8-sig").splitlines()[1:]
            if ln.strip()
        ]
        # Uma linha por operador (não duas por fill+stroke)
        assert len(rows) == 1
        assert "STROKE_FILL" in rows[0]
