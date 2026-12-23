"""PostgreSQL real: custody_records nega UPDATE, DELETE e TRUNCATE.

Roda so com FORENSICAUTH_TEST_POSTGRES_URL apontando para um banco descartavel
(o teste cria e apaga o schema inteiro). Exemplo:

  FORENSICAUTH_TEST_POSTGRES_URL=postgresql+psycopg2://postgres:...@localhost:5433/guard_test \
    pytest tests/integration/test_custody_guards_postgres.py
"""

import os
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import sessionmaker

from app.custody_guards import custody_guards_installed, install_custody_guards
from app.database import Base
from models.case import Case
from models.custody_record import CustodyRecord
from models.user import User
from services.custody_service import CustodyService

URL = os.environ.get("FORENSICAUTH_TEST_POSTGRES_URL", "")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not URL, reason="FORENSICAUTH_TEST_POSTGRES_URL nao definido"),
]


@pytest.fixture
def pg():
    engine = create_engine(URL)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        install_custody_guards(conn)
        install_custody_guards(conn)
    Session = sessionmaker(bind=engine)

    db = Session()
    user = User(
        id=uuid.uuid4(),
        username="perito_pg",
        email="perito_pg@pf.gov.br",
        hashed_password="x",
        role="perito",
        is_active=True,
        password_set=True,
    )
    case = Case(
        id=uuid.uuid4(),
        protocol_number="CASO-PG-0001",
        title="PG",
        description="",
        created_by=user.id,
        status="aberto",
    )
    db.add_all([user, case])
    db.commit()
    record = CustodyService(db).create_record(
        record_type="evidence_upload", case_id=case.id, user_id=user.id, details={}
    )
    record_id = record.id
    db.close()

    yield engine, record_id

    with engine.begin() as conn:
        conn.execute(text("DROP TRIGGER IF EXISTS trg_custody_no_update_delete ON custody_records"))
        conn.execute(text("DROP TRIGGER IF EXISTS trg_custody_no_truncate ON custody_records"))
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("DROP FUNCTION IF EXISTS custody_records_append_only()"))
    engine.dispose()


def test_guards_installed(pg):
    engine, _ = pg
    with engine.connect() as conn:
        assert custody_guards_installed(conn)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE custody_records SET sha256_input = 'x' WHERE id = :id",
        "DELETE FROM custody_records WHERE id = :id",
        "TRUNCATE custody_records CASCADE",
    ],
)
def test_mutation_is_denied(pg, statement):
    engine, record_id = pg
    with pytest.raises(DatabaseError, match="somente insercao"):
        with engine.begin() as conn:
            conn.execute(text(statement), {"id": record_id})
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM custody_records")).scalar() == 1


def test_insert_still_allowed(pg):
    engine, _ = pg
    db = sessionmaker(bind=engine)()
    case_id = db.query(Case.id).scalar()
    user_id = db.query(User.id).scalar()
    CustodyService(db).create_record(
        record_type="case_shared", case_id=case_id, user_id=user_id, details={}
    )
    assert db.query(CustodyRecord).count() == 2
    assert CustodyService(db).verify_chain(case_id)["valid"] is True
    db.close()
