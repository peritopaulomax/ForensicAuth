"""Reinicio da API nao pode ocultar adulteracao da cadeia de custodia.

Simula o ``lifespan`` (migracoes de startup) sobre um banco SQLite em arquivo
ja adulterado e exige que ``verify_chain`` continue acusando a adulteracao.
O atacante simulado remove a barreira do banco antes de adulterar.
"""

import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.db_migrations import (
    ensure_case_custody_seal_columns,
    ensure_case_custody_seal_values,
    ensure_custody_chain_sequence_column,
    ensure_custody_immutability_guards,
    ensure_custody_signing_columns,
)
from custody_tamper import custody_guards_disabled
from models.case import Case
from models.custody_record import CustodyRecord
from models.user import User
from services.custody_service import CustodyService


def _simulate_api_restart(engine) -> None:
    """Mesma ordem relevante de ``app.main.lifespan``."""
    ensure_custody_chain_sequence_column(engine)
    ensure_custody_signing_columns(engine)
    ensure_custody_immutability_guards(engine)
    ensure_case_custody_seal_columns(engine)
    ensure_case_custody_seal_values(engine)


@pytest.fixture
def file_db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'restart.db'}")
    Base.metadata.create_all(bind=engine)
    ensure_custody_signing_columns(engine)
    ensure_case_custody_seal_columns(engine)
    ensure_custody_immutability_guards(engine)
    Session = sessionmaker(bind=engine)

    db = Session()
    user = User(
        id=uuid.uuid4(),
        username="perito_restart",
        email="perito_restart@pf.gov.br",
        hashed_password="x",
        role="perito",
        is_active=True,
        password_set=True,
    )
    case = Case(
        id=uuid.uuid4(),
        protocol_number="CASO-RESTART-0001",
        title="Restart",
        description="",
        created_by=user.id,
        status="aberto",
    )
    db.add_all([user, case])
    db.commit()
    service = CustodyService(db)
    for i in range(3):
        service.create_record(
            record_type="evidence_upload",
            case_id=case.id,
            user_id=user.id,
            sha256_input=f"{i}" * 64,
            details={"n": i},
        )
    assert service.verify_chain(case.id)["valid"] is True
    case_id = case.id
    db.close()

    yield engine, Session, case_id
    engine.dispose()


def _records(db, case_id):
    return (
        db.query(CustodyRecord)
        .filter(CustodyRecord.case_id == case_id)
        .order_by(CustodyRecord.chain_sequence)
        .all()
    )


def _verify(Session, case_id):
    db = Session()
    try:
        return CustodyService(db).verify_chain(case_id)
    finally:
        db.close()


def test_tampered_content_stays_detected_after_restart(file_db):
    """Conteudo de um elo intermediario alterado sem recalcular hash."""
    engine, Session, case_id = file_db
    db = Session()
    with custody_guards_disabled(db):
        _records(db, case_id)[1].sha256_input = "f" * 64
    db.commit()
    db.close()

    before = _verify(Session, case_id)
    assert before["valid"] is False
    assert before["reason"] == "record_hash_mismatch"

    _simulate_api_restart(engine)

    after = _verify(Session, case_id)
    assert after["valid"] is False, f"adulteracao ocultada apos restart: {after}"
    assert after["reason"] == "record_hash_mismatch", after


def test_tampered_content_plus_cleared_seal_stays_detected(file_db):
    """Atacante com acesso ao banco altera um elo e apaga o selo do caso."""
    engine, Session, case_id = file_db
    db = Session()
    with custody_guards_disabled(db):
        _records(db, case_id)[1].sha256_input = "f" * 64
    case = db.get(Case, case_id)
    case.custody_seal = None
    case.custody_seal_signature = None
    case.custody_seal_record_hash = None
    case.custody_seal_timestamp = None
    db.commit()
    db.close()

    assert _verify(Session, case_id)["valid"] is False

    _simulate_api_restart(engine)

    after = _verify(Session, case_id)
    assert after["valid"] is False, f"adulteracao ocultada apos restart: {after}"


def test_valid_chain_without_seal_is_sealed_on_restart(file_db):
    """Backfill legitimo (casos anteriores ao selo) continua funcionando."""
    engine, Session, case_id = file_db
    db = Session()
    hashes_before = [(r.record_hash, r.system_signature) for r in _records(db, case_id)]
    case = db.get(Case, case_id)
    case.custody_seal = None
    case.custody_seal_signature = None
    case.custody_seal_record_hash = None
    case.custody_seal_timestamp = None
    db.commit()
    db.close()

    _simulate_api_restart(engine)

    assert _verify(Session, case_id)["valid"] is True
    db = Session()
    assert [(r.record_hash, r.system_signature) for r in _records(db, case_id)] == hashes_before
    db.close()


def test_deleted_middle_record_plus_cleared_seal_stays_detected(file_db):
    """Remocao de elo intermediario (gera orfao) + selo apagado."""
    engine, Session, case_id = file_db
    db = Session()
    with custody_guards_disabled(db):
        db.delete(_records(db, case_id)[1])
    case = db.get(Case, case_id)
    case.custody_seal = None
    case.custody_seal_signature = None
    case.custody_seal_record_hash = None
    case.custody_seal_timestamp = None
    db.commit()
    db.close()

    assert _verify(Session, case_id)["valid"] is False

    _simulate_api_restart(engine)

    after = _verify(Session, case_id)
    assert after["valid"] is False, f"remocao ocultada apos restart: {after}"
