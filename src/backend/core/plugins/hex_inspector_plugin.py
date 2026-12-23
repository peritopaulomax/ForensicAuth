"""Painel hexadecimal: constrói o índice estrutural da evidência."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Tuple

from app.config import get_settings
from pathlib import Path

from core.forensic_plugin import ForensicPlugin
from core.progress import pop_progress_callback, report_progress
from forensics.binary_map.engine import build_and_store


class HexInspectorPlugin(ForensicPlugin):
    @property
    def name(self) -> str:
        return "hex_inspector"

    @property
    def supported_types(self) -> list[str]:
        return ["imagem", "audio", "video", "pdf", "documento"]

    def validate_parameters(self, parameters: Dict[str, Any]) -> Tuple[bool, str]:
        return True, ""

    def analyze(self, evidence_path: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        progress = pop_progress_callback(parameters)
        report_progress(progress, 5, "Lendo evidência")
        evidence_id = str(parameters.get("evidence_id") or Path(evidence_path).stem)
        filename = str(parameters.get("evidence_original_filename") or parameters.get("original_filename") or "")
        settings = get_settings()
        report_progress(progress, 20, "Montando estrutura")
        payload = build_and_store(evidence_path, settings.RESULTS_DIR, evidence_id, filename)
        report_progress(progress, 100, "Índice gravado")
        return {
            "success": True,
            "schema_version": 1,
            "format": payload["format"],
            "file_size": payload["file_size"],
            "evidence_sha256": payload["evidence_sha256"],
            "reader": payload["reader"],
            "coverage": payload["coverage_summary"],
            "findings_v2": payload["findings"],
            "partial": payload["partial"],
            "stop_reason": payload["stop_reason"],
            "index_path": payload["index_path"],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
