"""Barreira no banco: custody_records e somente insercao (UPDATE/DELETE/TRUNCATE negados).

Usado pelo startup, pela migracao Alembic e pelos testes, para que todos instalem
exatamente os mesmos gatilhos. A camada de servico nao substitui esta barreira.
"""

from sqlalchemy import text
from sqlalchemy.engine import Connection

GUARD_MESSAGE = "custody_records e somente insercao: UPDATE/DELETE negado"

SQLITE_GUARD_STATEMENTS: tuple[str, ...] = (
    # Gatilho antigo ignorava UPDATE em silencio e nao cobria DELETE.
    "DROP TRIGGER IF EXISTS trg_custody_immutable",
    f"""
    CREATE TRIGGER IF NOT EXISTS trg_custody_no_update
    BEFORE UPDATE ON custody_records
    BEGIN
        SELECT RAISE(ABORT, '{GUARD_MESSAGE}');
    END
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS trg_custody_no_delete
    BEFORE DELETE ON custody_records
    BEGIN
        SELECT RAISE(ABORT, '{GUARD_MESSAGE}');
    END
    """,
)

SQLITE_GUARD_NAMES: tuple[str, ...] = ("trg_custody_no_update", "trg_custody_no_delete")

POSTGRES_GUARD_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE OR REPLACE FUNCTION custody_records_append_only() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '{GUARD_MESSAGE} (%)', TG_OP
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$ LANGUAGE plpgsql
    """,
    "DROP TRIGGER IF EXISTS trg_custody_no_update_delete ON custody_records",
    """
    CREATE TRIGGER trg_custody_no_update_delete
    BEFORE UPDATE OR DELETE ON custody_records
    FOR EACH ROW EXECUTE FUNCTION custody_records_append_only()
    """,
    "DROP TRIGGER IF EXISTS trg_custody_no_truncate ON custody_records",
    """
    CREATE TRIGGER trg_custody_no_truncate
    BEFORE TRUNCATE ON custody_records
    FOR EACH STATEMENT EXECUTE FUNCTION custody_records_append_only()
    """,
)

POSTGRES_GUARD_NAMES: tuple[str, ...] = (
    "trg_custody_no_update_delete",
    "trg_custody_no_truncate",
)


def guard_statements(dialect_name: str) -> tuple[str, ...]:
    if dialect_name == "sqlite":
        return SQLITE_GUARD_STATEMENTS
    if dialect_name == "postgresql":
        return POSTGRES_GUARD_STATEMENTS
    raise RuntimeError(f"Sem barreira de custodia para o dialeto {dialect_name!r}")


def _marker_table_statements(dialect_name: str) -> tuple[str, ...]:
    """custody_migrations tambem e somente insercao: apagar a marca silenciaria o alerta."""
    if dialect_name == "sqlite":
        return (
            f"""
            CREATE TRIGGER IF NOT EXISTS trg_custody_migrations_no_update
            BEFORE UPDATE ON custody_migrations
            BEGIN SELECT RAISE(ABORT, '{GUARD_MESSAGE}'); END
            """,
            f"""
            CREATE TRIGGER IF NOT EXISTS trg_custody_migrations_no_delete
            BEFORE DELETE ON custody_migrations
            BEGIN SELECT RAISE(ABORT, '{GUARD_MESSAGE}'); END
            """,
        )
    return (
        "DROP TRIGGER IF EXISTS trg_custody_migrations_append_only ON custody_migrations",
        """
        CREATE TRIGGER trg_custody_migrations_append_only
        BEFORE UPDATE OR DELETE ON custody_migrations
        FOR EACH ROW EXECUTE FUNCTION custody_records_append_only()
        """,
    )


def install_custody_guards(connection: Connection) -> None:
    """Instala (idempotente) os gatilhos de somente insercao em custody_records."""
    from sqlalchemy import inspect

    for statement in guard_statements(connection.dialect.name):
        connection.execute(text(statement))
    if "custody_migrations" in inspect(connection).get_table_names():
        for statement in _marker_table_statements(connection.dialect.name):
            connection.execute(text(statement))


def custody_guards_installed(connection: Connection) -> bool:
    name = connection.dialect.name
    if name == "sqlite":
        rows = connection.execute(
            text(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                "AND tbl_name = 'custody_records'"
            )
        ).scalars()
        return set(SQLITE_GUARD_NAMES).issubset(set(rows))
    if name == "postgresql":
        rows = connection.execute(
            text(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = 'custody_records'::regclass AND tgenabled <> 'D'"
            )
        ).scalars()
        return set(POSTGRES_GUARD_NAMES).issubset(set(rows))
    return False
