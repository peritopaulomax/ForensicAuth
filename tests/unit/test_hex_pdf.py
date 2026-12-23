"""Leitor físico de PDF: segmentos na ordem do arquivo, posições exatas e conferências entre partes."""

from __future__ import annotations

from pathlib import Path

import pytest
from forensics.binary_map.engine import build_map
from forensics.binary_map.index_store import open_index, overlay_fields, write_index

BINARY = b"%\xe2\xe3\xcf\xd3\n"


def _pdf(objects: list[bytes], head: bytes = b"%PDF-1.7\n" + BINARY) -> bytes:
    """PDF mínimo com tabela xref correta."""
    out = bytearray(head)
    places = []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    at = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % place for place in places)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, at)
    return bytes(out)


OBJECTS = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 6 0 R >> >> >>",
    b"<< /Length 5 0 R /Filter /FlateDecode >>\nstream\n1 0 obj falso\nendobj %%EOF\nendstream",
    b"26",
    b"<< /Type /Font /BaseFont /Helvetica /Nota (par\\351ntese \\(interno\\) e (outro)) /Cor#20A <414243> >>",
]
BASE = _pdf(OBJECTS)


def _map(tmp_path: Path, data: bytes) -> dict:
    path = tmp_path / "a.pdf"
    path.write_bytes(data)
    payload = build_map(path, "a.pdf")
    assert sum(r["length"] for r in payload["coverage"]) == len(data)
    index = tmp_path / "e" / "h" / "i.sqlite"
    write_index(index, payload)
    conn = open_index(index)
    try:
        fields, _truncated = overlay_fields(conn, 0, len(data))
    finally:
        conn.close()
    seen = [0] * len(data)
    for field in fields:
        for start, length in field["ranges"]:
            for i in range(start, start + length):
                seen[i] += 1
    assert set(seen) == {1}, "todo byte leva a um único item"
    return payload


def _kids(payload: dict, parent: dict | None = None) -> list[dict]:
    parent_id = parent["id"] if parent else 1
    return [n for n in payload["nodes"] if n["parent_id"] == parent_id]


def _find(payload: dict, *path: str) -> dict:
    node = None
    for label in path:
        node = next(n for n in _kids(payload, node) if n["label"] == label)
    return node


def _raw(data: bytes, node: dict) -> bytes:
    start, length = node["ranges"][0]
    return data[start : start + length]


def _codes(payload: dict) -> list[tuple[str, str]]:
    return [(f["code"], f["severity"]) for f in payload["findings"]]


def test_segments_follow_file_order(tmp_path):
    payload = _map(tmp_path, BASE)
    assert [n["label"] for n in _kids(payload)] == [
        "Cabeçalho", *(f"Objeto {i}" for i in range(1, 7)), "Tabela xref", "Trailer", "startxref", "%%EOF",
    ]
    assert payload["findings"] == []
    assert not payload["partial"]
    assert [n["display"] for n in _kids(payload, _find(payload, "Cabeçalho"))] == ["%PDF-", "1.7", "E2 E3 CF D3"]


def test_object_number_and_values(tmp_path):
    payload = _map(tmp_path, BASE)
    page = _find(payload, "Objeto 3")
    assert page["display"] == "/Page"
    assert [(n["label"], n["display"]) for n in _kids(payload, page)] == [
        ("Número", "3"), ("Geração", "0"), ("Início", "obj"), ("Dicionário", "<< 5 chaves >>"), ("Fim", "endobj"),
    ]
    assert _raw(BASE, _find(payload, "Objeto 3", "Número")) == b"3"
    assert _find(payload, "Objeto 3", "Dicionário", "/Parent")["display"] == "objeto 2"
    assert _find(payload, "Objeto 3", "Dicionário", "/MediaBox")["display"] == "[0 0 595 842]"
    assert _find(payload, "Objeto 3", "Dicionário", "/Resources", "/Font", "/F1")["display"] == "objeto 6"
    assert _find(payload, "Objeto 6", "Dicionário", "/Nota")["display"] == '"paréntese (interno) e (outro)"'
    assert _find(payload, "Objeto 6", "Dicionário", "/Cor A")["display"] == "<414243>"


def test_stream_content_is_not_read_as_structure(tmp_path):
    payload = _map(tmp_path, BASE)
    data = _find(payload, "Objeto 4", "Stream", "Dados")
    assert _raw(BASE, data) == b"1 0 obj falso\nendobj %%EOF"
    assert data["status"] == "opaque"
    assert payload["coverage_summary"]["bytes"]["opaque"] == 26


def test_xref_trailer_and_pointer(tmp_path):
    payload = _map(tmp_path, BASE)
    entries = _kids(payload, _find(payload, "Tabela xref", "Objetos 0 a 6"))
    assert entries[0]["display"] == "0 7"
    assert entries[1]["display"] == "livre"
    assert entries[2]["display"] == f"posição {BASE.index(b'1 0 obj')}"
    assert _find(payload, "Trailer")["display"] == "Size 7 · Root objeto 1"
    assert _find(payload, "startxref", "Posição da tabela")["display"] == str(BASE.index(b"xref\n0"))


def test_incremental_update_shows_both_versions(tmp_path):
    extra = b"5 0 obj\n27\nendobj\nstartxref\n%d\n%%%%EOF\n" % BASE.index(b"xref\n0")
    payload = _map(tmp_path, BASE + extra)
    assert [n["display"] for n in _kids(payload) if n["label"] == "Objeto 5"] == ["versão 1 de 2 · 26", "versão 2 de 2 · 27"]
    assert [n["display"] for n in _kids(payload) if n["label"] == "%%EOF"] == ["1 de 2", "2 de 2"]
    assert sorted(_codes(payload)) == [("PDF_MULTIPLE_EOF", "info"), ("PDF_REPEATED_OBJECT", "info")]


def test_inserted_bytes_break_the_pointers(tmp_path):
    data = BASE.replace(BINARY, BINARY + b"% nota\n", 1)
    payload = _map(tmp_path, data)
    assert _find(payload, "Comentário")["display"] == "nota"
    assert _codes(payload) == [("GEN_POINTER", "medium")] * 2
    assert payload["findings"][0]["data"]["objetos"] == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (BASE + b"PK\x03\x04anexo", [("GEN_TRAILING", "medium")]),
        (BASE + b"\n  \r\n", []),
        (BASE.replace(b"startxref", b"@@@ lixo\nstartxref"), [("GEN_UNKNOWN", "medium")]),
        (_pdf([b"<< /Length 99 >>\nstream\nabc\nendstream"]), [("GEN_SIZE", "medium")]),
        (_pdf([b"<< /Length 4 >>\nstream\nabc\nendstream"]), []),
        (_pdf([b"<< /Sem ) valor >>"]), [("GEN_UNKNOWN", "low")]),
        (_pdf([b"<" * 500]), [("GEN_UNKNOWN", "low")]),
        (_pdf([b"[" * 5000]), [("GEN_UNKNOWN", "low")]),
    ],
)
def test_irregular_files(tmp_path, data, expected):
    assert _codes(_map(tmp_path, data)) == expected


@pytest.mark.parametrize("cut", range(1, len(BASE) - 1, 7))
def test_truncated_anywhere_is_still_read(tmp_path, cut):
    data = BASE[: max(5, cut)]
    payload = _map(tmp_path, data)
    assert any(f["code"].startswith("GEN_") for f in payload["findings"])


def test_detail_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("forensics.binary_map.readers.pdf.MAX_DETAIL", 20)
    payload = _map(tmp_path, BASE)
    assert payload["partial"]
    assert [n["label"] for n in _kids(payload)][-1] == "%%EOF"
    assert _find(payload, "Objeto 6")["children_count"] == 0
