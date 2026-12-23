"""Casos importados por VCP: cada elo confere com a chave que o assinou (A > B > C).

Tres instalacoes simuladas, cada uma com banco SQLite e chave Ed25519 proprios.
"""

import base64
import hashlib
import json
import uuid
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.custody_guards import install_custody_guards
from app.database import Base
from custody_tamper import custody_guards_disabled
from models.case import Case
from models.custody_record import CustodyRecord
from models.evidence import Evidence
from models.user import User
from services.case_transfer_service import CaseTransferService
from services.custody_service import CustodyService
from services.custody_signing_service import public_key_fingerprint
from services.forensic_integrity_service import ForensicIntegrityService


@dataclass
class Instance:
    name: str
    root: Path
    Session: sessionmaker
    key_b64: str
    fingerprint: str
    perito_id: uuid.UUID
    admin_id: uuid.UUID


def _new_instance(tmp_path: Path, name: str) -> Instance:
    root = tmp_path / name
    root.mkdir()
    engine = create_engine(f"sqlite:///{root / 'db.sqlite'}")
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        install_custody_guards(conn)
    Session = sessionmaker(bind=engine)
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    db = Session()
    perito = User(
        id=uuid.uuid4(), username=f"perito_{name}", email=f"perito_{name}@x.br",
        hashed_password="x", role="perito", is_active=True, password_set=True,
    )
    admin = User(
        id=uuid.uuid4(), username=f"admin_{name}", email=f"admin_{name}@x.br",
        hashed_password="x", role="admin", is_active=True, password_set=True,
    )
    db.add_all([perito, admin])
    db.commit()
    inst = Instance(
        name, root, Session, base64.b64encode(raw).decode(),
        public_key_fingerprint(key.public_key()), perito.id, admin.id,
    )
    db.close()
    return inst


@pytest.fixture
def instances(tmp_path, monkeypatch):
    made = {n: _new_instance(tmp_path, n) for n in ("A", "B", "C")}

    @contextmanager
    def active(name):
        inst = made[name]
        monkeypatch.setenv("CUSTODY_SIGNING_PRIVATE_KEY", inst.key_b64)
        monkeypatch.setenv("UPLOAD_DIR", str(inst.root / "uploads"))
        monkeypatch.setenv("DERIVATIVES_DIR", str(inst.root / "derivatives"))
        get_settings.cache_clear()
        db = inst.Session()
        try:
            yield db, inst
        finally:
            db.close()
            get_settings.cache_clear()

    yield made, active
    get_settings.cache_clear()


def _user(db, user_id):
    return db.get(User, user_id)


def _create_case_in_a(active) -> uuid.UUID:
    with active("A") as (db, inst):
        case = Case(
            id=uuid.uuid4(), protocol_number="ABC-0001", title="Origem A",
            description="", created_by=inst.perito_id, status="aberto",
        )
        db.add(case)
        data = b"bytes da evidencia em A"
        path = inst.root / "ev.bin"
        path.write_bytes(data)
        ev = Evidence(
            id=uuid.uuid4(), case_id=case.id, filename="ev.bin", original_filename="ev.bin",
            file_path=str(path), file_size=len(data), file_type="documento",
            mime_type="application/octet-stream", sha256=hashlib.sha256(data).hexdigest(),
            uploaded_by=inst.perito_id,
        )
        db.add(ev)
        db.commit()
        custody = CustodyService(db)
        custody.create_record(
            record_type="evidence_upload", case_id=case.id, evidence_id=ev.id,
            user_id=inst.perito_id, sha256_input=ev.sha256, sha256_output=ev.sha256,
        )
        custody.create_record(
            record_type="analysis_completed", case_id=case.id, user_id=inst.perito_id,
            details={"tecnica": "ela"},
        )
        return case.id


def _export(active, name, case_id, tmp_path) -> Path:
    with active(name) as (db, inst):
        out = tmp_path / f"{name}-{uuid.uuid4().hex[:6]}.vcp.zip"
        CaseTransferService(db).export_case(case_id, _user(db, inst.admin_id), out)
        return out


def _import(active, name, path):
    with active(name) as (db, inst):
        return CaseTransferService(db).import_case(path, _user(db, inst.perito_id))


def _forensic(active, name, case_id):
    with active(name) as (db, _):
        return ForensicIntegrityService(db).verify_case_forensic_integrity(case_id)


def _fingerprints(items):
    return {x["fingerprint"] for x in items}


def test_a_to_b_to_c_each_link_checked_with_its_own_key(instances, tmp_path):
    made, active = instances
    case_id = _create_case_in_a(active)

    pkg_ab = _export(active, "A", case_id, tmp_path)
    _import(active, "B", pkg_ab)
    with active("B") as (db, inst):
        CustodyService(db).create_record(
            record_type="analysis_completed", case_id=case_id, user_id=inst.perito_id,
            details={"tecnica": "prnu"},
        )

    rep_b = _forensic(active, "B", case_id)
    assert rep_b["valid"] is True, rep_b
    assert rep_b["status"] == "origin_unconfirmed"
    assert _fingerprints(rep_b["signatures"]["valid_origin"]) == {made["A"].fingerprint}
    assert rep_b["signatures"]["valid_local"] == 2  # case_imported e a analise em B

    pkg_bc = _export(active, "B", case_id, tmp_path)
    with zipfile.ZipFile(pkg_bc) as zf:
        keys = json.loads(zf.read("crypto/keys.json"))
        package = json.loads(zf.read("package.json"))
    assert {k["fingerprint"] for k in keys} == {made["A"].fingerprint, made["B"].fingerprint}
    assert {k["fingerprint"] for k in package["signing_keys"]} == {made["A"].fingerprint, made["B"].fingerprint}

    result = _import(active, "C", pkg_bc)
    assert result["chain_valid"] is True
    rep_c = _forensic(active, "C", case_id)
    assert rep_c["valid"] is True, rep_c
    assert rep_c["status"] == "origin_unconfirmed"
    by_key = {}
    for item in rep_c["signatures"]["valid_origin"]:
        by_key[item["fingerprint"]] = by_key.get(item["fingerprint"], 0) + 1
    # A: 2 elos; B: case_imported + analise
    assert by_key == {made["A"].fingerprint: 2, made["B"].fingerprint: 2}
    assert rep_c["signatures"]["valid_local"] == 1
    assert rep_c["signatures"]["invalid"] == []


def test_tampered_link_from_origin_stays_accused_in_c(instances, tmp_path):
    made, active = instances
    case_id = _create_case_in_a(active)
    _import(active, "B", _export(active, "A", case_id, tmp_path))
    _import(active, "C", _export(active, "B", case_id, tmp_path))

    with active("C") as (db, _):
        svc = CustodyService(db)
        first = db.query(CustodyRecord).filter_by(case_id=case_id, chain_sequence=1).one()
        with custody_guards_disabled(db):
            first.details = {"adulterado": True}
            db.flush()
            first.record_hash = svc._compute_hash(first)
        db.commit()

    rep = _forensic(active, "C", case_id)
    assert rep["valid"] is False
    assert rep["status"] == "compromised"
    assert [x["chain_sequence"] for x in rep["signatures"]["invalid"]] == [1]


def test_tampered_package_signature_is_refused_on_import(instances, tmp_path):
    made, active = instances
    case_id = _create_case_in_a(active)
    pkg = _export(active, "A", case_id, tmp_path)
    forged = tmp_path / "forged.vcp.zip"
    with zipfile.ZipFile(pkg) as src, zipfile.ZipFile(forged, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "case/custody_records.json":
                records = json.loads(data)
                records[0]["system_signature"] = base64.b64encode(b"x" * 64).decode()
                data = json.dumps(records).encode()
            dst.writestr(item, data)
    with pytest.raises(HTTPException) as exc:
        _import(active, "B", forged)
    assert exc.value.status_code == 422


def _import_like_old_version(active, name, path, monkeypatch):
    """Importacao feita por versao antiga: o elo case_imported nao guardou a chave."""
    monkeypatch.setattr(CaseTransferService, "_package_keys", staticmethod(lambda payload, issues=None: []))
    try:
        with active(name) as (db, inst):
            svc = CaseTransferService(db)
            monkeypatch.setattr(svc, "_validate_signatures", lambda payload, issues: {"ok": True, "checked": 0, "invalid": []})
            monkeypatch.setattr(svc, "_validate_closures", lambda payload, issues: {"ok": True, "invalid": []})
            return svc.import_case(path, _user(db, inst.perito_id))
    finally:
        monkeypatch.undo()


def test_missing_origin_key_is_reported_not_compromised_and_admin_recovers_with_original_vcp(
    instances, tmp_path, monkeypatch
):
    made, active = instances
    case_id = _create_case_in_a(active)
    pkg_ab = _export(active, "A", case_id, tmp_path)
    _import_like_old_version(active, "B", pkg_ab, monkeypatch)
    # _import_like_old_version desfez o monkeypatch das chaves de instancia; reativa
    made, active = instances

    rep = _forensic(active, "B", case_id)
    assert rep["valid"] is True
    assert rep["status"] == "origin_key_missing"
    assert len(rep["signatures"]["origin_key_missing"]) == 2
    assert rep["signatures"]["invalid"] == []

    # Outro VCP (package_sha256 diferente) nao serve
    other = _export(active, "A", case_id, tmp_path)
    with active("B") as (db, inst):
        with pytest.raises(HTTPException) as exc:
            CaseTransferService(db).recover_origin_keys(case_id, other, _user(db, inst.admin_id))
        assert exc.value.status_code == 409
        with pytest.raises(HTTPException) as exc:
            CaseTransferService(db).recover_origin_keys(case_id, pkg_ab, _user(db, inst.perito_id))
        assert exc.value.status_code == 403
        out = CaseTransferService(db).recover_origin_keys(case_id, pkg_ab, _user(db, inst.admin_id))
    assert [k["fingerprint"] for k in out["keys_added"]] == [made["A"].fingerprint]
    assert out["keys_added"][0]["records_verified"] == 2

    rep = _forensic(active, "B", case_id)
    assert rep["status"] == "origin_unconfirmed"
    assert _fingerprints(rep["signatures"]["valid_origin"]) == {made["A"].fingerprint}
    with active("B") as (db, _):
        types = [r.record_type for r in db.query(CustodyRecord).filter_by(case_id=case_id).order_by(CustodyRecord.chain_sequence)]
    assert types[-1] == "origin_keys_recovered"

    # Elo adulterado continua acusado mesmo com a chave recuperada
    with active("B") as (db, _):
        svc = CustodyService(db)
        rec = db.query(CustodyRecord).filter_by(case_id=case_id, chain_sequence=2).one()
        with custody_guards_disabled(db):
            rec.details = {"adulterado": True}
            db.flush()
            rec.record_hash = svc._compute_hash(rec)
        db.commit()
    rep = _forensic(active, "B", case_id)
    assert rep["status"] == "compromised"


def test_missing_key_travels_as_declared_unverified_to_next_instance(instances, tmp_path, monkeypatch):
    made, active = instances
    case_id = _create_case_in_a(active)
    _import_like_old_version(active, "B", _export(active, "A", case_id, tmp_path), monkeypatch)
    made, active = instances

    pkg_bc = _export(active, "B", case_id, tmp_path)
    with zipfile.ZipFile(pkg_bc) as zf:
        assert len(json.loads(zf.read("package.json"))["unverified_record_ids"]) == 2
    _import(active, "C", pkg_bc)
    rep = _forensic(active, "C", case_id)
    assert rep["valid"] is True
    assert rep["status"] == "origin_key_missing"
    assert len(rep["signatures"]["origin_key_missing"]) == 2
