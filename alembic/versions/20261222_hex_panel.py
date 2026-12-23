"""tabelas do painel hexadecimal

Revision ID: 20261222_hex_panel
Revises: 20261222_file_size
Create Date: 2026-12-22 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision: str = "20261222_hex_panel"
down_revision: Union[str, Sequence[str], None] = "20261222_file_size"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    uuid_type = postgresql.UUID(as_uuid=True) if op.get_bind().dialect.name == "postgresql" else sa.String(36)
    if "hex_annotations" not in tables:
        op.create_table(
            "hex_annotations",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("evidence_id", uuid_type, nullable=False),
            sa.Column("evidence_sha256", sa.String(64), nullable=False),
            sa.Column("thread_id", uuid_type, nullable=False),
            sa.Column("ranges", sa.JSON(), nullable=False),
            sa.Column("view", sa.String(64), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("note", sa.Text(), nullable=False),
            sa.Column("color", sa.String(16), nullable=False),
            sa.Column("nature", sa.String(32), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("previous_id", uuid_type, nullable=True),
            sa.Column("created_by", uuid_type, nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("deleted_at", sa.DateTime(), nullable=True),
        )
    if "hex_finding_reviews" not in tables:
        op.create_table(
            "hex_finding_reviews",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("evidence_id", uuid_type, nullable=False),
            sa.Column("finding_key", sa.String(255), nullable=False),
            sa.Column("decision", sa.String(32), nullable=False),
            sa.Column("justification", sa.Text(), nullable=False),
            sa.Column("created_by", uuid_type, nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    if "hex_templates" not in tables:
        op.create_table(
            "hex_templates",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("source", sa.Text(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("license", sa.String(64), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("author_id", uuid_type, nullable=False),
            sa.Column("submitted_at", sa.DateTime(), nullable=True),
            sa.Column("reviewed_by", uuid_type, nullable=True),
            sa.Column("reviewed_at", sa.DateTime(), nullable=True),
            sa.Column("review_note", sa.Text(), nullable=True),
            sa.Column("previous_id", uuid_type, nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("hex_templates")
    op.drop_table("hex_finding_reviews")
    op.drop_table("hex_annotations")
