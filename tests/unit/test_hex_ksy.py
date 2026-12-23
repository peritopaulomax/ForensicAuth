"""Subconjunto Kaitai do painel: -fa-start, -fa-repeat, _index, nomes e linha do erro."""

from __future__ import annotations

from pathlib import Path

import pytest

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource
from forensics.binary_map.templates.ksy import MAX_REPEAT, KsyError, apply_template, validate_ksy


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
    assert [n["ranges"] for n in nodes["parte"]] == [[[0, 1]], [[1, 2]], [[3, 3]]]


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
