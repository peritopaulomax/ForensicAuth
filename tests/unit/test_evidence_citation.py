"""Citação de exame em eixos, legendas e títulos."""

from core.evidence_citation import (
    axis_labels_and_legend,
    looks_like_media_filename,
    questioned_lr_legend,
    title_with_citation,
    uses_exam_axis_labels,
)


def test_filename_detection():
    assert looks_like_media_filename("foto.JPG")
    assert not looks_like_media_filename("Q1")
    assert not looks_like_media_filename("PDF1")


def test_axis_keeps_invented_shorts_for_filenames():
    short, legend = axis_labels_and_legend(["quest-long-name.pdf"], "Q")
    assert short == ["Q1"]
    assert legend[0]["filename"] == "quest-long-name.pdf"


def test_axis_uses_exam_label_and_original_filename():
    short, legend = axis_labels_and_legend(["Q1"], "Q", ["autos.pdf"])
    assert short == ["Q1"]
    assert legend[0] == {"ref": "Q1", "filename": "autos.pdf"}
    assert uses_exam_axis_labels(["Q1", "R2"])


def test_lr_legend_and_title():
    assert questioned_lr_legend("Q1") == "LR de Q1"
    assert questioned_lr_legend("") == "LR da evidência"
    assert title_with_citation("Tippett plot", "Q1") == "Tippett plot — Q1"
