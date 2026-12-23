"""Instala os gatilhos de somente insercao de custody_records sem subir a API.

Uso no rollback: o dump db-pre de uma versao anterior a barreira nao tem os gatilhos,
e a versao antiga reescrevia cadeias no startup. Depois de restaurar e ANTES de subir
a versao antiga:

  python tools/install_custody_guards.py --url postgresql+psycopg2://...   # instala e confere
  python tools/install_custody_guards.py --print-sql > install-custody-guards.sql
  psql -v ON_ERROR_STOP=1 -f install-custody-guards.sql                     # sem Python

Nao le nem altera nenhum elo. Codigo de saida 0 somente se a barreira ficou ativa.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine

from app.custody_guards import (
    POSTGRES_GUARD_STATEMENTS,
    custody_guards_installed,
    install_custody_guards,
)


def postgres_sql() -> str:
    body = ";\n".join(s.strip() for s in POSTGRES_GUARD_STATEMENTS)
    return f"BEGIN;\n{body};\nCOMMIT;\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", help="URL SQLAlchemy do banco (padrao: DATABASE_URL das configuracoes)")
    parser.add_argument("--print-sql", action="store_true", help="imprime o SQL do PostgreSQL e sai")
    args = parser.parse_args(argv)

    if args.print_sql:
        sys.stdout.write(postgres_sql())
        return 0

    url = args.url
    if not url:
        from app.config import get_settings

        url = get_settings().DATABASE_URL
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            install_custody_guards(conn)
        with engine.connect() as conn:
            ok = custody_guards_installed(conn)
    finally:
        engine.dispose()
    print("barreira de custodia ativa" if ok else "ERRO: barreira de custodia NAO ficou ativa")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
