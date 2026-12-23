"""Subconjunto Kaitai do painel: -fa-start, -fa-repeat, _index, nomes e linha do erro."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource
from forensics.binary_map.templates.catalog import models
from forensics.binary_map.templates.isolated import apply_template_isolated
from forensics.binary_map.templates.ksy import (
    MAX_NODES,
    MAX_REPEAT,
    NODE_LIMIT,
    KsyError,
    apply_template,
    validate_ksy,
)


def _apply(tmp_path: Path, data: bytes, text: str) -> MapBuilder:
    path = tmp_path / "dados.bin"
    path.write_bytes(data)
    with ByteSource(path) as src:
        builder = MapBuilder(src.size)
        apply_template(src, text, builder)
    return builder


def _by_label(builder: MapBuilder) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for node in builder.nodes:
        out.setdefault(node["label"], []).append(node)
    return out


RECORD = """meta:
  id: registro
  endian: be
  -fa-start: 0x10
  -fa-repeat: 3
seq:
  - id: marca
    type: u2
  - id: valor
    type: u1
"""


def test_start_and_repeat_read_each_record_at_its_position(tmp_path):
    data = bytes(16) + bytes([0xAB, 0xCD, 1, 0xAB, 0xCD, 2, 0xAB, 0xCD, 3]) + bytes(5)
    nodes = _by_label(_apply(tmp_path, data, RECORD))
    assert [n["ranges"] for n in nodes["Registro 1"] + nodes["Registro 2"] + nodes["Registro 3"]] == [
        [[16, 3]], [[19, 3]], [[22, 3]],
    ]
    assert [n["value"] for n in nodes["valor"]] == [1, 2, 3]
    assert [n["value"] for n in nodes["marca"]] == [0xABCD] * 3
    assert nodes["Template: registro"][0]["ranges"] == [[16, 9]]


def test_repeat_stops_at_end_of_file_and_keeps_previous_records(tmp_path):
    data = bytes(16) + bytes([0xAB, 0xCD, 1, 0xAB])
    builder = _apply(tmp_path, data, RECORD)
    nodes = _by_label(builder)
    assert [n["value"] for n in nodes["valor"]] == [1]
    assert nodes["Template: registro"][0]["display"] == "parou no fim do arquivo"
    assert builder.partial is True


def test_start_beyond_file_reads_nothing(tmp_path):
    nodes = _by_label(_apply(tmp_path, bytes(8), RECORD))
    assert nodes["Template: registro"][0]["display"] == "fora do arquivo"
    assert "valor" not in nodes


@pytest.mark.parametrize(
    "meta, message",
    [
        ("  -fa-repeat: 0", "-fa-repeat"),
        (f"  -fa-repeat: {MAX_REPEAT + 1}", "-fa-repeat"),
        ("  -fa-repeat: dois", "-fa-repeat"),
        ("  -fa-start: -1", "-fa-start"),
        ("  -fa-start: 1.5", "-fa-start"),
    ],
)
def test_start_and_repeat_limits_point_to_the_line(meta, message):
    text = f"meta:\n  id: x\n{meta}\nseq:\n  - id: a\n    type: u1\n"
    with pytest.raises(KsyError) as err:
        validate_ksy(text)
    assert message in str(err.value)
    assert err.value.line == 3


def test_index_is_the_position_in_the_repetition(tmp_path):
    text = """meta:
  id: idx
seq:
  - id: parte
    size: _index + 1
    repeat: expr
    repeat-expr: 3
"""
    nodes = _by_label(_apply(tmp_path, bytes(range(10)), text))
    assert nodes["parte"][0]["display"] == "3 itens"
    assert [nodes[f"parte[{i}]"][0]["ranges"] for i in range(3)] == [[[0, 1]], [[1, 2]], [[3, 3]]]


def test_short_name_does_not_change_a_longer_name(tmp_path):
    text = """meta:
  id: nomes
seq:
  - id: tam
    type: u1
  - id: tamanho
    type: u1
  - id: corpo
    size: tamanho
"""
    nodes = _by_label(_apply(tmp_path, bytes([2, 5]) + bytes(10), text))
    assert nodes["corpo"][0]["ranges"] == [[2, 5]]


def test_unknown_feature_points_to_line_and_feature():
    text = "meta:\n  id: x\nseq:\n  - id: a\n    type: u1\n    process: xor(1)\n"
    with pytest.raises(KsyError) as err:
        validate_ksy(text)
    assert err.value.line == 6 and err.value.feature in ("process",)
    assert "linha 6" in str(err.value)


def test_unknown_name_at_runtime_points_to_the_field_line(tmp_path):
    text = "meta:\n  id: x\nseq:\n  - id: a\n    type: u1\n  - id: b\n    size: inexistente\n"
    with pytest.raises(KsyError) as err:
        _apply(tmp_path, bytes(4), text)
    assert err.value.line == 6
    assert "inexistente" in str(err.value)


MODELS = {row["id"]: row["source"] for row in models()}
HEAD = "meta:\n  id: x\n  endian: be\n"


def _values(builder: MapBuilder, name: str) -> list:
    return [n["value"] for n in builder.nodes if n["name"] == name]


def _elf(bits: int, order: str) -> bytes:
    """Executável mínimo: seções nula, .text e .shstrtab."""
    wide = bits == 64
    word = "Q" if wide else "I"
    names = b"\0.text\0.shstrtab\0"
    head_size, section_size = (64, 64) if wide else (52, 40)
    text_at, names_at = head_size, head_size + 4
    sections_at = names_at + len(names)
    head = b"\x7fELF" + bytes([2 if wide else 1, 1 if order == "<" else 2, 1, 3]) + bytes(8)
    head += struct.pack(order + "HHI3" + word + "I6H", 2, 0x3E, 1, 0, 0, sections_at, 0, head_size, 0, 0, section_size, 3, 2)

    def section(name, kind, at, size):
        return struct.pack(order + "II4" + word + "II2" + word, name, kind, 0, 0, at, size, 0, 0, 1, 0)

    table = section(0, 0, 0, 0) + section(1, 1, text_at, 4) + section(7, 3, names_at, len(names))
    return head + b"\x90\x90\x90\xc3" + names + table


@pytest.mark.parametrize(("bits", "order"), [(32, "<"), (64, "<"), (32, ">"), (64, ">")])
def test_elf_model_reads_both_sizes_and_byte_orders(tmp_path, bits, order):
    builder = _apply(tmp_path, _elf(bits, order), MODELS["elf"])
    assert not builder.partial, builder.stop_reason
    assert _values(builder, "nome") == ["", ".text", ".shstrtab"]
    code = [n for n in builder.nodes if n["name"] == "conteudo"][0]
    assert code["ranges"] == [[64 if bits == 64 else 52, 4]]


def test_jpeg_model_keeps_the_escaped_ff_inside_the_image(tmp_path):
    image = b"\x12\xff\x00\x34\xff\xd0\x56"
    data = b"\xff\xd8" + b"\xff\xfe\x00\x04oi" + b"\xff\xda\x00\x03\x00" + image + b"\xff\xd9"
    builder = _apply(tmp_path, data, MODELS["jpeg"])
    assert not builder.partial
    last = [n for n in builder.nodes if n["name"] == "dados_imagem"][-1]
    assert last["ranges"] == [[13, len(image) + 2]]


def test_every_model_is_valid_and_says_it_is_a_starting_point():
    assert set(MODELS) == {"amr", "bmp", "elf", "gif", "jpeg", "png", "wav"}
    for source in MODELS.values():
        validate_ksy(source)
        assert "para copiar e adaptar" in source


def test_wrong_signature_keeps_what_was_read_and_says_where_it_stopped(tmp_path):
    builder = _apply(tmp_path, b"RIFF\x08\0\0\0AVI LIST", MODELS["wav"])
    assert builder.partial
    assert "0x8" in builder.stop_reason and "tipo" in builder.stop_reason and "linha" in builder.stop_reason
    assert _values(builder, "tamanho") == [8]


def test_position_beyond_the_file_does_not_lose_the_rest(tmp_path):
    text = HEAD + "seq:\n  - id: a\n    type: u1\ninstances:\n  longe:\n    pos: 5000\n    type: u4\n"
    builder = _apply(tmp_path, b"\x07", text)
    assert _values(builder, "a") == [7]
    assert builder.partial and builder.stop_reason


def test_bits_enum_and_switch(tmp_path):
    text = HEAD + """seq:
  - id: alto
    type: b3
  - id: baixo
    type: b5
  - id: tipo
    type: u1
    enum: tipos
  - id: corpo
    type:
      switch-on: tipo
      cases:
        'tipos::curto': u2
        _: u4
enums:
  tipos:
    1: curto
"""
    builder = _apply(tmp_path, bytes([0b10100011, 1, 0x12, 0x34]), text)
    assert _values(builder, "alto") + _values(builder, "baixo") + _values(builder, "corpo") == [5, 3, 0x1234]
    assert _by_label(builder)["tipo"][0]["display"] == "1 · curto"


def test_repetition_that_does_not_advance_is_an_error(tmp_path):
    text = HEAD + "seq:\n  - id: nada\n    size: 0\n    repeat: eos\n"
    with pytest.raises(KsyError, match="não avança"):
        _apply(tmp_path, bytes(4), text)


def test_too_many_items_stop_with_a_reason(tmp_path):
    text = HEAD + "seq:\n  - id: b\n    type: u1\n    repeat: eos\n"
    builder = _apply(tmp_path, bytes(MAX_NODES + 10), text)
    assert len(builder.nodes) <= MAX_NODES
    assert builder.partial and NODE_LIMIT in builder.stop_reason


@pytest.mark.parametrize(
    "text",
    [
        "a: &x [1]\nb: [*x, *x]\n",
        HEAD + "seq:\n  - id: a\n    type: !!python/object/apply:os.system ['true']\n",
        HEAD + "  imports: [outro]\nseq: []\n",
        HEAD + "seq:\n  - id: a\n    size: \"__import__('os')\"\n",
        "[" * 5000,
    ],
)
def test_hostile_or_unsupported_text_is_refused(tmp_path, text):
    with pytest.raises(KsyError):
        _apply(tmp_path, bytes(8), text)


def test_isolated_run_returns_large_results_and_the_stop_reason(tmp_path):
    path = tmp_path / "grande.bin"
    path.write_bytes(bytes(MAX_NODES + 10))
    out = apply_template_isolated(path, HEAD + "seq:\n  - id: b\n    type: u1\n    repeat: eos\n", timeout=30)
    assert len(out["nodes"]) > 50_000
    assert out["partial"] and NODE_LIMIT in out["stop_reason"]


SCREEN = Path(__file__).resolve().parents[2] / "src" / "frontend" / "src" / "components" / "hex" / "ksy"


@pytest.mark.parametrize("size", [3, 12, 500])
def test_new_template_from_the_screen_works_on_any_file(tmp_path, size):
    builder = _apply(tmp_path, bytes(size), (SCREEN / "novo.ksy").read_text(encoding="utf-8"))
    assert builder.partial == (size < 12)


def test_guide_shown_on_the_screen_is_a_real_template(tmp_path):
    name = "ação".encode()
    blocks = b"\x01" + struct.pack("<H", 3) + b"abc" + b"\x02" + struct.pack("<HHHI", 4, 640, 480, 7) + b"\x00" + struct.pack("<H", 0)
    start = 4 + 1 + len(name) + 4
    data = b"DEMO" + bytes([len(name)]) + name + struct.pack("<I", start + len(blocks)) + blocks + struct.pack("<H", 99)
    builder = _apply(tmp_path, data, (SCREEN / "guia.ksy").read_text(encoding="utf-8"))
    assert not builder.partial, builder.stop_reason
    nodes = _by_label(builder)
    assert nodes["nome"][0]["value"] == "ação" and nodes["texto"][0]["value"] == "abc"
    assert (nodes["largura"][0]["value"], nodes["altura"][0]["value"], nodes["conferencia"][0]["value"]) == (640, 480, 7)
    assert nodes["total_no_indice"][0]["value"] == 99 and len(nodes["tipo"]) == 3
