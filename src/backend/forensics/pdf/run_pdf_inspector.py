"""Job batch do Inspetor PDF: bootstrap + relatório JSON."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from forensics.pdf.inspector import forensics as fx
from forensics.pdf.inspector.document import Document, PdfOpenError

ProgressFn = Optional[Callable[[int, str], None]]

MAX_BYTES = 80 * 1024 * 1024


def build_bootstrap(doc: Document) -> Dict[str, Any]:
    """Contrato estável consumido pela UI (espelha GET /api/doc/{id} do REA)."""
    return {
        "summary": doc.summary(),
        "security": doc.security(),
        "tree": doc.tree(),
        "hierarchy": doc.hierarchy(),
        "warnings": list(doc.warnings),
        "recovered": bool(doc.recovered),
        "stored": doc.stored_report(),
        "xref": doc.xref(),
    }


def run_pdf_inspector(
    pdf_path: str,
    out_dir: Path,
    *,
    password: str = "",
    reporter: ProgressFn = None,
) -> Dict[str, Any]:
    """Abre o PDF, grava artefatos de bootstrap e fecha o Document."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def report(pct: int, msg: str) -> None:
        if callable(reporter):
            reporter(pct, msg)

    path = Path(pdf_path)
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        raise PdfOpenError("O arquivo passa de 80 MB.")

    report(5, "Abrindo PDF (pikepdf)")
    doc = Document.open_bytes(data, path.name, password or "")
    try:
        report(35, "Montando bootstrap estrutural")
        bootstrap = build_bootstrap(doc)
        bootstrap_path = out_dir / "inspector_bootstrap.json"
        bootstrap_path.write_text(
            json.dumps(bootstrap, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        report(70, "Gerando relatório forense")
        report_payload = fx.report(doc)
        report_path = out_dir / "inspector_report.json"
        report_path.write_text(
            json.dumps(report_payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

        report(95, "Finalizando")
        summary = bootstrap.get("summary") or {}
        return {
            "success": True,
            "page_count": summary.get("pages") or summary.get("Paginas") or summary.get("page_count"),
            "object_count": summary.get("objects") or summary.get("Objetos") or len(bootstrap.get("xref") or []),
            "recovered": bool(bootstrap.get("recovered")),
            "warning_count": len(bootstrap.get("warnings") or []),
            "inspector_bootstrap_path": str(bootstrap_path),
            "inspector_report_path": str(report_path),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    finally:
        doc.close()
