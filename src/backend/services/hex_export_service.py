"""Derivados do painel hexadecimal: um job por leitura, e cada derivado com a própria receita.

A leitura é o arquivo visto por uma versão do leitor. Quadro, trecho, tabela e gráfico são recortes
dela: ficam no mesmo job, e a receita de cada um permite refazê-lo e comparar o hash.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from core.plugins.hex_inspector_plugin import FRESH_DIR
from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.export import Exported, ExportError, Target, export
from forensics.binary_map.reading import target
from models.analysis_job import AnalysisJob
from models.evidence import Evidence
from services.derivative_service import DerivativeAlreadySaved, DerivativeService
from services.job_service import JobService, build_job_result_dir

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

TECHNIQUE = "hex_inspector"


def save_derivatives(db: Session, evidence: Evidence, recipe: dict[str, Any], user_id: uuid.UUID) -> tuple[list[Evidence], bool]:
    """Devolve os derivados e se já estavam salvos. O job nasce no primeiro salvamento da leitura."""
    with _one_at_a_time(evidence.id):
        saved = _saved(db, evidence, recipe)
        if saved and len(saved) >= _file_count(saved[0]):
            return saved, True
        results = Path(get_settings().RESULTS_DIR)
        with tempfile.TemporaryDirectory(prefix="hex-export-", dir=_ensure(results)) as tmp:
            # Exporta antes de abrir o job: pedido inválido não deixa job para trás.
            out = _export(db, evidence, recipe, Path(tmp), results)
            job = _reading_job(db, evidence, user_id)
            folder = _job_folder(job, evidence)
            for item in out.artifacts:
                os.replace(Path(tmp) / item["filename"], folder / item["filename"])
        details = {**out.details, "files": len(out.artifacts)}
        rows = []
        service = DerivativeService(db)
        for item in out.artifacts:
            try:
                rows.append(service.save_from_job(job.id, item["filename"], user_id, label=item["label"],
                                                  recipe={"parameters": recipe, "summary": out.summary, "details": details}))
            except DerivativeAlreadySaved as exc:
                (folder / item["filename"]).unlink(missing_ok=True)
                rows.append(exc.evidence)
        return rows, False


def verify_derivatives(db: Session, job: AnalysisJob, evidence: Evidence, workdir: Path) -> list[dict[str, Any]]:
    """Refaz cada derivado ativo do job, a partir da releitura em `workdir`, e compara o hash."""
    groups: dict[str, list[Evidence]] = {}
    for row in _derived(db, evidence):
        if row.extra_metadata.get("source_job_id") == str(job.id):
            groups.setdefault(json.dumps(_recipe(row), sort_keys=True), []).append(row)
    report = []
    for number, (key, rows) in enumerate(groups.items()):
        made: dict[str, str] = {}
        problem = ""
        try:
            out = _export(db, evidence, json.loads(key), workdir / f"derivado-{number}", workdir / FRESH_DIR)
            made = {item["filename"]: item["sha256"] for item in out.artifacts}
        except Exception as exc:  # noqa: BLE001 - um derivado que não refaz não impede a conferência dos outros
            problem = str(exc)
        for row in rows:
            new = made.get(row.extra_metadata.get("artifact_filename"))
            report.append({
                "evidence_id": str(row.id),
                "original_filename": row.original_filename,
                "status": "NOT_CHECKED" if new is None else "MATCH" if new == row.sha256 else "MISMATCH",
                "original_sha256": row.sha256,
                "reproduced_sha256": new,
                "message": problem,
            })
    return report


def merge_verification(comparison: dict[str, Any], derivatives: list[dict[str, Any]]) -> dict[str, Any]:
    """O job só confere quando a leitura e todos os derivados conferem."""
    total = len(derivatives)
    good = sum(item["status"] == "MATCH" for item in derivatives)
    status = comparison["status"]
    if any(item["status"] == "MISMATCH" for item in derivatives):
        status = "MISMATCH"
    elif good < total and status == "MATCH":
        status = "INCOMPLETE"
    message = comparison["message"]
    if total:
        message += f" Derivados refeitos com hash idêntico: {good} de {total}."
    return {**comparison, "status": status, "message": message, "derivatives": derivatives}


def _export(db: Session, evidence: Evidence, recipe: dict[str, Any], out_dir: Path, results: Path) -> Exported:
    reference = None
    if recipe.get("reference_evidence_id"):
        row = db.get(Evidence, uuid.UUID(recipe["reference_evidence_id"]))
        if row is None or not Path(row.file_path).is_file():
            raise ExportError("a evidência de referência não está mais disponível")
        reference = _target(row, recipe["reference_sha256"], results)
    return export(recipe["export_kind"], _target(evidence, evidence.sha256, results), recipe, out_dir, reference)


def _target(evidence: Evidence, sha256: str, results: Path) -> Target:
    return target(evidence.file_path, str(evidence.id), evidence.original_filename or "", sha256, results)


def _reading_job(db: Session, evidence: Evidence, user_id: uuid.UUID) -> AnalysisJob:
    wanted = {"evidence_id": str(evidence.id), "evidence_sha256": evidence.sha256, "reader_version": READER_BUNDLE_VERSION}
    done = (
        db.query(AnalysisJob)
        .filter(AnalysisJob.evidence_id == evidence.id, AnalysisJob.technique == TECHNIQUE, AnalysisJob.status == "completed")
        .order_by(AnalysisJob.created_at)
        .all()
    )
    for job in done:
        params = job.parameters or {}
        if "export_kind" not in params and all(params.get(key) == value for key, value in wanted.items()):
            return job
    service = JobService(db)
    job = service.run_job(service.submit_job(evidence.id, TECHNIQUE, wanted, user_id).id)
    if job.status != "completed":
        raise HTTPException(status_code=422, detail=job.error_message or "Não foi possível registrar a leitura")
    return job


def _job_folder(job: AnalysisJob, evidence: Evidence) -> Path:
    """A limpeza periódica apaga a pasta do job; o recibo da leitura continua no banco."""
    return _ensure(build_job_result_dir(get_settings().RESULTS_DIR, evidence.case_id, evidence.id, job.id))


def _derived(db: Session, evidence: Evidence) -> list[Evidence]:
    rows = db.query(Evidence).filter(Evidence.case_id == evidence.case_id, Evidence.deleted_at.is_(None)).order_by(Evidence.created_at).all()
    return [row for row in rows if (row.extra_metadata or {}).get("technique") == TECHNIQUE]


_RECIPE_KEYS = ("export_kind", "offset", "length", "node_id", "template", "reference_evidence_id", "reference_sha256")


def _recipe(row: Evidence) -> dict[str, Any]:
    params = (row.extra_metadata or {}).get("parameters") or {}
    return {key: params[key] for key in _RECIPE_KEYS if key in params}


def _saved(db: Session, evidence: Evidence, recipe: dict[str, Any]) -> list[Evidence]:
    """Derivados ativos do mesmo pedido, inclusive os da época de um job por salvamento."""
    found = []
    for row in _derived(db, evidence):
        params = row.extra_metadata.get("parameters") or {}
        same_reading = (params.get("evidence_id"), params.get("evidence_sha256"), params.get("reader_version")) == (
            str(evidence.id), evidence.sha256, READER_BUNDLE_VERSION)
        if same_reading and _recipe(row) == recipe:
            found.append(row)
    return found


def _file_count(row: Evidence) -> int:
    """Quantos arquivos o pedido gera. Se um deles foi excluído depois, salvar de novo o repõe."""
    return int((row.extra_metadata.get("derivation_outputs") or {}).get("files") or 1)


def _ensure(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@contextmanager
def _one_at_a_time(evidence_id: uuid.UUID):
    """Dois cliques seguidos, ou dois peritos, não podem criar dois jobs da mesma leitura."""
    folder = _ensure(Path(get_settings().RESULTS_DIR) / "hex-index" / str(evidence_id))
    with open(folder / "salvar.lock", "w") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield
