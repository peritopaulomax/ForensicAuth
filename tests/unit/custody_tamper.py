"""Simula atacante com acesso ao banco: remove a barreira, adultera e a reinstala."""

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.custody_guards import POSTGRES_GUARD_NAMES, SQLITE_GUARD_NAMES, install_custody_guards


@contextmanager
def custody_guards_disabled(db: Session) -> Iterator[None]:
    if db.get_bind().dialect.name == "postgresql":
        for name in POSTGRES_GUARD_NAMES:
            db.execute(text(f"DROP TRIGGER IF EXISTS {name} ON custody_records"))
    else:
        for name in SQLITE_GUARD_NAMES:
            db.execute(text(f"DROP TRIGGER IF EXISTS {name}"))
    try:
        yield
        db.flush()
    finally:
        install_custody_guards(db.connection())
