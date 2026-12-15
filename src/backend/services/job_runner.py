"""Background execution of analysis jobs (dev thread or Celery)."""

from __future__ import annotations

import logging
import threading
import uuid

from app.config import get_settings
from app.database import SessionLocal
from sqlalchemy.orm.attributes import flag_modified
from core.gpu_inference import ML_GPU_TECHNIQUES, ml_gpu_job_slot
from core.job_dispatch import queue_for_technique
from services.job_service import JobService

logger = logging.getLogger(__name__)


def _uses_celery_backend() -> bool:
    settings = get_settings()
    return "sqlite" not in settings.DATABASE_URL.lower()


def _record_celery_task_id(job_id: uuid.UUID, task_id: str | None) -> None:
    if not task_id:
        return
    db = SessionLocal()
    try:
        service = JobService(db)
        job = service.get_job(job_id)
        manifest = dict(job.runtime_manifest or {})
        manifest["celery_task_id"] = task_id
        job.runtime_manifest = manifest
        flag_modified(job, "runtime_manifest")
        db.commit()
    except Exception:
        logger.exception("Falha ao registrar celery_task_id para job %s", job_id)
        db.rollback()
    finally:
        db.close()


def revoke_celery_task(job_id: uuid.UUID) -> None:
    """Drop a queued Celery task. Does not kill a worker already executing the job."""
    db = SessionLocal()
    task_id = None
    try:
        job = JobService(db).get_job(job_id)
        manifest = job.runtime_manifest if isinstance(job.runtime_manifest, dict) else {}
        task_id = manifest.get("celery_task_id")
    except Exception:
        logger.exception("Falha ao ler celery_task_id do job %s", job_id)
    finally:
        db.close()
    if not task_id:
        return
    try:
        from app.celery_app import celery_app

        celery_app.control.revoke(str(task_id), terminate=False)
    except Exception:
        logger.exception("Falha ao revogar task Celery %s do job %s", task_id, job_id)


def _record_dispatch_queue(job_id: uuid.UUID, queue: str) -> None:
    db = SessionLocal()
    try:
        service = JobService(db)
        job = service.get_job(job_id)
        manifest = dict(job.runtime_manifest or {})
        manifest["dispatch_queue"] = queue
        job.runtime_manifest = manifest
        flag_modified(job, "runtime_manifest")
        db.commit()
    except Exception:
        logger.exception("Falha ao registrar dispatch_queue para job %s", job_id)
        db.rollback()
    finally:
        db.close()


def run_job_in_background(job_id: uuid.UUID) -> None:
    """Queue job execution without blocking the HTTP request."""
    import time

    t0 = time.monotonic()
    settings = get_settings()
    jid = str(job_id)

    db = SessionLocal()
    technique = ""
    try:
        service = JobService(db)
        job = service.get_job(job_id)
        technique = job.technique
        queue = queue_for_technique(technique)
    finally:
        db.close()

    if _uses_celery_backend():
        try:
            from tasks.analysis_tasks import (
                run_forensic_analysis_cpu,
                run_forensic_analysis_gpu,
            )

            _record_dispatch_queue(job_id, queue)
            task = (
                run_forensic_analysis_gpu
                if technique in ML_GPU_TECHNIQUES
                else run_forensic_analysis_cpu
            )
            async_result = task.apply_async(args=[jid], queue=queue)
            _record_celery_task_id(job_id, async_result.id)
            logger.info(
                "Job %s enfileirado em %s (tecnica=%s) em %.2fs",
                jid, queue, technique, time.monotonic() - t0,
            )
            return
        except Exception as exc:
            logger.warning("Celery indisponivel (%s); usando thread local.", exc)

    thread = threading.Thread(target=_run_job_sync, args=(jid,), daemon=True)
    thread.start()


def _run_job_sync(job_id: str) -> None:
    db = SessionLocal()
    try:
        service = JobService(db)
        job = service.get_job(uuid.UUID(job_id))
        with ml_gpu_job_slot(job.technique):
            service.run_job(uuid.UUID(job_id))
    except Exception:
        logger.exception("Falha ao executar job %s", job_id)
    finally:
        db.close()
