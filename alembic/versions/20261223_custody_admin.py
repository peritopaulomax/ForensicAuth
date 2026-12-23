"""custody_migrations (marcas somente insercao) e system_alerts (alertas ao administrador)

A selagem unica dos casos antigos (seal_legacy_cases_v1) roda no startup, uma vez,
registrada em custody_migrations: depende da chave de custodia, que o Alembic nao carrega.

Revision ID: 20261223_custody_admin
Revises: 20261223_custody_guard
Create Date: 2026-12-23 09:00:00.000000

"""
import sys
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "20261223_custody_admin"
down_revision: Union[str, Sequence[str], None] = "20261223_custody_guard"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _backend():
    backend = Path(__file__).resolve().parents[2] / "src" / "backend"
    sys.path.insert(0, str(backend))


def upgrade() -> None:
    _backend()
    from app.custody_guards import install_custody_guards  # noqa: E402
    from models.custody_admin import CustodyMigration, SystemAlert  # noqa: E402

    connection = op.get_bind()
    CustodyMigration.__table__.create(connection, checkfirst=True)
    SystemAlert.__table__.create(connection, checkfirst=True)
    install_custody_guards(connection)


def downgrade() -> None:
    # Remover custody_migrations apagaria as marcas que disparam o alerta de gatilho ausente.
    raise RuntimeError(
        "20261223_custody_admin nao tem downgrade: restaure o dump db-pre e instale os "
        "gatilhos (docs/deploy/ATUALIZACAO-PRODUCAO.md, Rollback)"
    )
