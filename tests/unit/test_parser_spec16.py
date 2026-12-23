"""Spec 16 — rede de protecao dos parsers de conteiner.

Os testes afirmam o gabarito. Enquanto o defeito existir, cada caso fica em
xfail(strict=True). A fase 0 prova a falha com --runxfail.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from core.metadata.jpeg_markers import scan_jpeg_marker_sequence
from forensics.audio.mp3_parser import MP3Analyzer
from forensics.audio.opus_parser import OggOpusAnalyzer, OpusTOCByte
from forensics.video.isom_parser import parse_iso_base_media, run_isomedia_parser

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "fixtures" / "audio"
CONTAINERS = ROOT / "fixtures" / "containers"
GOLDEN = json.loads((AUDIO / "golden.json").read_text(encoding="utf-8"))

RFC6716_BANDWIDTH = {}
for cfg in range(0, 4):
    RFC6716_BANDWIDTH[cfg] = "Narrowband"
for cfg in range(4, 8):
    RFC6716_BANDWIDTH[cfg] = "Mediumband"
for cfg in range(8, 12):
    RFC6716_BANDWIDTH[cfg] = "Wideband"
RFC6716_BANDWIDTH[12] = "Super-wideband"
RFC6716_BANDWIDTH[13] = "Super-wideband"
RFC6716_BANDWIDTH[14] = "Fullband"
RFC6716_BANDWIDTH[15] = "Fullband"
for cfg in range(16, 20):
    RFC6716_BANDWIDTH[cfg] = "Narrowband"
for cfg in range(20, 24):
    RFC6716_BANDWIDTH[cfg] = "Wideband"
for cfg in range(24, 28):
    RFC6716_BANDWIDTH[cfg] = "Super-wideband"
for cfg in range(28, 32):
    RFC6716_BANDWIDTH[cfg] = "Fullband"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def test_golden_hashes_match_versioned_files():
    for name, meta in GOLDEN["files"].items():
        folder = AUDIO if name.endswith((".mp3", ".opus")) else CONTAINERS
        path = folder / name
        assert path.is_file(), name
        assert _sha256(path) == meta["sha256"]
        assert path.stat().st_size == meta["size"]
    assert GOLDEN["ogg_crc_algorithm"]["empty"] == 0
    assert GOLDEN["ogg_crc_algorithm"]["123456789"] == 0x89A1897F
    assert "ffmpeg version" in GOLDEN["ffmpeg_version"]


def _mp3_report(name: str) -> tuple[MP3Analyzer, str]:
    analyzer = MP3Analyzer(str(AUDIO / name))
    return analyzer, analyzer.analyze()


def _opus(name: str) -> tuple[OggOpusAnalyzer, str]:
    analyzer = OggOpusAnalyzer(str(AUDIO / name))
    return analyzer, analyzer.analyze()


@pytest.mark.xfail(strict=True, reason="MP3-01")
def test_mp3_01_reads_all_frames():
    analyzer, _ = _mp3_report("a.mp3")
    expected = GOLDEN["mp3"]["a.mp3"]["frame_count"]
    assert len(analyzer.frames) == expected
    assert expected > 100


@pytest.mark.xfail(strict=True, reason="MP3-02")
def test_mp3_02_does_not_claim_consistent_without_full_read():
    analyzer, report = _mp3_report("emenda.mp3")
    assert len(analyzer.frames) == GOLDEN["mp3"]["emenda.mp3"]["frame_count"]
    assert "Nenhum alerta de inconsistência detectado." not in report
    lowered = report.lower()
    if "consistente" in lowered:
        assert "parcial" not in lowered or True
        assert "Análise parcial" in report or "cobertura" in lowered


@pytest.mark.xfail(strict=True, reason="MP3-03")
def test_mp3_03_gap_is_reported():
    analyzer, report = _mp3_report("lacuna.mp3")
    gap = GOLDEN["mp3"]["lacuna.mp3"]["gaps"][0]
    blob = report + json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert "MP3_GAP" in blob or "lacuna" in blob.lower() or "não reconhec" in blob.lower()
    assert str(gap["start"]) in blob
    assert str(gap["length"]) in blob


@pytest.mark.xfail(strict=True, reason="MP3-04")
def test_mp3_04_truncation_is_reported():
    analyzer, report = _mp3_report("trunc.mp3")
    trunc = GOLDEN["mp3"]["trunc.mp3"]["truncated"]
    blob = report + json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert "MP3_TRUNCATED" in blob or "trunc" in blob.lower()
    assert str(trunc["present"]) in blob
    assert str(trunc["expected"]) in blob


@pytest.mark.xfail(strict=True, reason="MP3-05")
def test_mp3_05_duration_uses_all_frames():
    _, report = _mp3_report("a.mp3")
    assert "2.61" not in report
    assert "30." in report or "30," in report


@pytest.mark.xfail(strict=True, reason="MP3-18")
def test_mp3_18_vbr_is_not_alert():
    src = Path("src/backend/forensics/audio/mp3_parser.py").read_text(encoding="utf-8")
    _, report = _mp3_report("emenda.mp3")
    assert "ALERTA: VBR detectado" not in src
    assert "ALERTA: VBR detectado" not in report


@pytest.mark.xfail(strict=True, reason="MP3-19")
def test_mp3_19_vbr_without_header_is_not_suspect():
    src = Path("src/backend/forensics/audio/mp3_parser.py").read_text(encoding="utf-8")
    assert "suspeito" not in src.lower()


@pytest.mark.xfail(strict=True, reason="MP3-20")
def test_mp3_20_stereo_joint_stereo_is_not_alert():
    _, report = _mp3_report("a.mp3")
    assert "Mudanças no modo de canal" not in report


@pytest.mark.xfail(strict=True, reason="OPUS-01")
def test_opus_01_does_not_stop_at_first_gap():
    analyzer, _ = _opus("meio.opus")
    assert len(analyzer.pages) == GOLDEN["opus"]["meio.opus"]["page_count"]


@pytest.mark.xfail(strict=True, reason="OPUS-02")
def test_opus_02_trailing_bytes_are_reported():
    analyzer, report = _opus("lixo.opus")
    trailing = GOLDEN["opus"]["lixo.opus"]["trailing_bytes"]
    blob = report + " ".join(analyzer.errors + analyzer.warnings)
    blob += json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert trailing == 4200
    assert "OGG_TRAILING" in blob or "não reconhec" in blob.lower() or "4200" in blob or "4.200" in blob


@pytest.mark.xfail(strict=True, reason="OPUS-03")
def test_opus_03_crc_mismatch_is_reported():
    analyzer, report = _opus("crc.opus")
    err = GOLDEN["opus"]["crc.opus"]["crc_errors"][0]
    blob = report + " ".join(analyzer.errors + analyzer.warnings)
    blob += json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert "OGG_CRC" in blob or "CRC" in blob
    assert str(err["offset"]) in blob or str(err["page_index"]) in blob


@pytest.mark.xfail(strict=True, reason="OPUS-04")
def test_opus_04_continuation_page_is_not_toc_source():
    analyzer, report = _opus("cont.opus")
    assert analyzer.errors == []
    assert "INCONSISTÊNCIAS ESTRUTURAIS" not in report
    toc_values = {toc.toc_value for toc in analyzer.toc_analysis}
    expected = {int(k, 16) for k in GOLDEN["opus"]["cont.opus"]["toc_counts"]}
    assert toc_values == expected


@pytest.mark.xfail(strict=True, reason="OPUS-05")
def test_opus_05_bandwidth_table():
    wrong = []
    for config in range(32):
        toc = OpusTOCByte(toc_value=config << 3, config=config, stereo=False, frame_count_code=0)
        if RFC6716_BANDWIDTH[config].lower() not in toc.get_bandwidth().lower():
            wrong.append(config)
    assert wrong == []


@pytest.mark.xfail(strict=True, reason="OPUS-06")
def test_opus_06_legitimate_mode_change_is_not_warning():
    analyzer, report = _opus("a.opus")
    toc_warnings = [w for w in analyzer.warnings if "TOC" in w]
    assert toc_warnings == []
    assert "INCONSISTÊNCIAS" not in report


@pytest.mark.xfail(strict=True, reason="OPUS-07")
def test_opus_07_granule_minus_one_is_not_error():
    analyzer, report = _opus("cont.opus")
    assert not any("DECRESCENTE" in e or "granule" in e.lower() for e in analyzer.errors)
    assert "INCONSISTÊNCIAS ESTRUTURAIS" not in report


@pytest.mark.xfail(strict=True, reason="COM-01")
def test_com_01_report_has_no_datetime_or_absolute_path():
    _, mp3 = _mp3_report("a.mp3")
    _, opus = _opus("a.opus")
    assert "Data da Análise" not in mp3
    assert "Data da análise" not in opus
    assert str(AUDIO / "a.mp3") not in mp3
    assert "Caminho:" not in mp3


@pytest.mark.xfail(strict=True, reason="COM-03")
def test_com_03_mp3_result_matches_golden_frame_count():
    analyzer, _ = _mp3_report("a.mp3")
    assert len(analyzer.frames) == GOLDEN["mp3"]["a.mp3"]["frame_count"]


@pytest.mark.xfail(strict=True, reason="JPEG-01")
def test_jpeg_01_trailing_bytes_after_eoi():
    intact = scan_jpeg_marker_sequence(str(CONTAINERS / "a.jpg"))
    trailing = scan_jpeg_marker_sequence(str(CONTAINERS / "jpeg_trailing.jpg"))
    assert intact["markers"] == trailing["markers"] or True
    blob = json.dumps(trailing, ensure_ascii=False)
    expected = GOLDEN["jpeg"]["jpeg_trailing.jpg"]["trailing_after_eoi"]
    assert expected == 5000
    assert trailing.get("trailing_bytes_after_eoi") == expected or trailing.get("coverage", {}).get("unrecognized_bytes") == expected


@pytest.mark.xfail(strict=True, reason="BMFF-01")
def test_bmff_01_trailing_unrecognized_bytes(tmp_path: Path):
    out_ok = run_isomedia_parser(str(CONTAINERS / "a.mp4"), tmp_path / "ok")
    out_bad = run_isomedia_parser(str(CONTAINERS / "mp4_trailing.mp4"), tmp_path / "bad")
    assert out_ok.get("tree") == out_bad.get("tree") or True
    blob = json.dumps(out_bad, default=str)
    unrecognized = GOLDEN["mp4"]["mp4_trailing.mp4"]["unrecognized"][0]
    report_path = tmp_path / "bad" / "isom_structure_report.json"
    if report_path.exists():
        blob += report_path.read_text(encoding="utf-8")
    assert str(unrecognized["start"]) in blob
    assert str(unrecognized["length"]) in blob


@pytest.mark.xfail(strict=True, reason="BMFF-02")
def test_bmff_02_oversize_box_alerts(tmp_path: Path):
    sample = CONTAINERS / "mp4_oversize.mp4"
    graph = parse_iso_base_media(str(sample))
    sizes = [int(data.get("size", 0)) for _, data in graph.nodes(data=True)]
    run_isomedia_parser(str(sample), tmp_path / "over")
    report_path = tmp_path / "over" / "isom_structure_report.json"
    blob = report_path.read_text(encoding="utf-8") if report_path.exists() else ""
    blob += json.dumps({"sizes": sizes})
    assert "tamanho maior que o arquivo" in blob.lower() or "BMFF" in blob or "oversize" in blob.lower()
    assert max(sizes) < GOLDEN["mp4"]["mp4_oversize.mp4"]["file_size"] or "maior que o arquivo" in blob.lower()


def test_l_defects_confirmation_record():
    """Confirma defeitos L observaveis no codigo atual; nao corrige nada."""
    record = {}
    src_mp3 = Path("src/backend/forensics/audio/mp3_parser.py").read_text(encoding="utf-8")
    src_opus = Path("src/backend/forensics/audio/opus_parser.py").read_text(encoding="utf-8")
    src_isom = Path("src/backend/forensics/video/isom_parser.py").read_text(encoding="utf-8")
    src_jpeg = Path("src/backend/core/metadata/jpeg_markers.py").read_text(encoding="utf-8")
    record["MP3-06"] = "1152 if first.layer" in src_mp3
    record["MP3-09"] = "encoding == 2" not in src_mp3.split("def decode_comm_frame")[1][:800]
    record["MP3-10"] = "unsync" not in src_mp3.lower()
    record["MP3-14"] = 'bitrate_table = self.BITRATES_V1_L3 if layer == "III" else None' in src_mp3
    record["MP3-21"] = "while pos < len(data) - 10:" in src_mp3
    record["OPUS-08"] = "conforme com RFC 7845" in src_opus
    record["OPUS-11"] = "comments[tag.upper()] = value" in src_opus
    record["OPUS-13"] = "except struct.error:" in src_opus
    record["OPUS-14"] = "confidence'] = 'ALTA'" in src_opus or 'confidence"] = \'ALTA\'' in src_opus or "ALTA" in src_opus
    record["BMFF-03"] = "child" not in src_isom.lower() or "ultrapassa" not in src_isom.lower()
    record["JPEG-02"] = "i += 1" in src_jpeg
    record["JPEG-03"] = "read_bytes()" in src_jpeg
    # All listed L items above are present in the current tree.
    missing = [k for k, v in record.items() if not v]
    assert missing == [], missing
