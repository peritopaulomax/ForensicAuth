"""Inspetor PDF — bootstrap estrutural + relatório (API on-demand à parte)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Tuple

from core.forensic_plugin import ForensicPlugin
from core.job_staging import job_artifact_dir
from core.progress import pop_progress_callback, report_progress
from forensics.pdf.inspector.document import PdfOpenError
from forensics.pdf.run_pdf_inspector import run_pdf_inspector


class PDFInspectorPlugin(ForensicPlugin):
    @property
    def name(self) -> str:
        return "pdf_inspector"

    @property
    def supported_types(self) -> list[str]:
        return ["pdf"]

    def validate_parameters(self, parameters: Dict[str, Any]) -> Tuple[bool, str]:
        password = parameters.get("password")
        if password is not None and not isinstance(password, str):
            return False, "password deve ser string"
        return True, ""

    def analyze(self, evidence_path: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        tmpdir = job_artifact_dir(parameters, fallback_subdir="pdf_inspector_tmp")
        on_progress = pop_progress_callback(parameters)
        password = parameters.get("password") or ""

        def report(pct: int, msg: str) -> None:
            report_progress(on_progress, pct, msg)

        try:
            out = run_pdf_inspector(
                evidence_path,
                tmpdir,
                password=str(password),
                reporter=report,
            )
            return {
                "success": True,
                "adapter": self.name,
                "status": "completed",
                "page_count": out.get("page_count"),
                "object_count": out.get("object_count"),
                "recovered": out.get("recovered"),
                "warning_count": out.get("warning_count"),
                "inspector_bootstrap_path": out.get("inspector_bootstrap_path"),
                "inspector_report_path": out.get("inspector_report_path"),
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        except PdfOpenError as exc:
            return {"success": False, "error": str(exc), "adapter": self.name}
        except Exception as exc:
            return {"success": False, "error": str(exc), "adapter": self.name}
