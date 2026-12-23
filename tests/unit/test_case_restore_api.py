"""HTTP: reimportar caso excluido e recusado; "Restaurar Caso" desfaz a exclusao."""

import hashlib
import uuid
from pathlib import Path

import bcrypt
import pytest
from jose import jwt

from app.config import get_settings
from models.case import Case
from models.custody_record import CustodyRecord
from models.user import User
from services.case_deletion_service import CaseDeletionService
from services.case_transfer_service import CaseTransferService
from services.custody_service import CustodyService


@pytest.fixture
def deleted_case_package(db_session, sample_case, test_user, sample_evidence, tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "DERIVATIVES_DIR", str(tmp_path / "derivatives"))

    data = b"restore-api"
    sample_evidence.file_path = str(tmp_path / "ev.bin")
    Path(sample_evidence.file_path).write_bytes(data)
    sample_evidence.sha256 = hashlib.sha256(data).hexdigest()
    db_session.commit()
    CustodyService(db_session).create_record(
        record_type="evidence_upload",
        case_id=sample_case.id,
        evidence_id=sample_evidence.id,
        user_id=test_user.id,
        sha256_input=sample_evidence.sha256,
    )
    path = tmp_path / "caso.vcp.zip"
    CaseTransferService(db_session).export_case(sample_case.id, test_user, path)
    CaseDeletionService(db_session).delete_case(sample_case.id, test_user)
    db_session.expire_all()
    return path


def _upload(path: Path):
    return {"file": (path.name, path.read_bytes(), "application/zip")}


def test_import_of_deleted_case_returns_restore_notice(
    client, auth_headers, deleted_case_package, sample_case, test_user
):
    case_id = str(sample_case.id)
    username = test_user.username
    resp = client.post(
        "/api/v1/cases/import/validate", files=_upload(deleted_case_package), headers=auth_headers
    )
    assert resp.status_code == 200
    notice = resp.json()["conflicts"]["deleted_case"]
    assert notice["restorable"] is True
    assert f"por {username}." in notice["message"]

    resp = client.post(
        "/api/v1/cases/import",
        params={"confirm": "true"},
        files=_upload(deleted_case_package),
        headers=auth_headers,
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["message"] == notice["message"]
    assert resp.json()["detail"]["deleted_case"]["case_id"] == case_id


def test_restore_endpoint_reactivates_case(
    client, auth_headers, deleted_case_package, sample_case, db_session
):
    resp = client.post(
        f"/api/v1/cases/{sample_case.id}/restore",
        files=_upload(deleted_case_package),
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["chain_valid"] is True
    assert body["evidences_restored"] == 1

    db_session.expire_all()
    case = db_session.query(Case).filter(Case.id == sample_case.id).one()
    assert case.deleted_at is None
    last = (
        db_session.query(CustodyRecord)
        .filter(CustodyRecord.case_id == sample_case.id)
        .order_by(CustodyRecord.chain_sequence.desc())
        .first()
    )
    assert last.record_type == "case_restored"

    again = client.post(
        f"/api/v1/cases/{sample_case.id}/restore",
        files=_upload(deleted_case_package),
        headers=auth_headers,
    )
    assert again.status_code == 409


def test_restore_denied_to_other_perito(client, deleted_case_package, sample_case, db_session):
    case_id = sample_case.id
    other = User(
        id=uuid.uuid4(),
        username="perito02",
        email="perito02@pf.gov.br",
        hashed_password=bcrypt.hashpw(b"Senha1234", bcrypt.gensalt()).decode(),
        role="perito",
        is_active=True,
        password_set=True,
    )
    db_session.add(other)
    db_session.commit()
    settings = get_settings()
    token = jwt.encode(
        {"sub": str(other.id), "role": other.role, "type": "access"},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )

    resp = client.post(
        f"/api/v1/cases/{case_id}/restore",
        files=_upload(deleted_case_package),
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
