"""custody_records deve ser append-only no proprio banco (UPDATE e DELETE negados)."""

import pytest
from sqlalchemy import delete, update
from sqlalchemy.exc import DatabaseError

from models.custody_record import CustodyRecord
from services.custody_service import CustodyService


def _create_chain(db_session, sample_case, test_user, n=2):
    service = CustodyService(db_session)
    return [
        service.create_record(
            record_type="evidence_upload",
            case_id=sample_case.id,
            user_id=test_user.id,
            details={"n": i},
        )
        for i in range(n)
    ]


def test_delete_custody_record_is_denied(db_session, sample_case, test_user):
    records = _create_chain(db_session, sample_case, test_user)

    with pytest.raises(DatabaseError):
        db_session.execute(delete(CustodyRecord).where(CustodyRecord.id == records[0].id))
        db_session.flush()


def test_update_custody_record_raises_instead_of_silent_ignore(db_session, sample_case, test_user):
    records = _create_chain(db_session, sample_case, test_user)

    with pytest.raises(DatabaseError):
        db_session.execute(
            update(CustodyRecord)
            .where(CustodyRecord.id == records[0].id)
            .values(sha256_input="f" * 64)
        )
        db_session.flush()
