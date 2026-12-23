"""Selo conferido antes de cada elo novo: divergencia nao e selada por cima.

O atacante simulado tem acesso ao banco e desliga a barreira para remover ou
alterar elos. Depois, um evento legitimo acontece no caso.
"""

import pytest

from custody_tamper import custody_guards_disabled
from models.case import Case
from models.custody_record import CustodyRecord
from services.custody_service import SEAL_DECISION_RECORD_TYPE, CustodyService
from services.forensic_integrity_service import ForensicIntegrityService


def _chain(db, case, user, n=4):
    svc = CustodyService(db)
    for i in range(n):
        svc.create_record(
            record_type="evidence_upload", case_id=case.id, user_id=user.id, details={"n": i}
        )
    assert svc.verify_chain(case.id)["valid"] is True


def _records(db, case_id):
    return (
        db.query(CustodyRecord)
        .filter(CustodyRecord.case_id == case_id)
        .order_by(CustodyRecord.chain_sequence)
        .all()
    )


def _new_event(db, case, user):
    return CustodyService(db).create_record(
        record_type="analysis_completed", case_id=case.id, user_id=user.id, details={"depois": True}
    )


def _remove_last(db, case_id, k):
    with custody_guards_disabled(db):
        for rec in _records(db, case_id)[-k:]:
            db.delete(rec)
    db.commit()


@pytest.mark.parametrize("removed", [1, 2])
def test_removed_last_links_stay_accused_after_new_event(db_session, sample_case, test_user, removed):
    _chain(db_session, sample_case, test_user)
    sealed_hash = db_session.get(Case, sample_case.id).custody_seal_record_hash
    _remove_last(db_session, sample_case.id, removed)

    svc = CustodyService(db_session)
    assert svc.verify_chain(sample_case.id)["valid"] is False

    _new_event(db_session, sample_case, test_user)
    db_session.expire_all()
    after = svc.verify_chain(sample_case.id)
    assert after["valid"] is False
    assert after["reason"] == "custody_seal_invalid:last_record_hash_mismatch"
    assert after["compromised"] is True
    case = db_session.get(Case, sample_case.id)
    assert case.custody_seal_record_hash == sealed_hash  # selo antigo preservado
    assert len(_records(db_session, sample_case.id)) == 4 - removed + 1

    # Mais eventos tambem nao selam por cima
    _new_event(db_session, sample_case, test_user)
    assert svc.verify_chain(sample_case.id)["valid"] is False


def test_altered_last_link_with_recomputed_hash_stays_accused_after_new_event(
    db_session, sample_case, test_user
):
    _chain(db_session, sample_case, test_user)
    svc = CustodyService(db_session)
    last = _records(db_session, sample_case.id)[-1]
    with custody_guards_disabled(db_session):
        last.details = {"n": 999}
        db_session.flush()
        last.record_hash = svc._compute_hash(last)
    db_session.commit()

    assert svc.verify_chain_links(sample_case.id)["valid"] is True  # hash recalculado
    _new_event(db_session, sample_case, test_user)
    after = svc.verify_chain(sample_case.id)
    assert after["valid"] is False
    assert after["reason"] == "custody_seal_invalid:last_record_hash_mismatch"

    report = ForensicIntegrityService(db_session).verify_case_forensic_integrity(sample_case.id)
    assert report["status"] == "compromised"
    assert [x["chain_sequence"] for x in report["signatures"]["invalid"]] == [4]


def test_admin_decision_is_own_link_and_keeps_the_old_seal(db_session, sample_case, test_user, test_admin):
    _chain(db_session, sample_case, test_user)
    case = db_session.get(Case, sample_case.id)
    old = (case.custody_seal, case.custody_seal_signature, case.custody_seal_record_hash)
    _remove_last(db_session, sample_case.id, 1)
    _new_event(db_session, sample_case, test_user)
    svc = CustodyService(db_session)

    with pytest.raises(PermissionError):
        svc.record_seal_divergence_decision(sample_case.id, test_user, "reconhecer", "perito nao decide isto")
    with pytest.raises(ValueError):
        svc.record_seal_divergence_decision(sample_case.id, test_admin, "reconhecer", "curta")

    rec = svc.record_seal_divergence_decision(
        sample_case.id, test_admin, "reconhecer_divergencia", "Elo 4 removido por fora; boletim interno 12/2026"
    )
    assert rec.record_type == SEAL_DECISION_RECORD_TYPE
    divergence = rec.details["divergence"]
    assert (divergence["seal"], divergence["seal_signature"], divergence["sealed_record_hash"]) == old
    assert divergence["sealed_record_present"] is False
    assert divergence["reason"] == "last_record_hash_mismatch"

    chain = svc.verify_chain(sample_case.id)
    assert chain["valid"] is True
    assert chain["acknowledged_divergences"][0]["justification"].startswith("Elo 4 removido")

    report = ForensicIntegrityService(db_session).verify_case_forensic_integrity(sample_case.id)
    assert report["status"] == "divergence_acknowledged"
    assert any("reconhecida pelo administrador" in w for w in report["warnings"])

    with pytest.raises(ValueError):
        svc.record_seal_divergence_decision(sample_case.id, test_admin, "reconhecer", "sem divergencia agora")


def test_seal_decision_endpoint_is_admin_only(client, db_session, sample_case, test_user, auth_headers, admin_auth_headers):
    _chain(db_session, sample_case, test_user)
    _remove_last(db_session, sample_case.id, 1)
    body = {"justification": "Remocao confirmada pela auditoria de 23/12"}
    r = client.post(f"/api/v1/audit/case/{sample_case.id}/seal-decision", json=body, headers=auth_headers)
    assert r.status_code == 403
    r = client.post(f"/api/v1/audit/case/{sample_case.id}/seal-decision", json=body, headers=admin_auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["chain"]["valid"] is True


def test_first_record_seals_new_case_and_normal_flow_keeps_sealing(db_session, sample_case, test_user):
    _chain(db_session, sample_case, test_user, n=3)
    svc = CustodyService(db_session)
    _new_event(db_session, sample_case, test_user)
    assert svc.verify_chain(sample_case.id)["valid"] is True
    case = db_session.get(Case, sample_case.id)
    assert case.custody_seal_record_hash == _records(db_session, sample_case.id)[-1].record_hash


def test_system_alert_listed_for_admin_only_and_acknowledged_with_note(
    client, db_session, auth_headers, admin_auth_headers
):
    from app.db_migrations import raise_system_alert

    raise_system_alert(db_session.connection(), "custody_guards_missing", "Gatilho ausente", {"missing": ["x"]})
    db_session.commit()
    assert client.get("/api/v1/audit/system-alerts", headers=auth_headers).json() == {"alerts": [], "open": 0}
    listed = client.get("/api/v1/audit/system-alerts", headers=admin_auth_headers).json()
    assert listed["open"] == 1
    alert_id = listed["alerts"][0]["id"]
    url = f"/api/v1/audit/system-alerts/{alert_id}/acknowledge"
    assert client.post(url, json={"note": "Conferido"}, headers=admin_auth_headers).status_code == 422
    assert client.post(url, json={"note": "Auditoria comparada: nada mudou"}, headers=auth_headers).status_code == 403
    r = client.post(url, json={"note": "Auditoria comparada: nada mudou"}, headers=admin_auth_headers)
    assert r.status_code == 200 and r.json()["acknowledged_at"]
    assert client.post(url, json={"note": "Auditoria comparada: nada mudou"}, headers=admin_auth_headers).status_code == 409
    after = client.get("/api/v1/audit/system-alerts", headers=admin_auth_headers).json()
    assert after["open"] == 0 and len(after["alerts"]) == 1


def test_origin_key_recovery_endpoint_is_admin_only(client, sample_case, auth_headers):
    r = client.post(
        f"/api/v1/cases/{sample_case.id}/origin-keys",
        files={"file": ("x.vcp.zip", b"PK\x05\x06" + b"\x00" * 18, "application/zip")},
        headers=auth_headers,
    )
    assert r.status_code == 403
