"""Agrupamento de repetições estruturais: cópia isolada, padrão periódico e teto."""

from __future__ import annotations

from forensics.binary_map.patterns import structural_repeat, unit_key

FRAME_S = 0.02


def _units(contents: list[bytes]) -> list[dict]:
    out, offset = [], 0
    for index, content in enumerate(contents):
        out.append(
            {
                "offset": offset,
                "end": offset + len(content),
                "time": index * FRAME_S,
                "duration": FRAME_S,
                "node_id": index,
                **unit_key(content),
            }
        )
        offset += len(content)
    return out


def _unique(n: int, start: int = 0) -> list[bytes]:
    return [f"pacote-{start + i:06d}".encode() for i in range(n)]


def test_isolated_copy_is_one_copy_with_both_positions():
    body = _unique(400)
    body[250:300] = body[50:100]
    found = structural_repeat(_units(body))
    assert found["periodic"] == [] and not found["limit_reached"]
    assert len(found["copies"]) == 1
    copy = found["copies"][0]
    assert copy["count"] == 50 and copy["first_index"] == 50 and copy["second_index"] == 250
    assert len(copy["occurrences"]) == 2


def test_periodic_signal_is_one_informative_pattern():
    cycle = _unique(10)
    body = _unique(30, start=1000) + cycle * 40 + _unique(30, start=2000)
    found = structural_repeat(_units(body))
    assert found["copies"] == []
    assert len(found["periodic"]) == 1
    pattern = found["periodic"][0]
    assert pattern["period_units"] == 10 and pattern["repetitions"] == 40
    assert abs(pattern["period_s"] - 0.2) < 1e-9 and pattern["partial"] is False


def test_adjacent_duplicate_stays_a_copy():
    body = _unique(100)
    body[40:60] = body[20:40]
    found = structural_repeat(_units(body))
    assert found["periodic"] == [] and len(found["copies"]) == 1
    assert found["copies"][0]["count"] == 20


def test_chained_copies_of_the_same_stretch_are_one_finding():
    body = _unique(600)
    piece = body[10:40]
    body[200:230] = piece
    body[470:500] = piece
    found = structural_repeat(_units(body))
    assert found["periodic"] == []
    assert len(found["copies"]) == 1
    assert [occ["offset"] for occ in found["copies"][0]["occurrences"]] == [
        unit["offset"] for unit in (_units(body)[10], _units(body)[200], _units(body)[470])
    ]


def test_equidistant_copies_with_different_content_between_are_a_copy():
    body = _unique(400)
    piece = body[0:8]
    for start in (100, 200, 300):
        body[start : start + 8] = piece
    found = structural_repeat(_units(body))
    assert found["periodic"] == []
    assert len(found["copies"]) == 1
    assert [occ["count"] for occ in found["copies"][0]["occurrences"]] == [8, 8, 8, 8]


def test_short_piece_with_signal_period_far_from_the_signal_is_a_copy():
    cycle = _unique(10)
    body = cycle * 30 + _unique(400, start=5000)
    body[500:505] = body[400:405]
    body[510:515] = body[400:405]
    found = structural_repeat(_units(body))
    assert len(found["periodic"]) == 1 and found["periodic"][0]["partial"] is False
    assert len(found["copies"]) == 1


def test_short_pieces_next_to_the_signal_with_same_period_are_partial():
    cycle = _unique(10)
    lead = _unique(40, start=5000)
    lead[20:25] = lead[30:35] = cycle[0:5]
    body = lead + cycle * 30
    units = _units(body)
    found = structural_repeat(units)
    assert found["copies"] == []
    assert min(item["start"]["offset"] for item in found["periodic"]) == units[20]["offset"]


def test_short_pieces_chained_up_to_the_signal_are_partial():
    cycle = _unique(10)
    lead = _unique(60, start=5000)
    # 25..30 volta em 35..40; 41..46 volta em 51..56, a 4 pacotes do sinal que começa em 60.
    lead[35:40] = lead[25:30]
    lead[51:56] = lead[41:46]
    found = structural_repeat(_units(lead + cycle * 30))
    assert found["copies"] == []
    assert sorted(item["partial"] for item in found["periodic"]) == [False, True]


def test_long_copy_in_periodic_file_is_still_a_copy():
    cycle = _unique(10)
    tail = _unique(300, start=5000)
    body = cycle * 30 + tail
    body[500:540] = tail[0:40]
    found = structural_repeat(_units(body))
    assert len(found["periodic"]) == 1
    assert len(found["copies"]) == 1 and found["copies"][0]["count"] == 40


def test_limit_is_reported():
    body = _unique(2000)
    for k in range(30):
        body[1000 + k * 20 : 1000 + k * 20 + 5] = body[k * 20 : k * 20 + 5]
    found = structural_repeat(_units(body), limit=10)
    assert len(found["copies"]) == 10
    assert found["limit_reached"] is True
