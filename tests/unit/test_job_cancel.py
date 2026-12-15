"""Cancelamento cooperativo de jobs de análise."""

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException


def _submit(db_session, sample_evidence, test_user):
    from services.job_service import JobService

    return JobService(db_session).submit_job(
        evidence_id=sample_evidence.id,
        technique="mock_technique",
        parameters={},
        user_id=test_user.id,
    )


def test_cancel_pending_job_marks_cancelled(db_session, sample_evidence, test_user):
    from core.job_cancel import CANCELLED_STATUS, cancel_requested
    from services.job_service import JobService

    job = _submit(db_session, sample_evidence, test_user)
    cancelled = JobService(db_session).cancel_job(job.id)

    assert cancelled.status == CANCELLED_STATUS
    assert cancel_requested(cancelled)
    assert cancelled.completed_at is not None


def test_cancel_running_job_only_requests_stop(db_session, sample_evidence, test_user):
    from core.job_cancel import cancel_requested
    from services.job_service import JobService

    job = _submit(db_session, sample_evidence, test_user)
    job.status = "running"
    job.started_at = datetime.now(timezone.utc)
    db_session.commit()

    updated = JobService(db_session).cancel_job(job.id)
    assert updated.status == "running"
    assert cancel_requested(updated)
    assert updated.progress_message == "Cancelamento solicitado"


def test_run_job_honors_cancel_before_start(db_session, sample_evidence, test_user):
    from core.job_cancel import CANCELLED_STATUS
    from services.job_service import JobService

    job = _submit(db_session, sample_evidence, test_user)
    JobService(db_session).cancel_job(job.id)
    finished = JobService(db_session).run_job(job.id)
    assert finished.status == CANCELLED_STATUS


def test_progress_raises_when_cancel_requested(db_session, sample_evidence, test_user):
    from core.job_cancel import JobCancelled, mark_cancel_requested
    from core.progress import JobProgressReporter

    job = _submit(db_session, sample_evidence, test_user)
    job.status = "running"
    mark_cancel_requested(job)
    db_session.commit()

    reporter = JobProgressReporter(job.id, db_session)
    with pytest.raises(JobCancelled):
        reporter(10, "meio")


def test_swallowed_plugin_error_still_cancels(db_session, sample_evidence, test_user, monkeypatch):
    from core.job_cancel import CANCELLED_STATUS, mark_cancel_requested
    from services.job_service import JobService

    job = _submit(db_session, sample_evidence, test_user)

    def fake_analyze(self, evidence_path, parameters):
        current = db_session.query(type(job)).filter_by(id=job.id).one()
        current.status = "running"
        mark_cancel_requested(current)
        db_session.commit()
        return {"success": False, "error": "Analise cancelada"}

    service = JobService(db_session)
    plugin_cls = service.registry.PLUGINS["mock_technique"]
    monkeypatch.setattr(plugin_cls, "analyze", fake_analyze)

    finished = service.run_job(job.id)
    assert finished.status == CANCELLED_STATUS


def test_cancel_completed_job_conflicts(db_session, sample_evidence, test_user):
    from services.job_service import JobService

    job = _submit(db_session, sample_evidence, test_user)
    job.status = "completed"
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        JobService(db_session).cancel_job(job.id)
    assert exc.value.status_code == 409


def test_cancel_endpoint_requires_access(client, db_session, sample_evidence, test_user, auth_headers):
    job = _submit(db_session, sample_evidence, test_user)
    response = client.post(f"/api/v1/analysis/{job.id}/cancel", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_cancel_endpoint_unknown_job(client, auth_headers):
    response = client.post(f"/api/v1/analysis/{uuid.uuid4()}/cancel", headers=auth_headers)
    assert response.status_code == 404


def test_submit_reuses_active_equivalent_job(db_session, sample_evidence, test_user):
    from services.job_service import JobService

    service = JobService(db_session)
    first = service.submit_job(
        evidence_id=sample_evidence.id,
        technique="mock_technique",
        parameters={"threshold": 0.5},
        user_id=test_user.id,
    )
    second = service.submit_job(
        evidence_id=sample_evidence.id,
        technique="mock_technique",
        parameters={"threshold": 0.5},
        user_id=test_user.id,
    )
    assert second.id == first.id
    assert second.reused_submission is True


def test_get_job_hides_foreign_case(client, db_session, sample_evidence, test_user, auth_headers):
    import bcrypt
    from models.user import User
    from app.config import get_settings
    from jose import jwt

    job = _submit(db_session, sample_evidence, test_user)
    stranger = User(
        id=uuid.uuid4(),
        username="outro.perito",
        email="outro.perito@pf.gov.br",
        hashed_password=bcrypt.hashpw("Senha1234".encode(), bcrypt.gensalt()).decode(),
        role="perito",
        is_active=True,
        password_set=True,
    )
    db_session.add(stranger)
    db_session.commit()
    settings = get_settings()
    token = jwt.encode(
        {"sub": str(stranger.id), "role": stranger.role, "type": "access"},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    headers = {"Authorization": f"Bearer {token}"}

    own = client.get(f"/api/v1/analysis/{job.id}", headers=auth_headers)
    foreign = client.get(f"/api/v1/analysis/{job.id}", headers=headers)
    foreign_result = client.get(f"/api/v1/analysis/{job.id}/result", headers=headers)
    foreign_file = client.get(f"/api/v1/analysis/{job.id}/result/file?filename=result.json", headers=headers)

    assert own.status_code == 200
    assert foreign.status_code == 404
    assert foreign_result.status_code == 404
    assert foreign_file.status_code == 404
