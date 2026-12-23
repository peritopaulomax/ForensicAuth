"""Painel hexadecimal: registra a leitura da evidência. Os derivados dela ficam em `hex_export_service`."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Tuple

from app.config import get_settings
from core.forensic_plugin import ForensicPlugin
from core.job_staging import pop_job_staging_dir
from core.progress import pop_progress_callback, report_progress
from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.export import KINDS, Target, export
from forensics.binary_map.reading import describe, target
from forensics.binary_map.source import ByteSource

# Pasta da releitura feita ao reproduzir, dentro da pasta temporária do job.
FRESH_DIR = "releitura"


class HexInspectorPlugin(ForensicPlugin):
    @property
    def name(self) -> str:
        return "hex_inspector"

    @property
    def supported_types(self) -> list[str]:
        return ["imagem", "audio", "video", "pdf", "documento"]

    def validate_parameters(self, parameters: Dict[str, Any]) -> Tuple[bool, str]:
        kind = parameters.get("export_kind")
        if kind is not None and kind not in KINDS:
            return False, f"export_kind desconhecido: {kind}"
        return True, ""

    @property
    def parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "export_kind": {"type": "string", "enum": list(KINDS)},
                "offset": {"type": "integer"},
                "length": {"type": "integer"},
                "node_id": {"type": "integer"},
                "reference_evidence_id": {"type": "string", "x-forensic-role": "reference"},
            },
        }

    def analyze(self, evidence_path: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        return self._run(evidence_path, parameters, fresh=False)

    def reproduce(self, evidence_path: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """Lê o arquivo de novo, sem aproveitar o índice guardado."""
        return self._run(evidence_path, parameters, fresh=True)

    def _run(self, evidence_path: str, parameters: Dict[str, Any], fresh: bool) -> Dict[str, Any]:
        progress = pop_progress_callback(parameters)
        staging = pop_job_staging_dir(parameters)
        if parameters.get("export_kind"):
            # Jobs antigos, de quando cada salvamento era um job. Continuam reproduzíveis.
            return self._export(evidence_path, parameters, staging, progress)
        if staging is None:
            raise ValueError("leitura sem pasta de resultado")
        report_progress(progress, 10, "Lendo a estrutura")
        with ByteSource(evidence_path) as src:
            sha256 = parameters.get("evidence_sha256") or src.sha256()
        results = staging / FRESH_DIR if fresh else get_settings().RESULTS_DIR
        found = _target(evidence_path, parameters.get("evidence_id") or Path(evidence_path).stem,
                        parameters.get("evidence_original_filename") or "", sha256, results)
        report_progress(progress, 70, "Conferindo a leitura")
        summary = describe(found.index)
        (staging / "leitura.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        report_progress(progress, 100, "Leitura registrada")
        return {
            "success": True,
            "schema_version": 2,
            **summary,
            "parser_version": READER_BUNDLE_VERSION,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _export(self, evidence_path: str, parameters: Dict[str, Any], staging: Path | None, progress) -> Dict[str, Any]:
        if staging is None:
            raise ValueError("exportação sem pasta de resultado")
        kind = parameters["export_kind"]
        report_progress(progress, 10, "Conferindo a evidência")
        target = _target(evidence_path, parameters["evidence_id"], parameters.get("evidence_original_filename") or "", parameters["evidence_sha256"])
        reference = None
        if parameters.get("reference_path"):
            reference = _target(parameters["reference_path"], parameters["reference_evidence_id"], parameters.get("reference_filename") or "",
                                parameters["reference_sha256"])
        report_progress(progress, 40, "Gerando o arquivo")
        out = export(kind, target, parameters, staging, reference)
        return {
            "success": True,
            "schema_version": 1,
            "export_kind": kind,
            "summary": out.summary,
            "details": out.details,
            "artifacts": out.artifacts,
            "reader_version": READER_BUNDLE_VERSION,
            "parser_version": READER_BUNDLE_VERSION,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


def _target(path: str, evidence_id: str, filename: str, sha256: str, results: str | Path | None = None) -> Target:
    return target(path, str(evidence_id), filename, sha256, results or get_settings().RESULTS_DIR)
