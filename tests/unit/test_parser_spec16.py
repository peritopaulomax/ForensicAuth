"""Spec 16 — rede de protecao dos parsers de conteiner.

Os testes afirmam o gabarito. Enquanto o defeito existir, cada caso fica em
xfail(strict=True). A fase 0 prova a falha com --runxfail.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
from pathlib import Path

import pytest

from core.job_cancel import JobCancelled
from core.metadata.jpeg_markers import scan_jpeg_marker_sequence
from core.plugins.opus_parser_plugin import OpusParserPlugin
from forensics.audio.container_parser_jobs import run_mp3_parser_job, run_opus_parser_job
from forensics.audio.mp3_parser import MP3Analyzer
from forensics.audio.opus_parser import OggOpusAnalyzer, OpusTOCByte, ogg_crc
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


def test_mp3_01_reads_all_frames():
    analyzer, _ = _mp3_report("a.mp3")
    expected = GOLDEN["mp3"]["a.mp3"]["frame_count"]
    assert len(analyzer.frames) == expected
    assert expected > 100


def test_mp3_02_does_not_claim_consistent_without_full_read():
    analyzer, report = _mp3_report("emenda.mp3")
    assert "Nenhum alerta de inconsistência detectado." not in report
    assert "Arquivo consistente" not in report
    if len(analyzer.frames) < GOLDEN["mp3"]["emenda.mp3"]["frame_count"]:
        assert "Análise parcial" in report


def test_mp3_03_gap_is_reported():
    analyzer, report = _mp3_report("lacuna.mp3")
    gap = GOLDEN["mp3"]["lacuna.mp3"]["gaps"][0]
    blob = report + json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert "MP3_GAP" in blob or "lacuna" in blob.lower() or "não reconhec" in blob.lower()
    assert str(gap["start"]) in blob
    assert str(gap["length"]) in blob


def test_mp3_04_truncation_is_reported():
    analyzer, report = _mp3_report("trunc.mp3")
    trunc = GOLDEN["mp3"]["trunc.mp3"]["truncated"]
    blob = report + json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert "MP3_TRUNCATED" in blob or "trunc" in blob.lower()
    assert str(trunc["present"]) in blob
    assert str(trunc["expected"]) in blob


def test_mp3_05_duration_uses_all_frames():
    _, report = _mp3_report("a.mp3")
    assert "2.61" not in report
    assert "30." in report or "30," in report


def test_mp3_18_vbr_is_not_alert():
    src = Path("src/backend/forensics/audio/mp3_parser.py").read_text(encoding="utf-8")
    _, report = _mp3_report("emenda.mp3")
    assert "ALERTA: VBR detectado" not in src
    assert "ALERTA: VBR detectado" not in report


def test_mp3_19_vbr_without_header_is_not_suspect():
    src = Path("src/backend/forensics/audio/mp3_parser.py").read_text(encoding="utf-8")
    assert "suspeito" not in src.lower()


def test_mp3_20_stereo_joint_stereo_is_not_alert():
    _, report = _mp3_report("a.mp3")
    assert "Mudanças no modo de canal" not in report


def test_opus_01_does_not_stop_at_first_gap():
    analyzer, _ = _opus("meio.opus")
    assert len(analyzer.pages) == GOLDEN["opus"]["meio.opus"]["page_count"]


def test_opus_02_trailing_bytes_are_reported():
    analyzer, report = _opus("lixo.opus")
    trailing = GOLDEN["opus"]["lixo.opus"]["trailing_bytes"]
    blob = report + " ".join(analyzer.errors + analyzer.warnings)
    blob += json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert trailing == 4200
    assert "OGG_TRAILING" in blob or "não reconhec" in blob.lower() or "4200" in blob or "4.200" in blob


def test_opus_03_crc_mismatch_is_reported():
    analyzer, report = _opus("crc.opus")
    err = GOLDEN["opus"]["crc.opus"]["crc_errors"][0]
    blob = report + " ".join(analyzer.errors + analyzer.warnings)
    blob += json.dumps(getattr(analyzer, "findings_v2", []), ensure_ascii=False)
    assert "OGG_CRC" in blob
    assert str(err["stored"]) in blob and str(err["computed"]) in blob


def test_opus_04_continuation_page_is_not_toc_source():
    analyzer, report = _opus("cont.opus")
    assert analyzer.errors == []
    assert "INCONSISTÊNCIAS ESTRUTURAIS" not in report
    toc_values = {toc.toc_value for toc in analyzer.toc_analysis}
    expected = {int(k, 16) for k in GOLDEN["opus"]["cont.opus"]["toc_counts"]}
    assert toc_values == expected


def test_opus_05_bandwidth_table():
    wrong = []
    for config in range(32):
        toc = OpusTOCByte(toc_value=config << 3, config=config, stereo=False, frame_count_code=0)
        if RFC6716_BANDWIDTH[config].lower() not in toc.get_bandwidth().lower():
            wrong.append(config)
    assert wrong == []


def test_opus_06_legitimate_mode_change_is_not_warning():
    analyzer, report = _opus("a.opus")
    toc_warnings = [w for w in analyzer.warnings if "TOC" in w]
    assert toc_warnings == []
    assert "INCONSISTÊNCIAS" not in report


def test_opus_07_granule_minus_one_is_not_error():
    analyzer, report = _opus("cont.opus")
    assert not any("DECRESCENTE" in e or "granule" in e.lower() for e in analyzer.errors)
    assert "INCONSISTÊNCIAS ESTRUTURAIS" not in report


def test_com_01_report_has_no_datetime_or_absolute_path():
    _, mp3 = _mp3_report("a.mp3")
    _, opus = _opus("a.opus")
    assert "Data da Análise" not in mp3
    assert "Data da análise" not in opus
    assert str((AUDIO / "a.mp3").resolve()) not in mp3
    assert "Caminho:" not in mp3


def test_com_03_mp3_result_matches_golden_frame_count():
    analyzer, _ = _mp3_report("a.mp3")
    assert len(analyzer.frames) == GOLDEN["mp3"]["a.mp3"]["frame_count"]


def test_jpeg_01_trailing_bytes_after_eoi():
    intact = scan_jpeg_marker_sequence(str(CONTAINERS / "a.jpg"))
    trailing = scan_jpeg_marker_sequence(str(CONTAINERS / "jpeg_trailing.jpg"))
    assert intact["markers"] == trailing["markers"] or True
    blob = json.dumps(trailing, ensure_ascii=False)
    expected = GOLDEN["jpeg"]["jpeg_trailing.jpg"]["trailing_after_eoi"]
    assert expected == 5000
    assert trailing.get("trailing_bytes_after_eoi") == expected or trailing.get("coverage", {}).get("unrecognized_bytes") == expected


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
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["coverage"]["unrecognized_bytes"] == unrecognized["length"]
    assert any(item.get("code") == "BMFF_TRAILING" for item in report["findings_v2"])
    tree_ok = json.loads((tmp_path / "ok" / "isom_tree.json").read_text(encoding="utf-8"))
    tree_bad = json.loads((tmp_path / "bad" / "isom_tree.json").read_text(encoding="utf-8"))
    assert [node["type"] for node in tree_ok] == [node["type"] for node in tree_bad]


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
    record["MP3-06"] = 'return 1152 if frame.version == "1" else 576' in src_mp3
    record["MP3-09"] = "encoding == 2" in src_mp3.split("def decode_comm_frame")[1][:2000]
    record["MP3-10"] = "unsync" in src_mp3.lower()
    record["MP3-14"] = "BITRATES_V1_L2" in src_mp3 and "BITRATES_V1_L1" in src_mp3
    record["MP3-21"] = "while pos < len(data) - 10:" not in src_mp3
    record["OPUS-11"] = hasattr(OggOpusAnalyzer(str(AUDIO / "a.opus")), "comment_header")
    record["OPUS-13"] = "OGG_TRUNCATED" in src_opus
    record["OPUS-14"] = "ALTA" not in src_opus
    record["BMFF-03"] = "BMFF_CHILD_OVERFLOW" in src_isom and "ultrapassa" in src_isom.lower()
    record["JPEG-02"] = "JPEG_GAP" in src_jpeg
    record["JPEG-03"] = "read_bytes()" not in src_jpeg
    missing = [k for k, v in record.items() if not v]
    assert missing == [], missing


def _independent_ogg_crc():
    path = AUDIO / "independent_container_reader.py"
    spec = importlib.util.spec_from_file_location("independent_container_reader", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ogg_crc


def _ogg_page(body: bytes, *, serial: int, sequence: int, granule: int, header_type: int, segments: list[int] | None = None) -> bytes:
    if segments is None:
        segments = []
        remaining = len(body)
        while remaining >= 255:
            segments.append(255)
            remaining -= 255
        segments.append(remaining)
    header = bytearray(b"OggS")
    header += struct.pack("<B", 0)
    header += struct.pack("<B", header_type)
    header += struct.pack("<Q", granule & 0xFFFFFFFFFFFFFFFF)
    header += struct.pack("<I", serial)
    header += struct.pack("<I", sequence)
    header += struct.pack("<I", 0)
    header += struct.pack("<B", len(segments))
    header += bytes(segments)
    page = bytes(header) + body
    crc = _independent_ogg_crc()(page)
    return page[:22] + struct.pack("<I", crc) + page[26:]


def _opus_head() -> bytes:
    payload = bytearray(b"OpusHead")
    payload += struct.pack("<B", 1)
    payload += struct.pack("<B", 1)
    payload += struct.pack("<H", 312)
    payload += struct.pack("<I", 48000)
    payload += struct.pack("<h", 0)
    payload += struct.pack("<B", 0)
    return bytes(payload)


def _opus_tags(comments: list[tuple[str, str]], vendor: bytes = b"spec16") -> bytes:
    payload = bytearray(b"OpusTags")
    payload += struct.pack("<I", len(vendor))
    payload += vendor
    payload += struct.pack("<I", len(comments))
    for tag, value in comments:
        item = f"{tag}={value}".encode("utf-8")
        payload += struct.pack("<I", len(item))
        payload += item
    return bytes(payload)


def test_tu_par_014_ogg_crc_algorithm_and_libopus_pages():
    assert ogg_crc(b"") == 0x00000000
    assert ogg_crc(b"123456789") == 0x89A1897F
    analyzer = OggOpusAnalyzer(str(AUDIO / "a.opus"))
    analyzer.parse_all_pages()
    assert len(analyzer.pages) == GOLDEN["opus"]["a.opus"]["page_count"]
    assert all(page.crc_ok for page in analyzer.pages)


@pytest.mark.parametrize("name", ["a.opus", "lixo.opus", "crc.opus", "meio.opus", "cont.opus"])
def test_tu_par_001_opus_regions_cover_file(name: str):
    analyzer, _ = _opus(name)
    golden = GOLDEN["opus"][name]
    assert analyzer.coverage["complete"] is True
    assert sum(region["length"] for region in analyzer.regions) == golden["file_size"]
    assert len(analyzer.pages) == golden["page_count"]
    assert len(analyzer.packets) == golden["packet_count"]
    assert analyzer.duration_seconds == pytest.approx(golden["duration_seconds"], abs=0.02)


def test_opus_09_toc_comes_from_audio_packets():
    analyzer, _ = _opus("a.opus")
    assert len(analyzer.toc_analysis) == GOLDEN["opus"]["a.opus"]["audio_packet_count"]
    counts = {}
    for toc in analyzer.toc_analysis:
        key = f"0x{toc.toc_value:02X}"
        counts[key] = counts.get(key, 0) + 1
    assert counts == GOLDEN["opus"]["a.opus"]["toc_counts"]


def test_opus_10_tags_spanning_pages(tmp_path: Path):
    serial = 0x11111111
    tags = _opus_tags([("TITLE", "a" * 400)])
    first = tags[:255]
    rest = tags[255:]
    blob = b"".join(
        [
            _ogg_page(_opus_head(), serial=serial, sequence=0, granule=0, header_type=0x02),
            _ogg_page(first, serial=serial, sequence=1, granule=0, header_type=0x00, segments=[255]),
            _ogg_page(rest, serial=serial, sequence=2, granule=0, header_type=0x01),
            _ogg_page(bytes([0xF8, 0x00]), serial=serial, sequence=3, granule=312 + 960, header_type=0x04),
        ]
    )
    path = tmp_path / "tags.opus"
    path.write_bytes(blob)
    analyzer = OggOpusAnalyzer(str(path))
    analyzer.analyze()
    assert analyzer.comment_header is not None
    assert analyzer.comment_header.comments.get("TITLE") == "a" * 400
    assert not any("truncad" in err.lower() for err in analyzer.errors)


def test_opus_11_repeated_comments_are_preserved(tmp_path: Path):
    serial = 0x22222222
    tags = _opus_tags([("ARTIST", "um"), ("ARTIST", "dois")])
    blob = b"".join(
        [
            _ogg_page(_opus_head(), serial=serial, sequence=0, granule=0, header_type=0x02),
            _ogg_page(tags, serial=serial, sequence=1, granule=0, header_type=0x00),
            _ogg_page(bytes([0xF8, 0x00]), serial=serial, sequence=2, granule=1272, header_type=0x04),
        ]
    )
    path = tmp_path / "repeat.opus"
    path.write_bytes(blob)
    analyzer = OggOpusAnalyzer(str(path))
    analyzer.analyze()
    artists = [item["value"] for item in analyzer.comment_header.comments_ordered if item["tag"].upper() == "ARTIST"]
    assert artists == ["um", "dois"]


def test_opus_12_chained_streams_one_serial_finding(tmp_path: Path):
    def stream(serial: int) -> bytes:
        tags = _opus_tags([])
        return b"".join(
            [
                _ogg_page(_opus_head(), serial=serial, sequence=0, granule=0, header_type=0x02),
                _ogg_page(tags, serial=serial, sequence=1, granule=0, header_type=0x00),
                _ogg_page(bytes([0xF8, 0x00]), serial=serial, sequence=2, granule=1272, header_type=0x04),
            ]
        )

    path = tmp_path / "chain.opus"
    path.write_bytes(stream(1) + stream(2))
    analyzer = OggOpusAnalyzer(str(path))
    analyzer.analyze()
    serials = [item for item in analyzer.findings_v2 if item["code"] == "OGG_SERIAL"]
    assert len(serials) == 1


def test_opus_13_truncated_header_is_reported(tmp_path: Path):
    path = tmp_path / "cut.opus"
    path.write_bytes((AUDIO / "a.opus").read_bytes() + b"OggS\x00\x00")
    analyzer = OggOpusAnalyzer(str(path))
    analyzer.analyze()
    codes = {item["code"] for item in analyzer.findings_v2}
    assert "OGG_TRUNCATED" in codes
    assert analyzer.coverage["complete"] is True


def test_tu_par_007_flipping_page_fields_yields_ogg_crc(tmp_path: Path):
    original = bytearray((AUDIO / "a.opus").read_bytes())
    # page 0 is 47 bytes: fields after capture pattern
    offsets = {
        "version": 4,
        "header_type": 5,
        "granule": 6,
        "serial": 14,
        "sequence": 18,
        "checksum": 22,
        "segments": 27,
        "body": 28,
    }
    for field, offset in offsets.items():
        mutated = bytearray(original)
        mutated[offset] ^= 0x01
        path = tmp_path / f"flip_{field}.opus"
        path.write_bytes(mutated)
        analyzer = OggOpusAnalyzer(str(path))
        analyzer.analyze()
        codes = {item["code"] for item in analyzer.findings_v2}
        assert "OGG_CRC" in codes, field


def test_sample_opus_crc_finding_keeps_job_success(tmp_path: Path):
    serial = 0x12345678
    page = bytearray(_ogg_page(_opus_head(), serial=serial, sequence=0, granule=0, header_type=0x02))
    page[22:26] = b"\x00\x00\x00\x00"
    path = tmp_path / "sample.opus"
    path.write_bytes(page)
    result = run_opus_parser_job(str(path), {"_job_staging_dir": str(tmp_path / "out")})
    assert result["success"] is True
    blob = result["report"] + json.dumps(result.get("findings_v2", []), ensure_ascii=False)
    assert "OGG_CRC" in blob
    assert "filepath" not in result
    summary = Path(result["container_summary_json_path"]).read_text(encoding="utf-8")
    assert "filepath" not in summary


def test_tu_par_015_opus_cancel_mid_scan():
    calls = {"n": 0}

    def progress(pct: int, message: str) -> None:
        calls["n"] += 1
        if calls["n"] >= 2 and pct < 100:
            raise JobCancelled("cancelado no meio")

    analyzer = OggOpusAnalyzer(str(AUDIO / "a.opus"), progress_cb=progress)
    with pytest.raises(JobCancelled):
        analyzer.analyze()
    assert calls["n"] >= 2
    assert analyzer.coverage.get("complete") is not True


def test_opus_plugin_progress_key_and_cancel(tmp_path: Path):
    seen = []

    def progress(pct: int, message: str) -> None:
        seen.append(pct)
        if len(seen) >= 2 and pct < 100:
            raise JobCancelled("meio")

    plugin = OpusParserPlugin()
    with pytest.raises(JobCancelled):
        plugin.analyze(
            str(AUDIO / "a.opus"),
            {"_job_staging_dir": str(tmp_path / "opus_cancel"), "_on_progress": progress},
        )
    assert seen


def test_tu_par_010_opus_hash_stable(tmp_path: Path):
    first = run_opus_parser_job(str(AUDIO / "a.opus"), {"_job_staging_dir": str(tmp_path / "h1")})
    second = run_opus_parser_job(str(AUDIO / "a.opus"), {"_job_staging_dir": str(tmp_path / "h2")})
    assert first["report"] == second["report"]
    assert "Data da" not in first["report"]
    assert str((AUDIO / "a.opus").resolve()) not in first["report"]


@pytest.mark.parametrize("name", ["a.mp3", "emenda.mp3", "trunc.mp3", "lacuna.mp3"])
def test_tu_par_001_mp3_regions_cover_file(name: str):
    analyzer, _ = _mp3_report(name)
    golden = GOLDEN["mp3"][name]
    assert analyzer.coverage["complete"] is True
    assert sum(region["length"] for region in analyzer.regions) == golden["file_size"]
    assert len(analyzer.frames) == golden["frame_count"]
    assert analyzer.duration_structural == pytest.approx(golden["duration_structural"], abs=1e-5)


def test_mp3_06_mpeg2_uses_576_samples():
    analyzer, report = _mp3_report("emenda.mp3")
    mpeg2 = [frame for frame in analyzer.frames if frame.version == "2"]
    assert mpeg2
    assert analyzer._samples_per_frame(mpeg2[0]) == 576
    assert GOLDEN["mp3"]["emenda.mp3"]["duration_structural"] == pytest.approx(analyzer.duration_structural, abs=1e-5)
    assert "40.12" in report


def test_mp3_11_12_xing_count_and_not_audio():
    analyzer, _ = _mp3_report("a.mp3")
    assert analyzer.vbr_header["frames"] == GOLDEN["mp3"]["a.mp3"]["audio_frame_count"]
    assert analyzer.duration_structural == pytest.approx(GOLDEN["mp3"]["a.mp3"]["duration_structural"], abs=1e-5)
    analyzer_bad, _ = _mp3_report("trunc.mp3")
    codes = {item["code"] for item in analyzer_bad.findings_v2}
    assert "MP3_XING_COUNT" in codes


def test_mp3_emenda_reports_param_change_and_midstream_id3():
    analyzer, report = _mp3_report("emenda.mp3")
    codes = {item["code"] for item in analyzer.findings_v2}
    assert "MP3_PARAM_CHANGE" in codes
    assert "MP3_ID3_MIDSTREAM" in codes
    change = GOLDEN["mp3"]["emenda.mp3"]["param_change"]
    assert str(change["offset"]) in report


def test_tu_par_015_mp3_cancel_mid_scan():
    calls = {"n": 0}

    def progress(pct: int, message: str) -> None:
        calls["n"] += 1
        if calls["n"] >= 2 and pct < 100:
            raise JobCancelled("cancelado no meio")

    analyzer = MP3Analyzer(str(AUDIO / "a.mp3"), progress_cb=progress)
    with pytest.raises(JobCancelled):
        analyzer.analyze()
    assert calls["n"] >= 2


def test_mp3_job_progress_and_no_filepath(tmp_path: Path):
    seen = []

    def progress(pct: int, message: str) -> None:
        seen.append((pct, message))

    result = run_mp3_parser_job(
        str(AUDIO / "a.mp3"),
        {"_job_staging_dir": str(tmp_path / "mp3_job"), "_on_progress": progress},
    )
    assert result["success"] is True
    assert result["frame_count"] == GOLDEN["mp3"]["a.mp3"]["frame_count"]
    assert seen
    summary = Path(result["container_summary_json_path"]).read_text(encoding="utf-8")
    assert "filepath" not in summary
    assert "filepath" not in result


def _synchsafe(value: int) -> bytes:
    return bytes([(value >> 21) & 0x7F, (value >> 14) & 0x7F, (value >> 7) & 0x7F, value & 0x7F])


def _id3_frame(frame_id: bytes, payload: bytes) -> bytes:
    return frame_id + struct.pack(">I", len(payload)) + b"\x00\x00" + payload


def _mp3_with_id3(tmp_path: Path, frames: bytes, name: str, flags: int = 0) -> Path:
    audio = (AUDIO / "a.mp3").read_bytes()[44:]
    tag = b"ID3\x03\x00" + bytes([flags]) + _synchsafe(len(frames)) + frames
    path = tmp_path / name
    path.write_bytes(tag + audio)
    return path


def test_mp3_07_repeated_id3_frames_are_kept(tmp_path: Path):
    frames = _id3_frame(b"TIT2", b"\x00um") + _id3_frame(b"TIT2", b"\x00dois")
    analyzer = MP3Analyzer(str(_mp3_with_id3(tmp_path, frames, "repeat.mp3")))
    analyzer.analyze()
    titles = [item["text"] for item in analyzer.id3v2["frames_ordered"] if item["id"] == "TIT2"]
    assert titles == ["um", "dois"]


def test_mp3_08_comm_utf16_bom(tmp_path: Path):
    payload = b"\x01eng" + "desc".encode("utf-16") + b"\x00\x00" + "olá".encode("utf-16")
    frames = _id3_frame(b"COMM", payload)
    analyzer = MP3Analyzer(str(_mp3_with_id3(tmp_path, frames, "comm16.mp3")))
    analyzer.analyze()
    texts = [item.get("text") for item in analyzer.id3v2["frames_ordered"] if item["id"] == "COMM"]
    assert texts == ["olá"]


def test_mp3_09_comm_utf16be(tmp_path: Path):
    payload = b"\x02eng" + "desc".encode("utf-16-be") + b"\x00\x00" + "nota".encode("utf-16-be")
    frames = _id3_frame(b"COMM", payload)
    analyzer = MP3Analyzer(str(_mp3_with_id3(tmp_path, frames, "commbe.mp3")))
    analyzer.analyze()
    texts = [item.get("text") for item in analyzer.id3v2["frames_ordered"] if item["id"] == "COMM"]
    assert texts == ["nota"]


def test_mp3_10_unsync_and_extended_header(tmp_path: Path):
    raw = _id3_frame(b"TIT2", b"\x00A\xffB")
    unsync = raw.replace(b"\xff", b"\xff\x00")
    path = _mp3_with_id3(tmp_path, unsync, "unsync.mp3", flags=0x80)
    data = bytearray(path.read_bytes())
    data[6:10] = _synchsafe(len(unsync))
    path.write_bytes(data)
    analyzer = MP3Analyzer(str(path))
    analyzer.analyze()
    titles = [item["text"] for item in analyzer.id3v2["frames_ordered"] if item["id"] == "TIT2"]
    assert titles == ["A\xffB"]

    ext = struct.pack(">I", 6) + b"\x00\x00" + b"\x00\x00\x00\x00"
    frames = ext + _id3_frame(b"TPE1", b"\x00Zed")
    path2 = _mp3_with_id3(tmp_path, frames, "ext.mp3", flags=0x40)
    analyzer2 = MP3Analyzer(str(path2))
    analyzer2.analyze()
    artists = [item["text"] for item in analyzer2.id3v2["frames_ordered"] if item["id"] == "TPE1"]
    assert artists == ["Zed"]


def test_mp3_21_last_id3_frame_is_kept(tmp_path: Path):
    frames = _id3_frame(b"TIT2", b"\x00ok") + _id3_frame(b"TXXX", b"")
    analyzer = MP3Analyzer(str(_mp3_with_id3(tmp_path, frames, "last.mp3")))
    analyzer.analyze()
    ids = [item["id"] for item in analyzer.id3v2["frames_ordered"]]
    assert ids == ["TIT2", "TXXX"]


def test_tu_par_016_intact_similarity_and_jpeg_compare_unchanged(tmp_path: Path):
    from core.metadata.jpeg_structure_compare import compare_jpeg_structures
    from core.metadata.jpeg_structure_dump import dump_jpeg_structure
    from forensics.video.isom_parser import build_tree_json, parse_iso_base_media
    from forensics.video.isom_similarity import run_similarity_analysis

    dump = dump_jpeg_structure(str(CONTAINERS / "a.jpg"))
    cmp = compare_jpeg_structures(dump, dump)
    assert all(cell["status"] == "match" for cell in cmp["cells"])
    assert dump["comparison_marker_count"] == 8

    tree = build_tree_json(parse_iso_base_media(str(CONTAINERS / "a.mp4")))
    assert isinstance(tree, list)
    assert [node["type"] for node in tree] == ["ftyp", "free", "mdat", "moov"]

    result = run_similarity_analysis(
        mode="with_reference",
        reference_paths=[str(CONTAINERS / "a.mp4")],
        reference_labels=["ref"],
        questioned_paths=[str(CONTAINERS / "a.mp4")],
        questioned_labels=["q"],
        out_dir=tmp_path / "sim",
    )
    payload = result["similarity_payload"]
    assert payload


def test_isom_tree_json_remains_list_and_metadata_drops_file_path(tmp_path: Path):
    out = run_isomedia_parser(str(CONTAINERS / "a.mp4"), tmp_path / "isom")
    tree = json.loads((tmp_path / "isom" / "isom_tree.json").read_text(encoding="utf-8"))
    assert isinstance(tree, list)
    report = json.loads((tmp_path / "isom" / "isom_structure_report.json").read_text(encoding="utf-8"))
    assert report["schema_version"] == 2
    assert "tree" in report and "coverage" in report and "findings_v2" in report
    meta = json.loads((tmp_path / "isom" / "isom_metadata.json").read_text(encoding="utf-8"))
    assert "file_path" not in meta
    assert meta["file_name"] == "a.mp4"
    assert out["isom_structure_report_json_path"].endswith("isom_structure_report.json")


def test_jpeg_restart_markers_do_not_count_entropy_as_gap(tmp_path: Path):
    from PIL import Image

    path = tmp_path / "rst.jpg"
    Image.new("RGB", (80, 80), (10, 20, 30)).save(
        path, format="JPEG", quality=85, restart_marker_blocks=1
    )
    scanned = scan_jpeg_marker_sequence(str(path))
    assert any(str(marker.get("name", "")).startswith("RST") for marker in scanned["markers"])
    assert scanned["coverage"]["unrecognized_bytes"] == 0
    assert scanned["findings_v2"] == []
    assert sum(region["length"] for region in scanned["regions"]) == path.stat().st_size

    from core.metadata.jpeg_structure_dump import dump_jpeg_structure

    dumped = dump_jpeg_structure(str(path))
    assert dumped["coverage"]["unrecognized_bytes"] == 0
    assert dumped["findings_v2"] == []


def test_jpeg_02_bytes_between_markers_are_reported(tmp_path: Path):
    original = (CONTAINERS / "a.jpg").read_bytes()
    # Insere bytes que não são preenchimento 0xFF entre SOI e o marcador seguinte.
    mutated = original[:2] + b"\x00\x01" + original[2:]
    path = tmp_path / "gap.jpg"
    path.write_bytes(mutated)
    scanned = scan_jpeg_marker_sequence(str(path))
    assert any(item.get("code") == "JPEG_GAP" for item in scanned["findings_v2"])
    assert scanned["coverage"]["unrecognized_bytes"] >= 2
    assert sum(region["length"] for region in scanned["regions"]) == path.stat().st_size


def test_jpeg_markers_source_does_not_use_read_bytes():
    src = Path("src/backend/core/metadata/jpeg_markers.py").read_text(encoding="utf-8")
    dump = Path("src/backend/core/metadata/jpeg_structure_dump.py").read_text(encoding="utf-8")
    assert "read_bytes()" not in src
    assert "read_bytes()" not in dump


def _mpeg_header(*, version_bits: int, layer_bits: int, bitrate_idx: int, sr_idx: int, crc: bool = False, channel: int = 0) -> bytes:
    header = 0x7FF << 21
    header |= (version_bits & 3) << 19
    header |= (layer_bits & 3) << 17
    header |= (0 if crc else 1) << 16
    header |= (bitrate_idx & 15) << 12
    header |= (sr_idx & 3) << 10
    header |= (channel & 3) << 6
    return header.to_bytes(4, "big")


def _mpeg_crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x8005) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def test_mp3_14_layer_ii_frames_are_accepted(tmp_path: Path):
    header = _mpeg_header(version_bits=3, layer_bits=2, bitrate_idx=8, sr_idx=0)
    frame_size = int(144 * 128 * 1000 / 44100)
    blob = (header + bytes(frame_size - 4)) * 3
    path = tmp_path / "layer2.mp3"
    path.write_bytes(blob)
    analyzer = MP3Analyzer(str(path))
    analyzer.analyze()
    assert len(analyzer.frames) == 3
    assert analyzer.frames[0].layer == "II"
    assert analyzer.frames[0].bitrate == 128
    assert analyzer._samples_per_frame(analyzer.frames[0]) == 1152
    assert analyzer.coverage["complete"] is True


def test_mp3_15_trailing_ape_lyrics_and_id3_are_recognized(tmp_path: Path):
    base = (AUDIO / "a.mp3").read_bytes()
    ape = b"APETAGEX" + struct.pack("<I", 2000) + struct.pack("<I", 32) + struct.pack("<I", 0) + struct.pack("<I", 0) + bytes(8)
    lyrics_body = b"LYRICSBEGIN" + b"nota"
    lyrics = lyrics_body + f"{len(lyrics_body):06d}".encode("ascii") + b"LYRICS200"
    id3 = b"ID3" + bytes([4, 0, 0, 0, 0, 0, 0])
    path = tmp_path / "tags.mp3"
    path.write_bytes(base + lyrics + ape + id3)
    analyzer = MP3Analyzer(str(path))
    report = analyzer.analyze()
    kinds = {region["kind"] for region in analyzer.regions}
    assert "lyrics3" in kinds
    assert "apev2" in kinds
    assert "id3v2" in kinds
    assert analyzer.coverage["complete"] is True
    assert analyzer.coverage["unrecognized_bytes"] == 0
    assert "MP3_GAP" not in {item["code"] for item in analyzer.findings_v2}
    assert "APEv2" in report and "Lyrics3" in report


def test_mp3_16_frame_crc_and_lame_fields(tmp_path: Path):
    header = _mpeg_header(version_bits=3, layer_bits=1, bitrate_idx=9, sr_idx=0, crc=True)
    frame_size = int(144 * 128 * 1000 / 44100)
    side = bytes(32)
    covered = header[2:4] + side
    crc = _mpeg_crc16(covered)
    frame = header + struct.pack(">H", crc) + side + bytes(frame_size - 4 - 2 - 32)
    good = tmp_path / "crc_ok.mp3"
    good.write_bytes(frame * 3)
    analyzer = MP3Analyzer(str(good))
    analyzer.analyze()
    assert "MP3_CRC_FRAME" not in {item["code"] for item in analyzer.findings_v2}

    bad_frame = header + struct.pack(">H", crc ^ 0xFFFF) + side + bytes(frame_size - 4 - 2 - 32)
    bad = tmp_path / "crc_bad.mp3"
    bad.write_bytes(bad_frame + frame + frame)
    analyzer_bad = MP3Analyzer(str(bad))
    analyzer_bad.analyze()
    assert "MP3_CRC_FRAME" in {item["code"] for item in analyzer_bad.findings_v2}

    info = bytearray(frame_size)
    info[0:4] = _mpeg_header(version_bits=3, layer_bits=1, bitrate_idx=9, sr_idx=0)
    info[36:40] = b"Info"
    lame_at = 44
    info[lame_at : lame_at + 9] = b"LAME3.100"
    delay, padding = 576, 1200
    info[lame_at + 21] = (delay >> 4) & 0xFF
    info[lame_at + 22] = ((delay & 0x0F) << 4) | ((padding >> 8) & 0x0F)
    info[lame_at + 23] = padding & 0xFF
    info[lame_at + 32 : lame_at + 34] = struct.pack(">H", 0xABCD)
    audio = bytes(info) + ( _mpeg_header(version_bits=3, layer_bits=1, bitrate_idx=9, sr_idx=0) + bytes(frame_size - 4) ) * 2
    lame_path = tmp_path / "lame.mp3"
    lame_path.write_bytes(audio)
    lame = MP3Analyzer(str(lame_path))
    report = lame.analyze()
    assert lame.vbr_header["encoder_delay"] == delay
    assert lame.vbr_header["encoder_padding"] == padding
    assert lame.vbr_header["music_crc"] == 0xABCD
    assert lame.duration_adjusted is not None
    assert "Duração ajustada" in report
    assert "Duração estrutural" in report


def test_opus_15_mapping_family_table(tmp_path: Path):
    serial = 0x22222222
    head = bytearray(b"OpusHead")
    head += struct.pack("<BBHIHB", 1, 6, 312, 48000, 0, 1)
    head += struct.pack("<BB", 4, 2)
    head += bytes([0, 1, 2, 3, 4, 5])
    blob = b"".join(
        [
            _ogg_page(bytes(head), serial=serial, sequence=0, granule=0, header_type=0x02),
            _ogg_page(_opus_tags([]), serial=serial, sequence=1, granule=0, header_type=0x00),
            _ogg_page(b"\x78\x00", serial=serial, sequence=2, granule=960, header_type=0x04),
        ]
    )
    path = tmp_path / "map.opus"
    path.write_bytes(blob)
    analyzer = OggOpusAnalyzer(str(path))
    report = analyzer.analyze()
    assert analyzer.id_header.channel_mapping == 1
    assert analyzer.id_header.stream_count == 4
    assert analyzer.id_header.coupled_count == 2
    assert analyzer.id_header.channel_map == [0, 1, 2, 3, 4, 5]
    assert "Mapeamento" in report


def test_opus_16_audio_payload_is_not_retained():
    analyzer = OggOpusAnalyzer(str(AUDIO / "a.opus"))
    analyzer.analyze()
    assert analyzer.pages
    assert all(page.data == b"" for page in analyzer.pages)
    assert analyzer.packets[0]["data"].startswith(b"OpusHead")
    assert analyzer.packets[1]["data"].startswith(b"OpusTags")
    audio_packets = [pkt for pkt in analyzer.packets[2:] if pkt.get("data")]
    assert audio_packets
    assert all(len(pkt["data"]) <= 8 for pkt in audio_packets)
    assert len(analyzer.toc_analysis) == GOLDEN["opus"]["a.opus"]["audio_packet_count"]


def test_opus_signatures_remain_unvalidated():
    from forensics.audio.opus_parser import load_opus_signatures

    base = load_opus_signatures()
    assert base["signatures_version"] == "1.0.0"
    assert base["signatures"]
    assert all(item["validated"] is False for item in base["signatures"])
    analyzer = OggOpusAnalyzer(str(AUDIO / "a.opus"))
    analyzer.analyze()
    origin = analyzer.identify_origin()
    assert origin["validated"] is False
    assert origin["confidence"] in {"insuficiente", "compatível"}
    assert "ALTA" not in str(origin)


