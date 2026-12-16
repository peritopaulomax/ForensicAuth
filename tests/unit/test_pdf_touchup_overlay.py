"""Testes do overlay por marcador TouchUp_TextEdit."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pikepdf
import pytest

from core.plugins.pdf_font_color_overlay_plugin import PDFFontColorOverlayPlugin
from forensics.pdf.pdf_font_color_overlay import run_font_color_overlay
from forensics.pdf.pdf_touchup_overlay import run_touchup_overlay


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _helvetica(pdf: pikepdf.Pdf):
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


def _make_touchup_pdf(path: Path) -> None:
    """PDF com MP /TouchUp_TextEdit seguido de BT...ET com texto editado."""
    pdf = pikepdf.Pdf.new()
    font = _helvetica(pdf)
    c28 = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    page = pdf.add_blank_page(page_size=(400, 300))
    page.Resources = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/F1": font, "/C2_8": c28})}
    )
    # Texto original + marcador + texto editado (bloco) + mais texto no segmento
    page.Contents = pdf.make_stream(
        b"""BT /F1 12 Tf 40 240 Td (ANTES) Tj ET
/TouchUp_TextEdit MP
BT /C2_8 12 Tf 40 200 Td (EDITADO_BLOCO) Tj ET
BT /F1 12 Tf 40 160 Td (SEGMENTO_EXTRA) Tj ET
"""
    )
    pdf.save(path)
    pdf.close()


def _make_clean_pdf(path: Path) -> None:
    pdf = pikepdf.Pdf.new()
    font = _helvetica(pdf)
    page = pdf.add_blank_page(page_size=(300, 200))
    page.Resources = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    page.Contents = pdf.make_stream(b"BT /F1 12 Tf 40 100 Td (LIMPO) Tj ET")
    pdf.save(path)
    pdf.close()


class TestTouchUpOverlay:
    def test_detects_marker_and_annotates(self, tmp_path):
        pdf_path = tmp_path / "tu.pdf"
        _make_touchup_pdf(pdf_path)
        sha = _sha256(pdf_path)
        meta = run_touchup_overlay(
            pdf_path,
            tmp_path / "out.pdf",
            tmp_path / "out.txt",
            csv_path=tmp_path / "out.csv",
        )
        assert meta["mode"] == "touchup"
        assert meta["markers_count"] >= 1
        assert meta["rectangles"] >= 1
        assert _sha256(pdf_path) == sha
        legend = (tmp_path / "out.txt").read_text(encoding="utf-8")
        assert "TouchUp" in legend or "marcador" in legend.lower() or "#1" in legend
        csv_text = (tmp_path / "out.csv").read_text(encoding="utf-8-sig")
        assert "EDITADO_BLOCO" in csv_text or "bloco" in csv_text

    def test_clean_pdf_zero_markers(self, tmp_path):
        pdf_path = tmp_path / "clean.pdf"
        _make_clean_pdf(pdf_path)
        meta = run_touchup_overlay(
            pdf_path,
            tmp_path / "out.pdf",
            tmp_path / "out.txt",
            csv_path=tmp_path / "out.csv",
        )
        assert meta["markers_count"] == 0

    def test_via_run_font_color_overlay_mode(self, tmp_path):
        pdf_path = tmp_path / "tu.pdf"
        _make_touchup_pdf(pdf_path)
        meta = run_font_color_overlay(
            pdf_path,
            tmp_path / "o.pdf",
            tmp_path / "o.txt",
            mode="touchup",
            csv_path=tmp_path / "o.csv",
        )
        assert meta["mode"] == "touchup"
        assert meta["markers_count"] >= 1

    def test_plugin_touchup_mode(self, tmp_path):
        pdf_path = tmp_path / "tu.pdf"
        _make_touchup_pdf(pdf_path)
        plugin = PDFFontColorOverlayPlugin()
        ok, msg = plugin.validate_parameters({"opacity": 0.4, "mode": "touchup"})
        assert ok, msg
        result = plugin.analyze(str(pdf_path), {"opacity": 0.4, "mode": "touchup"})
        assert result["success"] is True
        assert result["mode"] == "touchup"
        assert Path(result["overlay_pdf_path"]).exists()
        assert result.get("overlay_csv_path")
