"""custody_records somente insercao: gatilhos negam UPDATE, DELETE e TRUNCATE

Revision ID: 20261223_custody_guard
Revises: 20261222_hex_panel
Create Date: 2026-12-23 00:00:00.000000

"""
import sys
from pathlib import Path
from typing import Sequence, Union

from alembic import op
from sqlalchemy import inspect

revision: str = "20261223_custody_guard"
down_revision: Union[str, Sequence[str], None] = "20261222_hex_panel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _guards():
    backend = Path(__file__).resolve().parents[2] / "src" / "backend"
    sys.path.insert(0, str(backend))
    from app import custody_guards  # noqa: E402

    return custody_guards


def upgrade() -> None:
    connection = op.get_bind()
    if "custody_records" not in inspect(connection).get_table_names():
        return
    _guards().install_custody_guards(connection)


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_custody_no_update_delete ON custody_records")
        op.execute("DROP TRIGGER IF EXISTS trg_custody_no_truncate ON custody_records")
        op.execute("DROP FUNCTION IF EXISTS custody_records_append_only()")
    elif connection.dialect.name == "sqlite":
        for name in _guards().SQLITE_GUARD_NAMES:
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
