"""Leitores do painel hexadecimal contra gabaritos (pacote do painel e spec 16)."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest

from forensics.binary_map.engine import build_map

ROOT = Path(__file__).resolve().parents[1] / "fixtures"
HEX = ROOT / "hex"
AUDIO = ROOT / "audio"
CONTAINERS = ROOT / "containers"
GABARITO = json.loads((HEX / "gabarito.json").read_text(encoding="utf-8"))
GOLDEN = json.loads((AUDIO / "golden.json").read_text(encoding="utf-8"))


def _unknown(payload: dict) -> int:
    return payload["coverage_summary"]["bytes"]["unknown"]


@pytest.mark.parametrize("name", ["gravacao_integra.opus", "gravacao_alterada.opus"])
def test_gabarito_opus(name):
    path = HEX / name
    expected = GABARITO[name]
    payload = build_map(path, name)
    assert payload["evidence_sha256"] == expected["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert payload["file_size"] == expected["tamanho"]
    assert payload["summary"]["pages"] == expected["paginas"]
    assert payload["summary"]["audio_units"] == expected["pacotes_audio"]
    assert _unknown(payload) == expected["nao_identificado"]
    got = {item["code"]: item for item in payload["findings"]}
    assert sorted(got) == sorted(item["codigo"] for item in expected["achados"])
    for item in expected["achados"]:
        found = got[item["codigo"]]
        if item["codigo"] == "OGG_CRC":
            assert found["ranges"] == [[item["offset"], item["tamanho"]]]
            assert found["data"]["pagina"] == item["pagina"]
            assert found["data"]["gravado"] == item["gravado"]
            assert found["data"]["calculado"] == item["calculado"]
        elif item["codigo"] == "OPUS_REPEAT":
            assert found["data"]["pacotes"] == item["pacotes"]
            assert found["data"]["primeiro_offset"] == item["primeiro_offset"]
            assert found["data"]["segundo_offset"] == item["segundo_offset"]
            assert found["data"]["tempos_s"] == item["tempos_s"]
            starts = sorted(start for start, _ in found["ranges"])
            assert starts == [item["primeiro_offset"], item["segundo_offset"]]
        else:
            assert found["ranges"] == [[item["offset"], item["tamanho"]]]
    pre = next(node for node in payload["nodes"] if node["name"] == "pre_skip")
    assert pre["ranges"] == [[GABARITO["pre_skip"]["offset"], GABARITO["pre_skip"]["tamanho"]]]
    assert pre["value"] == GABARITO["pre_skip"]["valor"]


def test_opus_nodes_carry_category_help_and_time():
    payload = build_map(HEX / "gravacao_alterada.opus", "gravacao_alterada.opus")
    by_label = {}
    for node in payload["nodes"]:
        by_label.setdefault(node["label"], node)
    assert by_label["Pre-skip"]["category"] == "header"
    assert by_label["Pre-skip"]["display"] == "312 amostras (6,5 ms)"
    assert by_label["Pre-skip"]["help"]
    assert by_label["Pre-skip"]["spec_ref"] == "RFC 7845, seção 5.1"
    assert by_label["Vendor"]["category"] == "metadata"
    assert by_label["Tabela de segmentos"]["category"] == "segment"
    assert by_label["TOC"]["category"] == "codec"
    assert by_label["Áudio comprimido"]["status"] == "opaque"
    crc = [n for n in payload["nodes"] if n["label"] == "CRC" and n["status"] == "invalid"]
    assert len(crc) == 1 and crc[0]["category"] == "invalid" and crc[0]["has_finding"]
    packet = by_label["Pacote 400"]
    assert packet["time"] == pytest.approx(8.0)
    assert packet["display"].startswith("0:08,00")
    assert len(payload["units"]) == 751


def _ogg_pages(data: bytes) -> list[dict]:
    pages, offset = [], 0
    while offset < len(data):
        count = data[offset + 26]
        segments = data[offset + 27 : offset + 27 + count]
        body_at = offset + 27 + count
        end = body_at + sum(segments)
        pages.append({"offset": offset, "header": bytearray(data[offset:body_at]), "body": data[body_at:end]})
        offset = end
    return pages


def _ogg_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else crc << 1
            crc &= 0xFFFFFFFF
    return crc


def test_equidistant_copies_with_other_audio_between_are_one_high_repeat(tmp_path):
    # Página 5 (pacotes 150..199) copiada sobre as páginas 9 e 13: passo regular, áudio diferente entre elas.
    pages = _ogg_pages((HEX / "gravacao_integra.opus").read_bytes())
    source = pages[5]
    for target in (9, 13):
        page = pages[target]
        assert page["header"][26] == source["header"][26]
        page["header"][27:] = source["header"][27:]
        page["body"] = source["body"]
    out = bytearray()
    first_packet = []
    for n, page in enumerate(pages):
        header = page["header"]
        header[22:26] = b"\0\0\0\0"
        header[22:26] = struct.pack("<I", _ogg_crc(bytes(header) + page["body"]))
        if n in (5, 9, 13):
            first_packet.append(len(out) + len(header))
        out += header + page["body"]
    path = tmp_path / "copia_equidistante.opus"
    path.write_bytes(bytes(out))

    payload = build_map(path, path.name)
    assert [(f["code"], f["severity"]) for f in payload["findings"]] == [("OPUS_REPEAT", "high")]
    repeat = payload["findings"][0]
    starts = sorted(start for start, _length in repeat["ranges"])
    assert starts == first_packet
    assert repeat["data"]["pacotes"] == 50
    assert not [f for f in payload["findings"] if f["code"] == "OPUS_PERIODIC"]


def test_integra_has_no_repeat_and_silence_is_ignored():
    payload = build_map(HEX / "gravacao_integra.opus", "gravacao_integra.opus")
    assert not [item for item in payload["findings"] if item["code"] == "OPUS_REPEAT"]


@pytest.mark.parametrize("name", ["a.opus", "lixo.opus", "crc.opus", "meio.opus", "cont.opus"])
def test_spec16_opus_golden_on_panel(name):
    expected = GOLDEN["opus"][name]
    payload = build_map(AUDIO / name, name)
    summary = payload["summary"]
    assert payload["evidence_sha256"] == expected["sha256"]
    assert summary["pages"] == expected["page_count"]
    assert summary["audio_units"] == expected["audio_packet_count"]
    assert summary["duration_granule_s"] == pytest.approx(expected["duration_seconds"], abs=1e-6)
    assert summary["pre_skip"] == expected["pre_skip"]
    assert summary["crc_errors"] == len(expected["crc_errors"])
    gaps = sorted([f["ranges"][0] for f in payload["findings"] if f["code"] in ("OGG_GAP", "OGG_TRAILING")])
    assert gaps == sorted([[g["start"], g["length"]] for g in expected["gaps"]])
    assert _unknown(payload) == sum(g["length"] for g in expected["gaps"])
    # Lista completa: cada "high" vem do golden; o resto só pode ser padrão periódico informativo.
    high = [(code, ranges) for code, severity, ranges in _findings(payload) if severity == "high"]
    assert sorted(high) == sorted(_opus_expected_high(expected))
    others = {(code, severity) for code, severity, _ in _findings(payload) if severity != "high"}
    assert others <= {("OPUS_PERIODIC", "info")}


def _findings(payload: dict) -> list[tuple[str, str, list]]:
    return [(f["code"], f["severity"], f["ranges"]) for f in payload["findings"]]


def _opus_expected_high(expected: dict) -> list[tuple[str, list]]:
    # O campo CRC fica 22 bytes depois do início da página (RFC 3533, seção 6).
    out = [("OGG_CRC", [[err["offset"] + 22, 4]]) for err in expected["crc_errors"]]
    for gap in expected["gaps"]:
        trailing = gap["start"] + gap["length"] == expected["file_size"]
        out.append(("OGG_TRAILING" if trailing else "OGG_GAP", [[gap["start"], gap["length"]]]))
    return out


def _mp3_expected(expected: dict) -> list[tuple[str, str, list]]:
    out = [("MP3_GAP", "high", [[gap["start"], gap["length"]]]) for gap in expected["gaps"]]
    splice = expected.get("id3_midstream")
    if splice:
        resume = splice["start"] + splice["length"]
        out.append(("MP3_ID3_MIDSTREAM", "high", [[splice["start"], splice["length"]]]))
        # O arquivo emendado traz o próprio quadro Info logo após a tag.
        out.append(("MP3_XING_MIDSTREAM", "high", [[resume, 208]]))
    if expected.get("param_change"):
        out.append(("MP3_PARAM_CHANGE", "high", [[splice["start"] + splice["length"], 208]]))
    if expected["truncated"]:
        cut = expected["truncated"]
        out.append(("MP3_TRUNCATED", "medium", [[cut["offset"], cut["present"]]]))
    if expected["audio_frame_count"] != MP3_XING_DECLARED_FRAMES:
        out += [("MP3_XING_COUNT", "medium", []), ("MP3_XING_BYTES", "medium", [])]
    if expected["gaps"]:
        # O quadro anterior à lacuna perde o quadro seguinte que o confirmaria.
        out.append(("MP3_UNCONFIRMED", "medium", [[expected["gaps"][0]["start"] - 418, 418]]))
    return out


# Os quatro MP3 do spec 16 partem do mesmo a.mp3, cujo Xing declara 1150 quadros.
MP3_XING_DECLARED_FRAMES = 1150


@pytest.mark.parametrize("name", ["a.mp3", "emenda.mp3", "trunc.mp3", "lacuna.mp3"])
def test_spec16_mp3_golden_on_panel(name):
    expected = GOLDEN["mp3"][name]
    payload = build_map(AUDIO / name, name)
    summary = payload["summary"]
    assert payload["evidence_sha256"] == expected["sha256"]
    assert summary["frames"] == expected["frame_count"]
    assert summary["audio_units"] == expected["audio_frame_count"]
    assert summary["duration_s"] == pytest.approx(expected["duration_structural"], abs=1e-5)
    assert summary["gaps"] == expected["gaps"]
    assert summary["truncated"] == expected["truncated"]
    assert sorted(_findings(payload)) == sorted(_mp3_expected(expected))


def test_mp3_mpeg2_frames_are_identified():
    payload = build_map(AUDIO / "emenda.mp3", "emenda.mp3")
    assert _unknown(payload) == 0
    versions = {n["value"] for n in payload["nodes"] if n["label"] == "Cabeçalho do quadro"}
    assert "MPEG 1 camada III" in versions and "MPEG 2 camada III" in versions


def test_mp3_gap_does_not_hide_the_rest():
    payload = build_map(AUDIO / "lacuna.mp3", "lacuna.mp3")
    percent = payload["coverage_summary"]["percent"]["unknown"]
    assert percent < 1.0
    assert [f for f in payload["findings"] if f["code"] == "MP3_GAP"][0]["ranges"] == [[20105, 512]]
    assert not [f for f in payload["findings"] if f["code"] == "GEN_UNKNOWN"]


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _full(kind: bytes, payload: bytes) -> bytes:
    return _box(kind, b"\x00\x00\x00\x00" + payload)


def _mp4(sizes_in_table: list[int], payload_sizes: list[int]) -> bytes:
    ftyp = _box(b"ftyp", b"isom" + b"\x00\x00\x02\x00" + b"isom")
    data = b"".join(bytes([i + 1]) * size for i, size in enumerate(payload_sizes))
    mdat = _box(b"mdat", data)
    chunk = len(ftyp) + 8
    stsz = _full(b"stsz", struct.pack(">II", 0, len(sizes_in_table)) + b"".join(struct.pack(">I", s) for s in sizes_in_table))
    stsc = _full(b"stsc", struct.pack(">IIII", 1, 1, len(sizes_in_table), 1))
    stco = _full(b"stco", struct.pack(">II", 1, chunk))
    stts = _full(b"stts", struct.pack(">III", 1, len(sizes_in_table), 1000))
    stbl = _box(b"stbl", stts + stsc + stsz + stco)
    minf = _box(b"minf", stbl)
    mdhd = _full(b"mdhd", struct.pack(">IIII", 0, 0, 25000, 1000 * len(sizes_in_table)) + b"\x55\xc4\x00\x00")
    hdlr = _full(b"hdlr", b"\x00\x00\x00\x00vide" + b"\x00" * 12 + b"video\x00")
    trak = _box(b"trak", _box(b"mdia", mdhd + hdlr + minf))
    moov = _box(b"moov", trak)
    return ftyp + mdat + moov


def test_mp4_legit_has_no_unreferenced(tmp_path):
    path = tmp_path / "legit.mp4"
    path.write_bytes(_mp4([100, 120, 80], [100, 120, 80]))
    payload = build_map(path, "legit.mp4")
    assert payload["coverage_summary"]["bytes"]["unreferenced"] == 0
    assert not [f for f in payload["findings"] if f["code"] == "GEN_UNREFERENCED"]
    assert payload["summary"]["tracks"][0]["samples"] == 3
    assert [u["time"] for u in payload["units"]] == pytest.approx([0, 0.04, 0.08])


def test_tu_hex_011_sample_outside_table_is_unreferenced(tmp_path):
    path = tmp_path / "fora.mp4"
    path.write_bytes(_mp4([100, 120], [100, 120, 80]))
    payload = build_map(path, "fora.mp4")
    assert payload["coverage_summary"]["bytes"]["unreferenced"] == 80
    found = [f for f in payload["findings"] if f["code"] == "GEN_UNREFERENCED"]
    assert len(found) == 1
    assert found[0]["ranges"][0][1] == 80


def test_spec16_mp4_boxes_on_panel():
    for name in ("a.mp4", "mp4_trailing.mp4", "mp4_oversize.mp4"):
        expected = GOLDEN["mp4"][name]
        payload = build_map(CONTAINERS / name, name)
        assert payload["coverage_summary"]["bytes"]["unreferenced"] == 0
        assert _unknown(payload) == sum(item["length"] for item in expected["unrecognized"])


def test_jpeg_segments_have_valued_fields(tmp_path):
    from PIL import Image

    image = Image.new("RGB", (64, 48), (200, 30, 30))
    exif = Image.Exif()
    exif[0x010F] = "Fabricante X"
    exif[0x0132] = "2024:01:02 03:04:05"
    path = tmp_path / "e.jpg"
    image.save(path, exif=exif.tobytes(), quality=90)
    payload = build_map(path, "e.jpg")
    labels = {node["label"]: node for node in payload["nodes"]}
    for label in ("APP1 (Exif)", "SOF0 (Baseline)", "DQT", "DHT", "SOS", "Dados comprimidos"):
        assert label in labels, label
    assert labels["Altura"]["value"] == 48
    assert labels["Largura"]["value"] == 64
    assert labels["Fabricante"]["value"] == "Fabricante X"
    assert labels["Data e hora"]["value"] == "2024:01:02 03:04:05"
    assert any(node["label"] == "Valores (zigue-zague)" for node in payload["nodes"])
    assert _unknown(payload) == 0


def test_spec16_jpeg_trailing_on_panel():
    for name in ("a.jpg", "jpeg_trailing.jpg"):
        expected = GOLDEN["jpeg"][name]
        payload = build_map(CONTAINERS / name, name)
        assert payload["summary"]["eoi_offset"] == expected["last_eoi_offset"]
        assert payload["summary"]["trailing_after_eoi"] == expected["trailing_after_eoi"]
        assert _unknown(payload) == expected["trailing_after_eoi"]


def test_coverage_summary_reports_every_status():
    payload = build_map(HEX / "gravacao_alterada.opus", "gravacao_alterada.opus")
    summary = payload["coverage_summary"]
    assert set(summary["percent"]) == {"field", "opaque", "padding", "unreferenced", "unknown", "invalid"}
    assert summary["percent"]["unknown"] == pytest.approx(100 * 616 / 31790, abs=1e-3)
    assert summary["bytes"]["invalid"] == 4
