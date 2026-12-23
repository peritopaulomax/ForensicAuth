"""Árvore de XML e JSON: hierarquia, posição exata de cada item e leitura parcial."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from forensics.binary_map.engine import build_map
from forensics.binary_map.index_store import descendants, node_at, open_index, overlay_fields, path_to, write_index

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "containers"


def _map(tmp_path, data: bytes, name: str) -> dict:
    path = tmp_path / name
    path.write_bytes(data)
    payload = build_map(path, name)
    assert sum(r["length"] for r in payload["coverage"]) == len(data)
    return payload


def _tree(payload: dict) -> list[tuple[int, str, str]]:
    kids: dict = {}
    for node in payload["nodes"]:
        kids.setdefault(node["parent_id"], []).append(node)
    out = []

    def walk(parent, depth):
        for node in kids.get(parent, []):
            out.append((depth, node["label"], node["display"]))
            walk(node["id"], depth + 1)

    walk(None, 0)
    return out


def _bytes(payload: dict, data: bytes, label: str) -> bytes:
    node = next(n for n in payload["nodes"] if n["label"] == label)
    start, length = node["ranges"][0]
    return data[start : start + length]


def _every_byte_has_an_item(tmp_path, payload: dict, size: int) -> None:
    index = tmp_path / "e" / "h" / "indice.sqlite"
    write_index(index, payload)
    conn = open_index(index)
    try:
        fields, truncated = overlay_fields(conn, 0, size)
        assert not truncated
        seen = [0] * size
        for field in fields:
            for start, length in field["ranges"]:
                for i in range(start, start + length):
                    seen[i] += 1
        assert set(seen) == {1}
    finally:
        conn.close()


def test_json_tree():
    data = (FIXTURES / "estrutura.json").read_bytes()
    payload = build_map(FIXTURES / "estrutura.json", "estrutura.json")
    assert _tree(payload) == [
        (0, "JSON", "{ 3 chaves }"),
        (1, "laudo", '"123/2026"'),
        (1, "perito", "{ 3 chaves }"),
        (2, "nome", '"Ana "Nina" João"'),
        (2, "matricula", "42"),
        (2, "ativo", "true"),
        (1, "itens", "[ 2 itens ]"),
        (2, "[0]", "{ 4 chaves }"),
        (3, "id", "1"),
        (3, "arquivo", '"gravação.opus"'),
        (3, "duracao", "3.02"),
        (3, "tags", "[ ] vazia"),
        (2, "[1]", "{ 4 chaves }"),
        (3, "id", "2"),
        (3, "arquivo", '"foto.jpg"'),
        (3, "duracao", "null"),
        (3, "tags", "[ 2 itens ]"),
        (4, "[0]", '"a"'),
        (4, "[1]", '"b"'),
    ]
    assert _bytes(payload, data, "matricula") == b'"matricula": 42'
    assert not payload["findings"] and not payload["partial"]


def test_xml_tree():
    data = (FIXTURES / "estrutura.xml").read_bytes()
    payload = build_map(FIXTURES / "estrutura.xml", "estrutura.xml")
    assert _tree(payload) == [
        (0, "XML", "<laudo>"),
        (1, "Declaração XML", "versão 1.0, UTF-8"),
        (1, "Comentário", "Exportação de exemplo"),
        (1, "laudo", "4 elementos"),
        (2, "@numero", "123/2026"),
        (2, "@xmlns:x", "urn:exemplo"),
        (2, "perito", "Ana & João"),
        (3, "@matricula", "42"),
        (3, "Texto", "Ana & João"),
        (2, "itens", "2 elementos"),
        (3, "item", "2 elementos"),
        (4, "@id", "1"),
        (4, "nome", "gravação.opus"),
        (4, "tamanho", "29144"),
        (3, "item", "3 elementos"),
        (4, "@id", "2"),
        (4, "nome", "foto.jpg"),
        (4, "tamanho", "5230"),
        (4, "obs", "vazio"),
        (2, "x:nota", "1 elemento"),
        (3, "Texto", "Texto com"),
        (3, "b", "destaque"),
        (3, "Texto", "no meio"),
        (2, "script", "if (a < b) { }"),
        (3, "CDATA", "if (a < b) { }"),
    ]
    assert _bytes(payload, data, "@matricula") == b'matricula="42"'
    assert _bytes(payload, data, "nome") == "<nome>gravação.opus</nome>".encode()
    assert not payload["findings"] and not payload["partial"]


@pytest.mark.parametrize("name", ["estrutura.json", "estrutura.xml"])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_every_byte_leads_to_one_item(tmp_path, name, encoding):
    text = (FIXTURES / name).read_text(encoding="utf-8").replace("UTF-8", "UTF-16" if encoding == "utf-16" else "UTF-8")
    data = text.encode(encoding)
    payload = _map(tmp_path, data, name)
    assert payload["format"] == name.rsplit(".", 1)[1]
    assert not payload["findings"]
    assert [row[:2] for row in _tree(payload)] == [row[:2] for row in _tree(build_map(FIXTURES / name, name))]
    _every_byte_has_an_item(tmp_path, payload, len(data))


def test_brace_leads_to_its_own_object(tmp_path):
    data = b'{"a": {"b": 1, "c": 2}, "d": 3}'
    payload = _map(tmp_path, data, "a.json")
    index = tmp_path / "e" / "h" / "i.sqlite"
    write_index(index, payload)
    conn = open_index(index)
    try:
        assert [p["name"] for p in path_to(conn, node_at(conn, data.index(b"}"))[0])] == ["JSON", "a"]
        pages = descendants(conn, 1, 300)
        assert [[n["label"] for n in page["nodes"]] for page in pages] == [["a", "d"], ["b", "c"]]
        assert len(descendants(conn, 1, 1)) == 1
    finally:
        conn.close()


def test_repeated_key_points_to_the_second(tmp_path):
    # "fraude" como chave não pode derrubar a leitura por causa da regra de linguagem dos achados.
    data = b'{"fraude": 1, "b": 2, "fraude": 3}'
    payload = _map(tmp_path, data, "a.json")
    (finding,) = payload["findings"]
    start, length = finding["ranges"][0]
    assert data[start : start + length] == b'"fraude": 3'
    assert finding["data"] == {"key": "fraude"}


@pytest.mark.parametrize(
    ("data", "name", "labels", "stop"),
    [
        (b'{"a": 1, "b": {"c": [1, 2', "a.json", ["JSON", "a", "b", "c", "[0]", "[1]"], 25),
        (b'{"a": 1} resto', "a.json", ["JSON", "a", "Trecho não interpretado"], 9),
        (b'{"a": 1, }', "a.json", ["JSON", "a", "Trecho não interpretado"], 9),
        (b"<a><b>1</b><c>", "a.xml", ["XML", "a", "b", "c"], 14),
        (b"<a><b>1</c></a>", "a.xml", ["XML", "a", "b", "Texto", "Trecho não interpretado"], 7),
        (b"<a/>\x00\x00lixo", "a.xml", ["XML", "a", "Trecho não interpretado"], 4),
    ],
)
def test_broken_file_keeps_what_was_read(tmp_path, data, name, labels, stop):
    payload = _map(tmp_path, data, name)
    assert [row[1] for row in _tree(payload)] == labels
    assert payload["partial"]
    (finding,) = payload["findings"]
    assert finding["code"] == "GEN_SIZE"
    examined = [n for n in payload["nodes"] if n["status"] == "field"]
    assert max(r[0] + r[1] for n in examined for r in n["ranges"]) <= stop
    assert finding["ranges"][0][0] == min(stop, len(data) - 1)
    _every_byte_has_an_item(tmp_path, payload, len(data))


def test_entities(tmp_path):
    data = b'<!DOCTYPE a [<!-- x --><!ENTITY e "<z>oi</z>"><!ENTITY f SYSTEM "file:///etc/passwd">]><a k="&#65;">&e;<b/>fim</a>'
    payload = _map(tmp_path, data, "a.xml")
    assert [row[1:] for row in _tree(payload)][1:] == [("DOCTYPE", "a"), ("a", "1 elemento"), ("@k", "A"), ("Texto", "oi"), ("b", "vazio"), ("Texto", "fim")]
    assert [f["severity"] for f in payload["findings"]] == ["medium"]


def test_node_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("forensics.binary_map.readers.textual.MAX_NODES", 10)
    data = json.dumps({"lista": [{"n": i} for i in range(50)], "fim": 1}).encode()
    payload = _map(tmp_path, data, "a.json")
    assert payload["partial"] and len(payload["nodes"]) == 11
    assert next(n for n in payload["nodes"] if n["label"] == "lista")["display"] == "[ 50 itens ]"
    assert payload["coverage_summary"]["bytes"]["opaque"] > 0


@pytest.mark.parametrize("data", [b"[" * 100_000, b"<a>" * 100_000])
def test_deep_nesting_stops(tmp_path, data):
    payload = _map(tmp_path, data, "a.xml" if data[:1] == b"<" else "a.json")
    assert payload["partial"]
    assert "níveis de aninhamento" in payload["stop_reason"]
