"""Exportação do painel hexadecimal: imagens legíveis, tabelas e conteúdo embutido."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from forensics.binary_map.engine import build_and_store
from forensics.binary_map.export import KINDS, ExportError, Target, export
from forensics.binary_map.index_store import open_index
from forensics.binary_map.proof import hex_lines, proof_text

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "containers"


def _target(tmp_path: Path, data: bytes, name: str) -> Target:
    path = tmp_path / name
    path.write_bytes(data)
    payload = build_and_store(path, tmp_path / "r", name, name)
    return Target(path=str(path), filename=name, sha256=payload["evidence_sha256"], index=Path(payload["index_path"]))


def _node(target: Target, label: str) -> int:
    conn = open_index(target.index)
    try:
        return conn.execute("SELECT id FROM nodes WHERE label = ? ORDER BY id", (label,)).fetchone()[0]
    finally:
        conn.close()


def _rows(path: Path) -> list[dict]:
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")), delimiter=";"))


@pytest.mark.parametrize("name", ["estrutura.flac", "estrutura.docx", "estrutura.pdf", "estrutura.tif"])
def test_every_kind_writes_the_same_bytes_twice(tmp_path, name):
    target = _target(tmp_path, (FIXTURES / name).read_bytes(), name)
    params = {"offset": 0, "length": 300, "node_id": 1}
    for kind in KINDS:
        runs = []
        for turn in "ab":
            out = export(kind, target, params, tmp_path / turn / kind, target if kind == "comparacao" else None)
            assert out.artifacts and out.summary
            runs.append([(tmp_path / turn / kind / a["filename"]).read_bytes() for a in out.artifacts])
        assert runs[0] == runs[1], kind


def test_figure_is_readable(tmp_path):
    """O quadro antigo desenhava rabiscos: dígitos diferentes precisam sair diferentes, e iguais, iguais."""
    target = _target(tmp_path, bytes([0x11, 0x11, 0x22, 0x88] * 4), "a.bin")
    out = export("quadro", target, {"offset": 0, "length": 16}, tmp_path / "o")
    image = Image.open(tmp_path / "o" / out.artifacts[0]["filename"]).convert("L")
    assert image.width >= 1000 and image.height >= 200
    assert len(set(image.tobytes())) > 20  # letras suavizadas, não um mapa de bits de duas cores


def test_text_marks_the_cut_and_keeps_positions():
    text = proof_text(filename="a.opus", sha256="abc", offset=4, data=b"OggS", selected=9000, reader_version="1")
    assert "sha256: abc" in text and "offset: 4 (0x00000004)" in text and "template: nenhum" in text
    assert "corte: a seleção tem 9000 bytes" in text
    assert hex_lines(4, b"OggS") == ["00000000              4F 67 67 53                               OggS"]


def test_zip_entry_comes_out_uncompressed_and_page_code_as_bin(tmp_path):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("notas/leia.txt", "conteudo " * 200)
        archive.writestr("pagina.html", "<script>1</script>" * 50)
    target = _target(tmp_path, raw.getvalue(), "a.zip")
    out = export("campo", target, {"node_id": _node(target, "notas/leia.txt")}, tmp_path / "o")
    assert (tmp_path / "o" / out.artifacts[0]["filename"]).read_text() == "conteudo " * 200
    assert out.artifacts[0]["filename"].endswith(".txt") and out.details["entry"] == "notas/leia.txt"
    page = export("campo", target, {"node_id": _node(target, "pagina.html")}, tmp_path / "o")
    assert page.artifacts[0]["filename"].endswith(".bin")


def test_picture_inside_a_tag_comes_out_clean(tmp_path):
    photo = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(photo, "JPEG")
    body = b"\0image/jpeg\0\x03\0" + photo.getvalue()
    frame = b"APIC" + len(body).to_bytes(4, "big") + b"\0\0" + body
    size = len(frame)
    tag = b"ID3\x03\0\0" + bytes([size >> 21 & 127, size >> 14 & 127, size >> 7 & 127, size & 127]) + frame
    aac = (FIXTURES / "estrutura.aac").read_bytes()
    target = _target(tmp_path, tag + aac, "a.aac")
    out = export("campo", target, {"node_id": _node(target, "APIC")}, tmp_path / "o")
    path = tmp_path / "o" / out.artifacts[0]["filename"]
    assert path.suffix == ".jpg" and path.read_bytes() == photo.getvalue()


def test_tables_follow_the_tree_and_never_run_formulas(tmp_path):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("=cmd()", "x")
    target = _target(tmp_path, raw.getvalue() + b"sobra", "a.zip")
    out = export("estrutura", target, {}, tmp_path / "o")
    rows = _rows(tmp_path / "o" / out.artifacts[0]["filename"])
    assert rows[0]["nivel"] == "0" and all(" › " in r["campo"] for r in rows[1:])
    assert not any(value.startswith("=") for r in rows for value in r.values())
    found = export("achados", target, {}, tmp_path / "o")
    assert _rows(tmp_path / "o" / found.artifacts[0]["filename"])[0]["gravidade"] in ("alta", "média", "baixa")


def test_bad_requests_explain_themselves(tmp_path):
    target = _target(tmp_path, b"abc", "a.bin")
    for kind, params in (("bytes", {"offset": 3, "length": 1}), ("bytes", {"offset": 0, "length": 0}), ("campo", {"node_id": 999}), ("outro", {})):
        with pytest.raises(ExportError):
            export(kind, target, params, tmp_path / "o")
