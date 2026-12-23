"""API do painel hexadecimal: ACL, índice, marcação e template."""

from __future__ import annotations

import io
import json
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


def _export(client, evidence, headers, **body):
    return client.post(f"/api/v1/hex-inspector/{evidence.id}/export", headers=headers, json=body)


def _text(db_session, derivatives, suffix):
    from models.evidence import Evidence

    item = next(d for d in derivatives if d["original_filename"].endswith(suffix))
    return Path(db_session.get(Evidence, uuid.UUID(item["id"])).file_path).read_text(encoding="utf-8")


def test_export_saves_derivatives_with_custody_and_exploring_does_not(client, db_session, sample_case, test_user, auth_headers):
    from models.custody_record import CustodyRecord

    evidence = _upload(db_session, sample_case, test_user)
    client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    client.get(f"/api/v1/hex-inspector/{evidence.id}/overlay", headers=auth_headers)
    saved = db_session.query(CustodyRecord).filter(CustodyRecord.record_type == "derivative_saved")
    assert saved.count() == 0

    response = _export(client, evidence, auth_headers, kind="quadro", offset=0, length=16)
    assert response.status_code == 201, response.text
    body = response.json()
    assert [d["file_type"] for d in body["derivatives"]] == ["imagem", "documento"]
    text = _text(db_session, body["derivatives"], ".txt")
    assert evidence.sha256 in text and "offset: 0" in text and "template: nenhum" in text
    assert saved.count() == 2
    details = saved.first().details
    assert details["parent_inputs"][0]["sha256"] == evidence.sha256
    assert details["parameters"]["export_kind"] == "quadro" and details["parameters"]["reader_version"]

    again = _export(client, evidence, auth_headers, kind="quadro", offset=0, length=16).json()
    assert again["already_saved"] and {d["id"] for d in again["derivatives"]} == {d["id"] for d in body["derivatives"]}
    assert saved.count() == 2


def _hex_jobs(db_session, evidence):
    from models.analysis_job import AnalysisJob

    return db_session.query(AnalysisJob).filter(AnalysisJob.evidence_id == evidence.id, AnalysisJob.technique == "hex_inspector").all()


def _reproduce(db_session, job):
    from services.job_service import JobService

    return JobService(db_session).reproduce_job(job.id)


def test_one_reading_is_one_job_and_each_derivative_keeps_its_recipe(client, db_session, sample_case, test_user, auth_headers):
    from core.preview_cleanup import remove_job_preview_by_id
    from models.custody_record import CustodyRecord
    from models.evidence import Evidence

    evidence = _upload(db_session, sample_case, test_user)
    other = _upload(db_session, sample_case, test_user, FIXTURE.with_name("crc.opus"))
    assert _export(client, evidence, auth_headers, kind="bytes", offset=evidence.file_size, length=1).status_code == 422
    assert _hex_jobs(db_session, evidence) == []

    requests = [dict(kind="entropia"), dict(kind="quadro", offset=0, length=16), dict(kind="quadro", offset=32, length=8),
                dict(kind="histograma"), dict(kind="achados"), dict(kind="estrutura"), dict(kind="campo", node_id=1),
                dict(kind="comparacao", reference_id=str(other.id))]
    ids = []
    for number, request in enumerate(requests):
        body = _export(client, evidence, auth_headers, **request)
        assert body.status_code == 201, body.text
        ids += [d["id"] for d in body.json()["derivatives"]]
        (job,) = _hex_jobs(db_session, evidence)
        if number == 0:
            frozen = json.dumps([job.parameters, job.runtime_manifest, job.result_sha256], sort_keys=True)
        if number == 3:  # a limpeza periódica apaga a pasta do job entre um salvamento e outro
            assert remove_job_preview_by_id(job.id, db_session)
    db_session.refresh(job)
    assert json.dumps([job.parameters, job.runtime_manifest, job.result_sha256], sort_keys=True) == frozen
    assert "export_kind" not in job.parameters

    rows = [db_session.get(Evidence, uuid.UUID(i)) for i in ids]
    assert len(set(ids)) == 11 and {r.extra_metadata["source_job_id"] for r in rows} == {str(job.id)}
    assert [r.extra_metadata["parameters"]["offset"] for r in rows if r.extra_metadata["parameters"]["export_kind"] == "quadro"] == [0, 0, 32, 32]
    assert rows[0].extra_metadata["artifact_role"] == "hex_inspector_entropia" and "Entropia" in rows[0].extra_metadata["procedure_summary"]
    assert db_session.query(CustodyRecord).filter(CustodyRecord.record_type == "derivative_saved", CustodyRecord.job_id == job.id).count() == 11

    report = _reproduce(db_session, job)
    assert report["status"] == "MATCH", report
    assert len(report["derivatives"]) == 11 and "11 de 11" in report["message"]


def test_reproduction_catches_a_wrong_derivative_and_a_wrong_index(client, db_session, sample_case, test_user, auth_headers):
    import sqlite3

    from app.config import get_settings
    from models.evidence import Evidence

    evidence = _upload(db_session, sample_case, test_user)
    client.post(f"/api/v1/hex-inspector/{evidence.id}/index", headers=auth_headers)
    (index,) = (Path(get_settings().RESULTS_DIR) / "hex-index" / str(evidence.id)).rglob("*.sqlite")
    conn = sqlite3.connect(index)
    conn.execute("UPDATE nodes SET display = 'adulterado' WHERE id = 2")
    conn.commit()
    conn.close()
    _export(client, evidence, auth_headers, kind="estrutura")
    (job,) = _hex_jobs(db_session, evidence)
    report = _reproduce(db_session, job)
    assert report["status"] == "MISMATCH" and not report["artifact_match"] and report["derivatives"][0]["status"] == "MISMATCH"

    clean = _upload(db_session, sample_case, test_user, FIXTURE.with_name("crc.opus"))
    saved = _export(client, clean, auth_headers, kind="entropia").json()["derivatives"][0]
    (job,) = _hex_jobs(db_session, clean)
    row = db_session.get(Evidence, uuid.UUID(saved["id"]))
    row.sha256 = "0" * 64
    db_session.commit()
    report = _reproduce(db_session, job)
    assert report["status"] == "MISMATCH" and report["artifact_match"]


def test_deleted_file_can_be_saved_again_without_a_new_job(client, db_session, sample_case, test_user, auth_headers):
    from datetime import datetime, timezone

    from models.evidence import Evidence

    evidence = _upload(db_session, sample_case, test_user)
    first = _export(client, evidence, auth_headers, kind="histograma").json()["derivatives"]
    db_session.get(Evidence, uuid.UUID(first[0]["id"])).deleted_at = datetime.now(timezone.utc)
    db_session.commit()
    again = _export(client, evidence, auth_headers, kind="histograma").json()
    assert not again["already_saved"]
    assert again["derivatives"][0]["id"] != first[0]["id"] and again["derivatives"][1]["id"] == first[1]["id"]
    assert len(_hex_jobs(db_session, evidence)) == 1


def test_job_from_the_old_model_still_works(client, db_session, sample_case, test_user, auth_headers):
    """Antes, cada salvamento era um job com `export_kind`. Ele continua reproduzível e não é salvo de novo."""
    from forensics.binary_map import READER_BUNDLE_VERSION
    from services.derivative_service import DerivativeService
    from services.job_service import JobService

    evidence = _upload(db_session, sample_case, test_user)
    params = {"export_kind": "entropia", "evidence_id": str(evidence.id), "evidence_sha256": evidence.sha256, "reader_version": READER_BUNDLE_VERSION}
    service = JobService(db_session)
    old = service.run_job(service.submit_job(evidence.id, "hex_inspector", params, test_user.id).id)
    assert old.status == "completed", old.error_message
    row = DerivativeService(db_session).save_from_job(old.id, "entropia.png", test_user.id, label="Entropia")
    assert row.extra_metadata["artifact_role"] == "hex_inspector_entropia"
    assert _reproduce(db_session, old)["status"] == "MATCH"
    again = _export(client, evidence, auth_headers, kind="entropia").json()
    assert again["already_saved"] and again["derivatives"][0]["id"] == str(row.id)
    _export(client, evidence, auth_headers, kind="achados")
    assert len(_hex_jobs(db_session, evidence)) == 2


def test_export_compares_only_inside_the_case_and_records_both_parents(client, db_session, sample_case, test_user, auth_headers):
    from models.evidence import Evidence

    evidence = _upload(db_session, sample_case, test_user)
    assert _export(client, evidence, auth_headers, kind="comparacao").status_code == 422
    other = _upload(db_session, sample_case, test_user, FIXTURE.with_name("crc.opus"))
    body = _export(client, evidence, auth_headers, kind="comparacao", reference_id=str(other.id))
    assert body.status_code == 201, body.text
    row = db_session.get(Evidence, uuid.UUID(body.json()["derivatives"][0]["id"]))
    assert row.mime_type == "text/csv"
    assert row.extra_metadata["parent_evidence_ids"] == [str(evidence.id), str(other.id)]


def test_export_refuses_bad_requests_and_closed_case(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    assert _export(client, evidence, auth_headers, kind="nada").status_code == 422
    outside = _export(client, evidence, auth_headers, kind="bytes", offset=evidence.file_size, length=1)
    assert outside.status_code == 422 and "fora do arquivo" in outside.json()["detail"]
    sample_case.status = "fechado"
    db_session.commit()
    assert _export(client, evidence, auth_headers, kind="achados").status_code in (403, 409, 422)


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


def test_author_deletes_own_template_and_only_admin_retires_an_approved_one(
    client, db_session, sample_case, test_user, auth_headers, admin_auth_headers
):
    from models.hex_panel import HexTemplate

    base = "/api/v1/hex-inspector/templates"

    def new():
        return client.post(base, headers=auth_headers, json={"name": "t", "source": TEMPLATE_V1}).json()["id"]

    def listed(headers):
        return {item["id"] for item in client.get(base, headers=headers).json()["templates"]}

    evidence = _upload(db_session, sample_case, test_user)
    draft = new()
    _export(client, evidence, auth_headers, kind="quadro", offset=0, length=8, template_id=draft)
    assert client.delete(f"{base}/{draft}", headers=admin_auth_headers).status_code == 403
    assert client.delete(f"{base}/{draft}", headers=auth_headers).json() == {"result": "deleted"}
    assert draft not in listed(auth_headers) and db_session.get(HexTemplate, uuid.UUID(draft)) is None
    assert client.delete(f"{base}/{draft}", headers=auth_headers).status_code == 404
    (job,) = _hex_jobs(db_session, evidence)
    assert _reproduce(db_session, job)["status"] == "MATCH"  # o derivado não depende do template existir

    approved = new()
    client.post(f"{base}/{approved}/submit", headers=auth_headers)
    client.post(f"{base}/{approved}/approve", headers=admin_auth_headers)
    assert client.delete(f"{base}/{approved}", headers=auth_headers).status_code == 403
    assert client.delete(f"{base}/{approved}", headers=admin_auth_headers).json() == {"result": "retired"}
    assert approved not in listed(auth_headers) | listed(admin_auth_headers)
    assert client.post(f"/api/v1/hex-inspector/{evidence.id}/templates/{approved}/apply", headers=auth_headers).status_code == 404
    row = db_session.get(HexTemplate, uuid.UUID(approved))
    assert row.status == "retired" and row.reviewed_by and row.source == TEMPLATE_V1


def test_proof_marks_unapproved_template(client, db_session, sample_case, test_user, auth_headers):
    evidence = _upload(db_session, sample_case, test_user)
    template = client.post(
        "/api/v1/hex-inspector/templates", headers=auth_headers, json={"name": "ogg", "source": TEMPLATE_V1}
    ).json()
    body = _export(client, evidence, auth_headers, kind="quadro", offset=0, length=32, template_id=template["id"]).json()
    text = _text(db_session, body["derivatives"], ".txt")
    assert "template: ogg (NÃO APROVADO)" in text and template["sha256"] in text
    assert "00000000  assinatura" in text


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
