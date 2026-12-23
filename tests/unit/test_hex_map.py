"""Testes do mapa binário da spec 17."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from forensics.binary_map.compare import compare_aligned
from forensics.binary_map.engine import build_map
from forensics.binary_map.patterns import identical_blocks, periodicity
from forensics.binary_map.search import SearchError, parse_hex_pattern, search_bytes, validate_regex
from forensics.binary_map.source import ByteSource
from forensics.binary_map.stats import entropy_blocks
from forensics.binary_map.templates.ksy import KsyError, apply_template, validate_ksy
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.values import scan_dates

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_coverage_sums_to_file_size_on_opus_and_mp3():
    for name in ("a.opus", "lixo.opus", "a.mp3", "trunc.mp3"):
        path = FIXTURES / name
        before = _sha(path)
        payload = build_map(path, name)
        total = sum(region["length"] for region in payload["coverage"])
        assert total == payload["file_size"] == path.stat().st_size
        assert payload["coverage_summary"]["complete"] is True
        assert _sha(path) == before


def test_opus_preskip_points_at_the_right_bytes():
    path = FIXTURES / "a.opus"
    payload = build_map(path, "a.opus")
    nodes = [node for node in payload["nodes"] if node["name"] == "pre_skip"]
    assert nodes, "pre-skip precisa existir no gabarito Opus"
    offset, length = nodes[0]["ranges"][0]
    assert length == 2
    raw = path.read_bytes()[offset:offset + 2]
    assert int.from_bytes(raw, "little") == nodes[0]["value"]


def test_ogg_packet_split_across_pages_keeps_two_ranges():
    path = FIXTURES / "cont.opus"
    payload = build_map(path, "cont.opus")
    split = [
        node
        for node in payload["nodes"]
        if node["type"] in ("ogg_packet", "struct") and len(node["ranges"]) >= 2
    ]
    assert split, "o fixture cont.opus deve ter pacote em duas páginas"
    covered = sum(length for _, length in split[0]["ranges"])
    assert covered > 0


def test_toc_bits_are_recorded():
    payload = build_map(FIXTURES / "a.opus", "a.opus")
    toc = [node for node in payload["nodes"] if node["name"] == "toc"]
    assert toc
    assert toc[0]["bits"]["length"] == 8


def test_trailing_opus_is_unknown_not_silent():
    payload = build_map(FIXTURES / "lixo.opus", "lixo.opus")
    unknown = sum(r["length"] for r in payload["coverage"] if r["status"] == "unknown")
    assert unknown > 0
    assert any(item["code"] == "OGG_TRAILING" for item in payload["findings"])


def test_entropy_constant_is_zero_and_random_is_near_reference():
    const = FIXTURES / "a.opus"
    # arquivo próprio, sem alterar fixture
    tmp = Path("/tmp/hex-entropy-const.bin")
    tmp.write_bytes(b"\x00" * 4096)
    with ByteSource(tmp) as src:
        blocks = entropy_blocks(src, 0, 4096, 4096)
    assert blocks["blocks"][0]["entropy"] == 0
    rnd = Path("/tmp/hex-entropy-rand.bin")
    rnd.write_bytes(bytes(range(256)) * 16)
    with ByteSource(rnd) as src:
        blocks = entropy_blocks(src, 0, 4096, 4096)
    assert blocks["random_reference"]["mean"] == 7.95
    assert blocks["blocks"][0]["entropy"] > 7.5
    del const


def test_periodicity_finds_37():
    path = Path("/tmp/hex-period-37.bin")
    record = bytes((i * 3) % 251 for i in range(37))
    path.write_bytes(record * 40)
    with ByteSource(path) as src:
        result = periodicity(src, 0, path.stat().st_size)
    assert result["period"] == 37


def test_identical_block_unaligned_is_confirmed(tmp_path):
    path = tmp_path / "hex-block.bin"
    blob = _noise(300, 1)
    needle = bytes(range(64))
    blob[10:74] = needle
    blob[200:264] = needle
    path.write_bytes(blob)
    with ByteSource(path) as src:
        result = identical_blocks(src, block=64)
    assert [(b["offsets"], b["length"]) for b in result["blocks"]] == [([10, 200], 64)]
    assert result["scanned"] == 300 and not result["partial"]
    # Sequência constante não é bloco repetido.
    flat = tmp_path / "constante.bin"
    flat.write_bytes(b"\x11" * 300)
    with ByteSource(flat) as src:
        result = identical_blocks(src, block=64)
    assert result["blocks"] == [] and result["uniform_skipped"] == 300 - 64 + 1


def _noise(n: int, seed: int) -> bytearray:
    import random

    return bytearray(random.Random(seed).randbytes(n))


def test_identical_blocks_cover_the_whole_large_file(tmp_path, monkeypatch):
    """A versão anterior parava em 200.000 resumos e respondia "nada" para o resto do arquivo."""
    import forensics.binary_map.patterns as patterns

    monkeypatch.setattr(patterns, "IDENTICAL_CHUNK", 1024 * 1024)
    size = 6 * 1024 * 1024
    blob = _noise(size, 3)
    copy = bytes(blob[1_000_000 : 1_000_000 + 4096])
    blob[5_500_000 : 5_500_000 + 4096] = copy
    path = tmp_path / "grande.bin"
    path.write_bytes(blob)
    progress = []
    with ByteSource(path) as src:
        result = identical_blocks(src, block=64, report=progress.append)
    assert result["scanned"] == size and result["step"] == 16
    # janelas de 64 com passo 16 dentro da cópia de 4.096 bytes viram um só trecho
    assert [(b["offsets"], b["length"]) for b in result["blocks"]] == [([1_000_000, 5_500_000], 4096)]
    assert progress[-1] == 1.0 and progress == sorted(progress)


def test_identical_blocks_find_copy_at_any_distance_in_large_file(tmp_path):
    """Janelas em posições fixas só viam cópias a distância múltipla do passo."""
    blob = _noise(3 * 1024 * 1024, 11)
    blob[2_900_003 : 2_900_003 + 2000] = blob[123_457 : 123_457 + 2000]
    path = tmp_path / "desalinhado.bin"
    path.write_bytes(blob)
    with ByteSource(path) as src:
        result = identical_blocks(src, block=64)
    assert result["step"] == 16 and (2_900_003 - 123_457) % 16 != 0
    assert [(b["offsets"], b["length"]) for b in result["blocks"]] == [([123_457, 2_900_003], 2000)]


def test_identical_blocks_say_partial_when_anchor_budget_ends(tmp_path, monkeypatch):
    import forensics.binary_map.patterns as patterns

    monkeypatch.setattr(patterns, "IDENTICAL_CHUNK", 64 * 1024)
    monkeypatch.setattr(patterns, "IDENTICAL_MAX_ANCHORS", 1000)
    path = tmp_path / "orcamento.bin"
    path.write_bytes(_noise(1024 * 1024, 2))
    with ByteSource(path) as src:
        result = identical_blocks(src, block=64)
    assert result["partial"] is True and 0 < result["scanned"] < 1024 * 1024


def test_identical_blocks_three_positions_and_separate_copies(tmp_path):
    blob = _noise(200_000, 9)
    blob[100_000:100_064] = blob[10_000:10_064]
    blob[150_000:150_064] = blob[10_000:10_064]
    blob[170_000:170_100] = blob[20_000:20_100]
    path = tmp_path / "tres.bin"
    path.write_bytes(blob)
    with ByteSource(path) as src:
        result = identical_blocks(src, block=64)
    assert [(b["offsets"], b["length"], b["positions"]) for b in result["blocks"]] == [
        ([20_000, 170_000], 100, 2),
        ([10_000, 100_000, 150_000], 64, 3),
    ]


def test_identical_blocks_merge_and_cancel(tmp_path):
    blob = _noise(300_000, 5)
    blob[200_000:210_000] = blob[50_000:60_000]
    path = tmp_path / "copia.bin"
    path.write_bytes(blob)
    with ByteSource(path) as src:
        result = identical_blocks(src, block=64)
        assert [(b["offsets"], b["length"]) for b in result["blocks"]] == [([50_000, 200_000], 10_000)]

        class Stop(Exception):
            pass

        def stop(_p):
            raise Stop()

        with pytest.raises(Stop):
            identical_blocks(src, block=64, report=stop)


def test_aligned_compare_reports_one_insertion():
    left = Path("/tmp/hex-cmp-a.bin")
    right = Path("/tmp/hex-cmp-b.bin")
    left.write_bytes(b"abcdef")
    right.write_bytes(b"abcXdef")
    with ByteSource(left) as a, ByteSource(right) as b:
        result = compare_aligned(a, b)
    assert result["partial"] is False
    assert len(result["changes"]) == 1
    assert result["changes"][0]["op"] == "insert"


def test_wildcard_search_crosses_read_block(tmp_path):
    path = tmp_path / "cross.bin"
    data = bytearray(b"\x00" * (1024 * 1024 + 8))
    data[1024 * 1024 - 1:1024 * 1024 + 2] = b"\xff\xd8\xff"
    path.write_bytes(data)
    pattern = parse_hex_pattern("FF ?? FF")
    with ByteSource(path) as src:
        result = search_bytes(src, pattern, 0, src.size)
    assert 1024 * 1024 - 1 in result["hits"]


def test_regex_outside_safe_subset_is_rejected():
    with pytest.raises(SearchError):
        validate_regex("(a+)+")
    validate_regex("OpusHead")


def test_ksy_unsupported_feature_fails_before_reading():
    text = """
meta:
  id: ruim
seq:
  - id: corpo
    size: 4
    process: zlib
"""
    with pytest.raises(KsyError, match="não suportado"):
        validate_ksy(text)


def test_ksy_reads_declared_fields(tmp_path):
    path = tmp_path / "sample.bin"
    path.write_bytes(b"GRVX" + (12).to_bytes(4, "little") + b"abcd")
    text = """
meta:
  id: gravador
  endian: le
seq:
  - id: assinatura
    contents: GRVX
  - id: tamanho
    type: u4
"""
    with ByteSource(path) as src:
        builder = MapBuilder(src.size)
        apply_template(src, text, builder)
    names = {node["name"] for node in builder.nodes}
    assert "assinatura" in names
    assert "tamanho" in names
    tamanho = next(node for node in builder.nodes if node["name"] == "tamanho")
    assert tamanho["value"] == 12


def test_date_scan_declares_cap(tmp_path):
    path = tmp_path / "dates.bin"
    path.write_bytes((1_700_000_000).to_bytes(4, "little") + b"\x00" * 16)
    with ByteSource(path) as src:
        result = scan_dates(
            src,
            0,
            src.size,
            datetime(2020, 1, 1, tzinfo=timezone.utc),
            datetime(2030, 1, 1, tzinfo=timezone.utc),
        )
    assert result["cap_bytes"] == 64 * 1024 * 1024
    assert any(hit["candidate"] for hit in result["hits"])


def test_generated_readers_cover_png_zip_json(tmp_path):
    png = tmp_path / "a.png"
    # PNG mínimo inválido de propósito não: assinatura + IHDR curto ainda deve somar cobertura
    import struct, zlib
    def chunk(kind, data):
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b""))
    payload = build_map(png, "a.png")
    assert sum(r["length"] for r in payload["coverage"]) == png.stat().st_size

    zpath = tmp_path / "a.zip"
    import zipfile
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("a.txt", "oi")
    payload = build_map(zpath, "a.zip")
    assert sum(r["length"] for r in payload["coverage"]) == zpath.stat().st_size

    jpath = tmp_path / "a.json"
    jpath.write_text('{"a": 1}', encoding="utf-8")
    payload = build_map(jpath, "a.json")
    assert payload["format"] == "json"
    assert sum(r["length"] for r in payload["coverage"]) == jpath.stat().st_size


def test_sha256_unchanged_after_map():
    from forensics.binary_map.source import ByteSource
    path = FIXTURES / "a.opus"
    with ByteSource(path) as src:
        before = src.sha256()
    build_map(path, "a.opus")
    with ByteSource(path) as src:
        assert src.sha256() == before


def test_number_search_and_structural_grammar(tmp_path):
    from forensics.binary_map.search import SearchError, parse_structural, search_number
    from forensics.binary_map.source import ByteSource
    path = tmp_path / "n.bin"
    path.write_bytes(b"\x00\x00\x34\x12xxxx\x34\x12")
    with ByteSource(path) as src:
        hits = search_number(src, 0x1234, 2, "little", 0, src.size)
    assert 2 in hits["hits"]
    parse_structural('pre_skip = 312')
    try:
        parse_structural("pre_skip === 1")
        raised = False
    except SearchError:
        raised = True
    assert raised


def test_template_isolated_reads_and_timeout(tmp_path):
    from forensics.binary_map.templates.isolated import apply_template_isolated
    from forensics.binary_map.templates.ksy import KsyError
    path = tmp_path / "t.bin"
    path.write_bytes(b"OggS" + b"\x00" * 32)
    source = "meta:\n  id: demo\n  endian: le\nseq:\n  - id: assinatura\n    contents: OggS\n"
    applied = apply_template_isolated(path, source, timeout=20)
    assert applied["nodes"]
    hostile = tmp_path / "hostil.bin"
    hostile.write_bytes(b"\x01" * (2 * 1024 * 1024))
    slow = "meta:\n  id: hostil\n  endian: le\nseq:\n  - id: b\n    type: u1\n    repeat: eos\n"
    try:
        apply_template_isolated(hostile, slow, timeout=0.05)
        timed = False
    except KsyError as exc:
        timed = "tempo" in str(exc)
    assert timed


def test_inspector_values_are_json_safe(tmp_path):
    import json
    import math
    from forensics.binary_map.values import inspect_at
    path = tmp_path / "nan.bin"
    path.write_bytes(b"\xff" * 16)
    with ByteSource(path) as src:
        payload = inspect_at(src, 0)
    json.dumps(payload)
    for order in ("little", "big"):
        for key in ("f32", "f64"):
            value = payload[order].get(key)
            assert value is None or math.isfinite(value)


def test_proof_contains_hash_offset_and_template_fields(tmp_path):
    from forensics.binary_map.proof import proof_text, write_png
    text = proof_text(
        filename="a.opus",
        sha256="abc",
        offset=4,
        data=b"OggS",
        reader_version="1.0.0",
        truncated=True,
    )
    assert "sha256: abc" in text
    assert "offset: 4" in text
    assert "template: nenhum" in text
    assert "versao_template: nenhum" in text
    assert "corte:" in text
    png = tmp_path / "q.png"
    write_png(png, text)
    assert png.read_bytes().startswith(b"\x89PNG")
