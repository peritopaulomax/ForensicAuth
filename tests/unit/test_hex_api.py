"""API do painel hexadecimal: ACL, índice, marcação e template."""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import pytest

from models.case import Case
from models.evidence import Evidence
from models.user import User
from services.evidence_service import EvidenceService

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "audio" / "a.opus"


@pytest.fixture(autouse=True)
def _isolated_storage(tmp_path):
    """Índices e uploads dos testes nunca vão para data/."""
    from app.config import get_settings

    settings = get_settings()
    saved = {key: getattr(settings, key) for key in ("RESULTS_DIR", "UPLOAD_DIR")}
    for key in saved:
        target = tmp_path / key.lower()
        target.mkdir()
        object.__setattr__(settings, key, str(target))
    yield
    for key, value in saved.items():
        object.__setattr__(settings, key, value)


def _upload(db, case, user, path: Path = FIXTURE) -> Evidence:
    service = EvidenceService(db)
    return service.upload_evidence(
        case_id=case.id,
        filename=path.name,
        mime_type="audio/ogg",
        file_obj=io.BytesIO(path.read_bytes()),
        uploaded_by=user.id,
    )


def test_other_expert_cannot_read_hex(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    other = User(
        id=uuid.uuid4(),
        username="perito02",
        email="perito02@pf.gov.br",
        hashed_password=test_user.hashed_password,
        role="perito",
        is_active=True,
        password_set=True,
    )
    db_session.add(other)
    other_case = Case(
        id=uuid.uuid4(),
        protocol_number="CASO-OUTRO",
        title="Outro",
        created_by=other.id,
    )
    db_session.add(other_case)
    db_session.commit()
    from app.config import get_settings
    from jose import jwt

    settings = get_settings()
    token = jwt.encode(
        {"sub": str(other.id), "role": other.role, "type": "access"},
        settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    denied = client.get(
        f"/api/v1/hex-inspector/{evidence.id}/info",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert denied.status_code == 404
    allowed = client.get(f"/api/v1/hex-inspector/{evidence.id}/info", headers=auth_headers)
    assert allowed.status_code == 200
    assert allowed.json()["sha256"] == evidence.sha256


def test_bytes_and_index_roundtrip(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    raw = client.get(
        f"/api/v1/hex-inspector/{evidence.id}/bytes",
        params={"offset": 0, "length": 4},
        headers=auth_headers,
    )
    assert raw.status_code == 200
    assert raw.content == b"OggS"
    built = client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    assert built.status_code == 200
    nodes = client.get(f"/api/v1/hex-inspector/{evidence.id}/nodes", headers=auth_headers)
    assert nodes.status_code == 200
    assert nodes.json()["nodes"]
    cov = client.get(f"/api/v1/hex-inspector/{evidence.id}/coverage", headers=auth_headers)
    assert cov.status_code == 200
    total = sum(region["length"] for region in cov.json()["regions"])
    assert total == evidence.file_size


def test_changed_file_returns_409(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    path = Path(evidence.file_path)
    path.write_bytes(path.read_bytes() + b"X")
    response = client.get(f"/api/v1/hex-inspector/{evidence.id}/bytes", headers=auth_headers)
    assert response.status_code == 409


def test_annotation_revision_conflict(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    created = client.post(
        f"/api/v1/hex-inspector/{evidence.id}/annotations",
        headers=auth_headers,
        json={"ranges": [[0, 4]], "title": "captura", "note": "OggS", "nature": "fact"},
    )
    assert created.status_code == 200
    thread = created.json()["thread_id"]
    stale = client.patch(
        f"/api/v1/hex-inspector/{evidence.id}/annotations/{thread}",
        headers=auth_headers,
        json={"ranges": [[0, 4]], "title": "outra", "revision": 0},
    )
    assert stale.status_code == 409
    ok = client.patch(
        f"/api/v1/hex-inspector/{evidence.id}/annotations/{thread}",
        headers=auth_headers,
        json={"ranges": [[0, 4]], "title": "captura revista", "revision": 1},
    )
    assert ok.status_code == 200
    assert ok.json()["revision"] == 2


def test_template_author_uses_unapproved_and_admin_approves(
    client, db_session, test_user, test_admin, auth_headers, admin_auth_headers
):
    source = """
meta:
  id: demo
  endian: le
seq:
  - id: assinatura
    contents: OggS
"""
    created = client.post(
        "/api/v1/hex-inspector/templates",
        headers=auth_headers,
        json={"name": "ogg", "source": source, "license": "CC0-1.0"},
    )
    assert created.status_code == 200
    assert created.json()["banner"] == "não aprovado"
    template_id = created.json()["id"]
    submitted = client.post(f"/api/v1/hex-inspector/templates/{template_id}/submit", headers=auth_headers)
    assert submitted.status_code == 200
    denied = client.post(f"/api/v1/hex-inspector/templates/{template_id}/approve", headers=auth_headers)
    assert denied.status_code == 403
    approved = client.post(f"/api/v1/hex-inspector/templates/{template_id}/approve", headers=admin_auth_headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["reviewed_by"]
    assert approved.json()["sha256"]


def test_structural_search_rejects_bad_grammar(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    bad = client.post(
        f"/api/v1/hex-inspector/{evidence.id}/search",
        headers=auth_headers,
        json={"mode": "structural", "pattern": "campo === 1"},
    )
    assert bad.status_code == 422
    missing = client.post(
        f"/api/v1/hex-inspector/{evidence.id}/search",
        headers=auth_headers,
        json={"mode": "structural", "pattern": "campo_inexistente = 1"},
    )
    assert missing.status_code == 200
    assert missing.json()["message"] == "campo não encontrado"


def test_index_rebuild_keeps_annotations(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    created = client.post(
        f"/api/v1/hex-inspector/{evidence.id}/annotations",
        headers=auth_headers,
        json={"ranges": [[0, 4]], "title": "captura", "nature": "fact"},
    )
    assert created.status_code == 200
    from app.config import get_settings
    from forensics.binary_map.index_store import index_path
    settings = get_settings()
    info = client.get(f"/api/v1/hex-inspector/{evidence.id}/info", headers=auth_headers).json()
    path = index_path(settings.RESULTS_DIR, str(evidence.id), evidence.sha256, info["format"])
    path.unlink()
    rebuilt = client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    assert rebuilt.status_code == 200
    marks = client.get(f"/api/v1/hex-inspector/{evidence.id}/annotations", headers=auth_headers)
    assert marks.json()["annotations"][0]["title"] == "captura"


def test_proof_records_hash_and_offset(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    proof = client.post(
        f"/api/v1/hex-inspector/{evidence.id}/materialize",
        headers=auth_headers,
        params={"offset": 0, "length": 16},
    )
    assert proof.status_code == 200
    body = proof.json()
    assert evidence.sha256 in body["text"]
    assert "offset: 0" in body["text"]
    assert body["template"] == "nenhum"
    assert body["reader_version"]
    assert Path(body["png"]).is_file()


TEMPLATE_V1 = "meta:\n  id: demo\nseq:\n  - id: assinatura\n    contents: OggS\n"
TEMPLATE_V2 = TEMPLATE_V1 + "  - id: versao\n    type: u1\n"


def test_draft_edits_in_place_and_approved_needs_new_version(client, auth_headers, admin_auth_headers):
    base = "/api/v1/hex-inspector/templates"
    created = client.post(base, headers=auth_headers, json={"name": "ogg", "source": TEMPLATE_V1}).json()
    edited = client.put(f"{base}/{created['id']}", headers=auth_headers, json={"name": "ogg cabeçalho", "source": TEMPLATE_V2})
    assert edited.status_code == 200
    assert edited.json()["id"] == created["id"] and edited.json()["source"] == TEMPLATE_V2
    assert edited.json()["name"] == "ogg cabeçalho" and edited.json()["version"] == 1
    bad = client.put(f"{base}/{created['id']}", headers=auth_headers, json={"name": "x", "source": "meta:\n  id: x\n  -fa-repeat: 0\n"})
    assert bad.status_code == 422 and "linha 3" in bad.json()["detail"]

    client.post(f"{base}/{created['id']}/submit", headers=auth_headers)
    resubmitted_edit = client.put(f"{base}/{created['id']}", headers=auth_headers, json={"name": "ogg cabeçalho", "source": TEMPLATE_V2})
    assert resubmitted_edit.json()["status"] == "draft"
    client.post(f"{base}/{created['id']}/submit", headers=auth_headers)
    returned = client.post(f"{base}/{created['id']}/return", headers=admin_auth_headers, json={"reason": " "})
    assert returned.status_code == 422
    client.post(f"{base}/{created['id']}/approve", headers=admin_auth_headers)

    frozen = client.put(f"{base}/{created['id']}", headers=auth_headers, json={"name": "x", "source": TEMPLATE_V1})
    assert frozen.status_code == 409
    version = client.post(f"{base}/{created['id']}/versions", headers=auth_headers, json={"name": "ogg cabeçalho", "source": TEMPLATE_V1})
    assert version.status_code == 200
    assert version.json()["status"] == "draft" and version.json()["version"] == 2
    assert version.json()["previous_id"] == created["id"]

    listed = {item["id"]: item for item in client.get(base, headers=auth_headers).json()["templates"]}
    assert listed[created["id"]]["status"] == "approved" and listed[created["id"]]["author"]


def test_proof_marks_unapproved_template(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    template = client.post(
        "/api/v1/hex-inspector/templates", headers=auth_headers, json={"name": "ogg", "source": TEMPLATE_V1}
    ).json()
    proof = client.post(
        f"/api/v1/hex-inspector/{evidence.id}/materialize",
        headers=auth_headers,
        params={"offset": 0, "length": 32, "template_id": template["id"]},
    ).json()
    assert proof["template"] == "ogg (NÃO APROVADO)"
    assert "template: ogg (NÃO APROVADO)" in proof["text"]
    assert template["sha256"] in proof["template_version"]


def _as_derivative(db_session, evidence, parent):
    evidence.extra_metadata = {**(evidence.extra_metadata or {}), "origin": "derived", "parent_evidence_id": str(parent.id)}
    db_session.commit()
    return evidence


def test_derivative_gets_same_acl_and_hash_check_as_original(
    client, db_session, sample_case, test_user, auth_headers
):
    from services.evidence_classification import is_derived

    parent = _upload(db_session, sample_case, test_user)
    other_file = Path(__file__).resolve().parents[1] / "fixtures" / "hex" / "gravacao_integra.opus"
    derived = _as_derivative(db_session, _upload(db_session, sample_case, test_user, other_file), parent)
    assert is_derived(derived)
    listed = client.get(f"/api/v1/cases/{sample_case.id}/derivatives", headers=auth_headers).json()
    assert str(derived.id) in {item["id"] for item in listed}

    info = client.get(f"/api/v1/hex-inspector/{derived.id}/info", headers=auth_headers)
    assert info.status_code == 200 and info.json()["sha256"] == derived.sha256
    first = client.get(f"/api/v1/hex-inspector/{derived.id}/bytes", params={"offset": 0, "length": 4}, headers=auth_headers)
    assert first.status_code == 200 and first.content == b"OggS"

    other = User(
        id=uuid.uuid4(),
        username="perito03",
        email="perito03@pf.gov.br",
        hashed_password=test_user.hashed_password,
        role="perito",
        is_active=True,
        password_set=True,
    )
    db_session.add(other)
    db_session.commit()
    from app.config import get_settings
    from jose import jwt

    settings = get_settings()
    token = jwt.encode({"sub": str(other.id), "role": other.role, "type": "access"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    for path in ("info", "bytes"):
        denied = client.get(f"/api/v1/hex-inspector/{derived.id}/{path}", headers={"Authorization": f"Bearer {token}"})
        assert denied.status_code == 404, path

    target = Path(derived.file_path)
    data = bytearray(target.read_bytes())
    data[5000] ^= 0xFF
    target.write_bytes(bytes(data))
    changed = client.post(f"/api/v1/hex-inspector/{derived.id}/index", headers=auth_headers)
    assert changed.status_code == 409
    assert changed.headers["x-hex-reason"] == "file_changed"


def test_partial_info_reports_how_far_the_structure_was_read(
    client, db_session, sample_case, test_user, auth_headers, monkeypatch
):
    import api.v1.endpoints.hex_inspector as hex_endpoint

    evidence = _upload(db_session, sample_case, test_user)
    assert client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers).status_code == 200
    full = client.get(f"/api/v1/hex-inspector/{evidence.id}/info", headers=auth_headers).json()
    assert full["partial"] is False and full["examined_until"] is None

    real_meta = hex_endpoint.meta

    def partial_meta(conn):
        out = real_meta(conn)
        out["partial"] = True
        out["stop_reason"] = "teste"
        return out

    monkeypatch.setattr(hex_endpoint, "meta", partial_meta)
    info = client.get(f"/api/v1/hex-inspector/{evidence.id}/info", headers=auth_headers).json()
    assert info["partial"] is True
    assert 0 < info["examined_until"] <= evidence.file_size
