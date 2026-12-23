"""evidences.file_size passa a BigInteger para arquivos de até 5 GB

Revision ID: 20261222_file_size
Revises: 20260730_drop_reports
Create Date: 2026-12-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision: str = "20261222_file_size"
down_revision: Union[str, Sequence[str], None] = "20260730_drop_reports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    connection = op.get_bind()
    inspector = inspect(connection)
    if "evidences" not in inspector.get_table_names():
        return
    columns = {c["name"]: c for c in inspector.get_columns("evidences")}
    col = columns.get("file_size")
    if col is None:
        return
    type_name = str(col["type"]).upper()
    if "BIGINT" in type_name:
        return
    if connection.dialect.name == "postgresql":
        op.alter_column(
            "evidences",
            "file_size",
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            existing_nullable=False,
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return
    op.alter_column(
        "evidences",
        "file_size",
        existing_type=sa.BigInteger(),
        type_=sa.Integer(),
        existing_nullable=False,
    )
