"""Cooperative cancellation for analysis jobs."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from models.analysis_job import AnalysisJob

CANCELLED_STATUS = "cancelled"
CANCEL_REQUESTED_KEY = "cancel_requested"
CELERY_TASK_ID_KEY = "celery_task_id"


class JobCancelled(BaseException):
    """Raised when a running job observes a cancellation request.

    BaseException so plugin ``except Exception`` blocks do not turn a cancel
    into a generic analysis failure.
    """


def cancel_requested(job: AnalysisJob | None) -> bool:
    if job is None:
        return False
    if job.status == CANCELLED_STATUS:
        return True
    manifest = job.runtime_manifest if isinstance(job.runtime_manifest, dict) else {}
    return bool(manifest.get(CANCEL_REQUESTED_KEY))


def mark_cancel_requested(job: AnalysisJob) -> None:
    manifest = dict(job.runtime_manifest or {})
    manifest[CANCEL_REQUESTED_KEY] = True
    job.runtime_manifest = manifest
    flag_modified(job, "runtime_manifest")


def refresh_cancel_flag(db: Session, job_id: uuid.UUID) -> bool:
    job = db.query(AnalysisJob).filter(AnalysisJob.id == job_id).first()
    if job is None:
        return False
    db.refresh(job)
    return cancel_requested(job)
