"""Cenarios de custodia em PostgreSQL real (trava de linha, selo, gatilho ausente, migracao unica).

Roda so com FORENSICAUTH_TEST_POSTGRES_URL apontando para um banco descartavel
(o teste apaga e recria o schema inteiro).
"""

import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.custody_guards import install_custody_guards
from app.database import Base
from app.db_migrations import (
    ensure_custody_admin_tables,
    ensure_custody_immutability_guards,
    guards_marker_file,
    seal_legacy_cases_once,
)
from models.case import Case
from models.custody_record import CustodyRecord
from models.user import User
from services.case_restore_service import CaseRestoreService
from services.custody_service import CustodyService

URL = os.environ.get("FORENSICAUTH_TEST_POSTGRES_URL", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not URL, reason="FORENSICAUTH_TEST_POSTGRES_URL nao definido"),
]


def _drop_everything(engine):
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


@pytest.fixture
def pg():
    engine = create_engine(URL)
    _drop_everything(engine)
    Base.metadata.create_all(bind=engine)
    guards_marker_file(engine).unlink(missing_ok=True)
    ensure_custody_admin_tables(engine)
    ensure_custody_immutability_guards(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    user = User(
        id=uuid.uuid4(), username="perito_pg", email="perito_pg@pf.gov.br",
        hashed_password="x", role="perito", is_active=True, password_set=True,
    )
    admin = User(
        id=uuid.uuid4(), username="admin_pg", email="admin_pg@pf.gov.br",
        hashed_password="x", role="admin", is_active=True, password_set=True,
    )
    case = Case(
        id=uuid.uuid4(), protocol_number="CASO-PG-0002", title="PG", description="",
        created_by=user.id, status="aberto",
    )
    db.add_all([user, admin, case])
    db.commit()
    svc = CustodyService(db)
    for i in range(3):
        svc.create_record(record_type="evidence_upload", case_id=case.id, user_id=user.id, details={"n": i})
    ids = (case.id, user.id, admin.id)
    db.close()
    yield engine, Session, ids
    guards_marker_file(engine).unlink(missing_ok=True)
    _drop_everything(engine)
    engine.dispose()


def _drop_guards(conn):
    conn.execute(text("DROP TRIGGER IF EXISTS trg_custody_no_update_delete ON custody_records"))
    conn.execute(text("DROP TRIGGER IF EXISTS trg_custody_no_truncate ON custody_records"))


def test_create_record_waits_for_case_row_lock(pg):
    """Outro processo (sessao) com a linha do caso travada bloqueia o elo novo."""
    engine, Session, (case_id, user_id, _) = pg
    holder = Session()
    CustodyService(holder).create_record(
        record_type="analysis_completed", case_id=case_id, user_id=user_id, details={}, commit=False
    )
    errors = []

    def other():
        db = Session()
        try:
            db.execute(text("SET lock_timeout = '300ms'"))
            CustodyService(db).create_record(
                record_type="analysis_completed", case_id=case_id, user_id=user_id, details={}
            )
        except OperationalError as exc:
            errors.append(exc)
        finally:
            db.close()

    t = threading.Thread(target=other)
    t.start()
    t.join(10)
    holder.commit()
    holder.close()
    assert errors and "lock" in str(errors[0]).lower()

    db = Session()
    assert CustodyService(db).verify_chain(case_id)["valid"] is True
    assert db.query(CustodyRecord).filter_by(case_id=case_id).count() == 4
    db.close()


def test_restore_case_locks_case_row(pg, tmp_path):
    engine, Session, (case_id, user_id, _) = pg
    holder = Session()
    holder.query(Case).filter(Case.id == case_id).with_for_update().one()
    db = Session()
    db.execute(text("SET lock_timeout = '300ms'"))
    with pytest.raises(OperationalError, match="lock"):
        CaseRestoreService(db).restore_case(case_id, tmp_path / "nao-usado.vcp.zip", db.get(User, user_id))
    db.rollback()
    db.close()
    holder.rollback()
    holder.close()


def test_removed_last_link_stays_accused_after_new_event_pg(pg):
    engine, Session, (case_id, user_id, _) = pg
    with engine.begin() as conn:
        _drop_guards(conn)
        conn.execute(
            text("DELETE FROM custody_records WHERE case_id = :c AND chain_sequence = 3"),
            {"c": case_id},
        )
        install_custody_guards(conn)
    db = Session()
    CustodyService(db).create_record(record_type="analysis_completed", case_id=case_id, user_id=user_id, details={})
    result = CustodyService(db).verify_chain(case_id)
    db.close()
    assert result["valid"] is False
    assert result["reason"] == "custody_seal_invalid:last_record_hash_mismatch"


def test_missing_trigger_on_migrated_pg_raises_alert_before_reinstall(pg):
    engine, Session, _ = pg
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE custody_records DISABLE TRIGGER trg_custody_no_update_delete"))
    ensure_custody_immutability_guards(engine)
    with engine.connect() as conn:
        alerts = conn.execute(text("SELECT kind FROM system_alerts")).scalars().all()
        enabled = conn.execute(
            text(
                "SELECT tgenabled FROM pg_trigger WHERE tgname = 'trg_custody_no_update_delete'"
            )
        ).scalar()
    assert alerts == ["custody_guards_missing"]
    assert enabled == "O"


def test_seal_legacy_runs_once_and_marker_is_append_only(pg):
    engine, Session, (case_id, _, _) = pg
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE cases SET custody_seal = NULL, custody_seal_signature = NULL, "
                "custody_seal_record_hash = NULL, custody_seal_timestamp = NULL WHERE id = :c"
            ),
            {"c": case_id},
        )
    first = seal_legacy_cases_once(engine)
    assert [x["case_id"] for x in first["sealed"]] == [str(case_id)]
    with engine.begin() as conn:
        conn.execute(text("UPDATE cases SET custody_seal = NULL WHERE id = :c"), {"c": case_id})
    assert seal_legacy_cases_once(engine) == {"already_applied": True}
    db = Session()
    assert CustodyService(db).verify_chain(case_id)["reason"] == "custody_seal_invalid:seal_missing"
    db.close()
    with pytest.raises(Exception, match="somente insercao"):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM custody_migrations"))
