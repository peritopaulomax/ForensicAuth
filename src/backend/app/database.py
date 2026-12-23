"""Database configuration and session management."""

from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base
from sqlalchemy.orm import sessionmaker, Session

from app.config import get_settings

settings = get_settings()

_connect_args: dict = {}
if settings.DATABASE_URL.startswith("sqlite"):
    _connect_args = {"check_same_thread": False, "timeout": 60}

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    echo=settings.DEBUG,
    connect_args=_connect_args,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


@event.listens_for(engine, "connect")
def _sqlite_foreign_keys(dbapi_conn, connection_record):
    """Enable FK enforcement on SQLite."""
    if engine.dialect.name == "sqlite":
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


@event.listens_for(engine, "connect")
def _sqlite_custody_guards(dbapi_conn, connection_record):
    """SQLite: gatilhos que abortam UPDATE/DELETE em custody_records.

    PostgreSQL recebe a barreira equivalente via Alembic e ``ensure_custody_immutability_guards``.
    """
    if engine.dialect.name != "sqlite":
        return
    from app.custody_guards import SQLITE_GUARD_STATEMENTS

    cursor = dbapi_conn.cursor()
    try:
        for statement in SQLITE_GUARD_STATEMENTS:
            cursor.execute(statement)
    except Exception:
        # Tabela ainda inexistente (antes do create_all): o startup instala depois.
        pass
    finally:
        cursor.close()


def get_db() -> Session:
    """Dependency that provides a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
