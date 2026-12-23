"""API do display binario do espectrograma."""

from __future__ import annotations

import uuid

import numpy as np

from app.config import get_settings
from forensics.audio.spectrogram_bin import unpack_spectrogram_display
from models.analysis_job import AnalysisJob
from models.user import User
from services.job_service import build_job_result_dir


def _auth_headers_for(user: User) -> dict[str, str]:
    from jose import jwt

    settings = get_settings()
    token = jwt.encode(
        {"sub": str(user.id), "role": user.role, "type": "access"},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    return {"Authorization": f"Bearer {token}"}


def _write_npz(result_dir):
    result_dir.mkdir(parents=True, exist_ok=True)
    times = np.linspace(0, 1, 20, dtype=np.float32)
    freqs = np.linspace(0, 4000, 12, dtype=np.float32)
    mag = np.linspace(-80, 0, 12 * 20, dtype=np.float32).reshape(12, 20)
    np.savez_compressed(
        result_dir / "spectrogram_full.npz",
        times_display=times,
        frequencies_display=freqs,
        magnitude_db_display=mag,
        sample_rate=np.int32(8000),
        n_fft=np.int32(512),
        hop_length=np.int32(128),
        stft_shape=np.asarray([12, 20], dtype=np.int32),
        duration_sec=np.float32(1.0),
        hop_adjusted=np.bool_(False),
    )
    return mag


def _seed_job(db_session, sample_evidence, test_user, status: str) -> AnalysisJob:
    settings = get_settings()
    job_id = uuid.uuid4()
    result_dir = build_job_result_dir(
        settings.RESULTS_DIR, sample_evidence.case_id, sample_evidence.id, job_id
    )
    if status == "completed":
        _write_npz(result_dir)
    job = AnalysisJob(
        id=job_id,
        evidence_id=sample_evidence.id,
        technique="audio_spectrogram",
        status=status,
        parameters={"fft_points": 9},
        result_path=str(result_dir),
        created_by=test_user.id,
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    return job


class TestSpectrogramDisplayBinApi:
    def test_completed_job_returns_float32_grid(
        self, client, db_session, sample_evidence, test_user, auth_headers
    ):
        job = _seed_job(db_session, sample_evidence, test_user, "completed")
        response = client.get(
            f"/api/v1/analysis/{job.id}/result/spectrogram-display.bin",
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/octet-stream")
        unpacked = unpack_spectrogram_display(response.content)
        assert unpacked["n_freq"] == 12
        assert unpacked["n_time"] == 20
        assert unpacked["magnitude_db"].dtype == np.float32

        legacy = client.get(
            f"/api/v1/analysis/{job.id}/result/spectrogram-display",
            headers=auth_headers,
        )
        assert legacy.status_code == 200
        assert len(legacy.json()["magnitude_db"]) == 12

    def test_incomplete_job_conflict(
        self, client, db_session, sample_evidence, test_user, auth_headers
    ):
        job = _seed_job(db_session, sample_evidence, test_user, "pending")
        response = client.get(
            f"/api/v1/analysis/{job.id}/result/spectrogram-display.bin",
            headers=auth_headers,
        )
        assert response.status_code == 409

    def test_other_user_cannot_read(
        self, client, db_session, sample_evidence, test_user
    ):
        import bcrypt

        job = _seed_job(db_session, sample_evidence, test_user, "completed")
        stranger = User(
            id=uuid.uuid4(),
            username="estranho",
            email="estranho@pf.gov.br",
            hashed_password=bcrypt.hashpw(b"Senha1234", bcrypt.gensalt()).decode(),
            role="perito",
            is_active=True,
            password_set=True,
        )
        db_session.add(stranger)
        db_session.commit()
        response = client.get(
            f"/api/v1/analysis/{job.id}/result/spectrogram-display.bin",
            headers=_auth_headers_for(stranger),
        )
        assert response.status_code == 404
