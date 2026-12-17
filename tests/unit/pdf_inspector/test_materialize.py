"""Testes do materialize de exports do Inspetor PDF."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pikepdf
import pytest

from forensics.pdf.inspector.document import Document, PdfOpenError
from forensics.pdf.inspector.materialize import export_filename, materialize_to_job


def _sample_pdf() -> bytes:
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        buf = io.BytesIO()
        pdf.save(buf)
        return buf.getvalue()


def test_export_filename_shapes():
    assert export_filename("bootstrap") == "exports/inspector_bootstrap.json"
    assert export_filename("report") == "exports/inspector_report.json"
    assert export_filename("revision", revision=2) == "exports/revisao-2.pdf"
    assert export_filename("object_text", num=5, gen=0) == "exports/objeto-5-0.txt"
    assert (
        export_filename("object_stored", num=5, gen=0, section=1)
        == "exports/objeto-5-0-xref-1-gravado.bin"
    )
    assert export_filename("inline_png", inline_index=3) == "exports/inline-3.png"
    assert export_filename("inline_stored", inline_index=3) == "exports/inline-3-derivado.bin"
    with pytest.raises(PdfOpenError):
        export_filename("revision")


def test_materialize_bootstrap_copies_without_touching_source(tmp_path: Path):
    source = tmp_path / "inspector_bootstrap.json"
    source.write_text('{"ok": true}', encoding="utf-8")
    out = materialize_to_job(tmp_path, kind="bootstrap")
    assert out["artifact_filename"] == "exports/inspector_bootstrap.json"
    dest = tmp_path / out["artifact_filename"]
    assert dest.is_file()
    assert source.read_text(encoding="utf-8") == '{"ok": true}'
    assert dest.read_text(encoding="utf-8") == '{"ok": true}'
    assert out["bytes"] == len(b'{"ok": true}')


def test_materialize_object_text(tmp_path: Path):
    doc = Document.open_bytes(_sample_pdf(), "t.pdf", "")
    try:
        key = next(iter(doc.by_id))
        with doc.pdf.lock():
            out = materialize_to_job(
                tmp_path, kind="object_text", doc=doc, num=key[0], gen=key[1]
            )
        path = tmp_path / out["artifact_filename"]
        assert path.is_file()
        assert path.suffix == ".txt"
        assert out["sha256"]
    finally:
        doc.close()


def test_materialize_report_from_existing(tmp_path: Path):
    report = {"A": 1}
    (tmp_path / "inspector_report.json").write_text(
        json.dumps(report), encoding="utf-8"
    )
    out = materialize_to_job(tmp_path, kind="report", doc=None)
    assert out["artifact_filename"] == "exports/inspector_report.json"
    assert json.loads((tmp_path / out["artifact_filename"]).read_text()) == report
