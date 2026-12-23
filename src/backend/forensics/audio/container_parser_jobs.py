"""Resultados e artefatos dos parsers de container de áudio (MP3 / Ogg Opus).

Os motores em ``mp3_parser`` / ``opus_parser`` são intocáveis; este módulo só
orquestra saída JSON/TXT para jobs e UI.
"""

from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from core.job_staging import job_artifact_dir
from core.progress import pop_progress_callback, report_progress


def _safe_json(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, bytes):
        return {"_type": "bytes", "length": len(obj)}
    if is_dataclass(obj):
        return _safe_json(asdict(obj))
    if isinstance(obj, dict):
        return {str(k): _safe_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_safe_json(v) for v in obj]
    return str(obj)


def _write_artifacts(
    out_dir: Path,
    *,
    report: str,
    summary: dict[str, Any],
) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "container_parser_report.txt"
    summary_path = out_dir / "container_parser_summary.json"
    report_path.write_text(report, encoding="utf-8")
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return {
        "container_report_txt_path": str(report_path),
        "container_summary_json_path": str(summary_path),
    }


def _mp3_encoder(analyzer: Any) -> str:
    if analyzer.vbr_header and analyzer.vbr_header.get("encoder"):
        return str(analyzer.vbr_header["encoder"])
    id3v2 = analyzer.id3v2 or {}
    frames = id3v2.get("frames") or {}
    for key in ("TENC", "TSSE"):
        if key in frames and isinstance(frames[key], dict) and frames[key].get("text"):
            return str(frames[key]["text"])
    return "Desconhecido"


def _mp3_findings(analyzer: Any) -> list[str]:
    findings: list[str] = []
    frames = analyzer.frames
    bitrates = list(getattr(frames, "bitrates", ())) if frames else []
    versions = set(getattr(frames, "versions", ())) if frames else set()
    samplerates = set(getattr(frames, "samplerates", ())) if frames else set()

    if len(bitrates) > 1:
        findings.append("Bitrate variável observado (informativo)")
    if len(versions) > 1:
        findings.append(f"Múltiplas versões MPEG no mesmo arquivo: {sorted(versions)}")
    if len(samplerates) > 1:
        findings.append(f"Múltiplas sample rates: {sorted(samplerates)}")
    if not analyzer.id3v2 and not analyzer.id3v1:
        findings.append("Sem tags ID3v1/ID3v2")
    if not analyzer.frames:
        findings.append("Nenhum frame MP3 válido encontrado")
    return findings


def run_mp3_parser_job(evidence_path: str, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    from forensics.audio.mp3_parser import MP3Analyzer

    params = parameters or {}
    on_progress = pop_progress_callback(params)
    out_dir = job_artifact_dir(params, fallback_subdir="mp3_parser")
    def _cb(pct: int, msg: str) -> None:
        report_progress(on_progress, pct, msg)

    analyzer = MP3Analyzer(evidence_path, progress_cb=_cb if on_progress else None)
    report_progress(on_progress, 1, "Iniciando parser MP3")
    report = analyzer.analyze()

    frames = analyzer.frames
    sample = list(getattr(frames, "sample", frames[:32] if frames else []))
    bitrates = sorted(getattr(frames, "bitrates", ()))
    samplerates = sorted(getattr(frames, "samplerates", ()))
    encoder = _mp3_encoder(analyzer)
    findings = _mp3_findings(analyzer)

    summary = {
        "adapter": "mp3_parser",
        "file_name": Path(evidence_path).name,
        "filesize": analyzer.filesize,
        "schema_version": getattr(analyzer, "schema_version", 2),
        "parser_version": getattr(analyzer, "parser_version", "2.0.0"),
        "file_size": analyzer.filesize,
        "frame_count": len(frames),
        "frames_sample": [_safe_json(f) for f in sample],
        "sample_of": len(frames),
        "bitrates_kbps": bitrates,
        "samplerates_hz": samplerates,
        "id3v1": _safe_json(analyzer.id3v1),
        "id3v2": _safe_json(analyzer.id3v2),
        "vbr_header": _safe_json(analyzer.vbr_header),
        "encoder": encoder,
        "findings": findings,
        "coverage": getattr(analyzer, "coverage", {}),
        "regions": getattr(analyzer, "regions", []),
        "findings_v2": getattr(analyzer, "findings_v2", []),
        "duration_structural": getattr(analyzer, "duration_structural", None),
        "duration_adjusted": getattr(analyzer, "duration_adjusted", None),
        "apev2": _safe_json(getattr(analyzer, "apev2", None)),
        "lyrics3": _safe_json(getattr(analyzer, "lyrics3", None)),
        "id3v2_trailing": _safe_json(getattr(analyzer, "id3v2_trailing", None)),
        "audio_start": analyzer.audio_start,
        "audio_end": analyzer.audio_end,
    }
    paths = _write_artifacts(out_dir, report=report, summary=summary)

    return {
        "success": True,
        "adapter": "mp3_parser",
        "status": "completed",
        "report": report,
        "frame_count": len(frames),
        "frames_sample": summary["frames_sample"],
        "sample_of": summary["sample_of"],
        "schema_version": summary["schema_version"],
        "parser_version": summary["parser_version"],
        "coverage": summary["coverage"],
        "regions": summary["regions"],
        "findings_v2": summary["findings_v2"],
        "duration_structural": summary["duration_structural"],
        "bitrates_kbps": bitrates,
        "samplerates_hz": samplerates,
        "id3v1": summary["id3v1"],
        "id3v2": summary["id3v2"],
        "vbr_header": summary["vbr_header"],
        "encoder": encoder,
        "findings": findings,
        **paths,
    }


def _opus_page_summary(page: Any) -> dict[str, Any]:
    return {
        "offset": page.offset,
        "version": page.version,
        "header_type": page.header_type,
        "granule_position": page.granule_position,
        "serial_number": page.serial_number,
        "page_sequence": page.page_sequence,
        "checksum": page.checksum,
        "segment_count": len(page.segments),
        "data_length": len(page.data) if page.data else sum(page.segments),
        "is_bos": page.is_bos,
        "is_eos": page.is_eos,
        "is_continued": page.is_continued,
    }


def _opus_toc_summary(toc: Any) -> dict[str, Any]:
    return {
        "toc_value": toc.toc_value,
        "config": toc.config,
        "stereo": toc.stereo,
        "frame_count_code": toc.frame_count_code,
        "mode": toc.get_mode(),
        "bandwidth": toc.get_bandwidth(),
        "frame_count": toc.get_frame_count(),
    }


def run_opus_parser_job(evidence_path: str, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    from forensics.audio.opus_parser import OggOpusAnalyzer

    params = parameters or {}
    on_progress = pop_progress_callback(params)

    def _cb(pct: int, msg: str) -> None:
        report_progress(on_progress, pct, msg)

    out_dir = job_artifact_dir(params, fallback_subdir="opus_parser")
    analyzer = OggOpusAnalyzer(evidence_path, progress_cb=_cb if on_progress else None)
    report_progress(on_progress, 1, "Iniciando parser Opus")
    report = analyzer.analyze()

    if report.startswith("ERRO"):
        return {
            "success": False,
            "error": report,
            "adapter": "opus_parser",
            "errors": list(analyzer.errors),
            "warnings": list(analyzer.warnings),
        }

    origin = analyzer.identify_origin()
    serial = analyzer.analyze_serial_number()
    pages = analyzer.pages or []
    toc = analyzer.toc_analysis or []

    summary = {
        "adapter": "opus_parser",
        "file_name": analyzer.filename,
        "filesize": analyzer.filesize,
        "schema_version": getattr(analyzer, "schema_version", 2),
        "parser_version": getattr(analyzer, "parser_version", "2.0.0"),
        "file_size": analyzer.filesize,
        "page_count": len(pages),
        "pages_sample": [_opus_page_summary(p) for p in pages[:64]],
        "sample_of": len(pages),
        "id_header": _safe_json(analyzer.id_header),
        "comment_header": _safe_json(analyzer.comment_header),
        "origin": _safe_json(origin),
        "serial_number": _safe_json(serial),
        "duration_seconds": analyzer.duration_seconds,
        "toc_count": len(toc),
        "toc_sample": [_opus_toc_summary(t) for t in toc[:64]],
        "errors": list(analyzer.errors),
        "warnings": list(analyzer.warnings),
        "findings": list(analyzer.errors) + list(analyzer.warnings),
        "coverage": getattr(analyzer, "coverage", {}),
        "regions": getattr(analyzer, "regions", []),
        "findings_v2": getattr(analyzer, "findings_v2", []),
        "platform_hint": origin.get("platform_hint") or serial.get("platform_signature") or "Desconhecido",
    }
    paths = _write_artifacts(out_dir, report=report, summary=summary)

    return {
        "success": True,
        "adapter": "opus_parser",
        "status": "completed",
        "report": report,
        "page_count": len(pages),
        "pages_sample": summary["pages_sample"],
        "sample_of": summary["sample_of"],
        "schema_version": summary["schema_version"],
        "parser_version": summary["parser_version"],
        "coverage": summary["coverage"],
        "regions": summary["regions"],
        "findings_v2": summary["findings_v2"],
        "id_header": summary["id_header"],
        "comment_header": summary["comment_header"],
        "origin": summary["origin"],
        "serial_number": summary["serial_number"],
        "duration_seconds": analyzer.duration_seconds,
        "toc_count": len(toc),
        "toc_sample": summary["toc_sample"],
        "errors": summary["errors"],
        "warnings": summary["warnings"],
        "findings": summary["findings"],
        "platform_hint": summary["platform_hint"],
        **paths,
    }
