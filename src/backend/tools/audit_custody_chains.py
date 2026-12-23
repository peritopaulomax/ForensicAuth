"""Auditoria somente leitura das cadeias de custodia (rodar antes e depois do deploy).

Uso (a partir de src/backend, com conda activate forensicauth):

  python tools/audit_custody_chains.py                 # todos os casos
  python tools/audit_custody_chains.py --case-id <uuid>
  python tools/audit_custody_chains.py --json relatorio.json

Nada e gravado: a transacao e somente leitura (PostgreSQL) e sempre desfeita.
Codigo de saida 1 quando algum caso exige atencao.

Situacoes:
  ok                         cadeia, selo e assinaturas verificam
  links_invalid              elos quebrados/adulterados; a versao antiga reconstruia e
                             reassinava este caso em silencio no proximo restart
  seal_last_record_mismatch  elos validos, mas o selo aponta para outro ultimo elo:
                             reconstrucao antiga ou remocao do ultimo registro
  seal_missing               elos validos sem selo; o startup cria o selo e registra em log
  seal_invalid               selo presente mas nao confere (hash ou assinatura)
  signatures_invalid         elos validos, mas ha assinatura Ed25519 que nao confere
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from models.case import Case
from models.custody_record import CustodyRecord
from services.custody_service import CustodyService
from services.custody_signing_service import CustodySigningService


def audit_case(db, case: Case, signing: CustodySigningService) -> dict:
    svc = CustodyService(db)
    records = (
        db.query(CustodyRecord)
        .filter(CustodyRecord.case_id == case.id)
        .order_by(CustodyRecord.chain_sequence.asc())
        .all()
    )
    links = svc.verify_chain_links(case.id)
    seal = svc.verify_case_custody_seal(case.id)

    unsigned = 0
    bad_signatures: list[str] = []
    for rec in records:
        if not rec.system_signature:
            unsigned += 1
            continue
        if not signing.verify_digest_hex(rec.record_hash, rec.system_signature, rec.signing_key_id):
            bad_signatures.append(str(rec.id))

    if not links["valid"]:
        situation = "links_invalid"
    elif not seal["valid"]:
        situation = {
            "last_record_hash_mismatch": "seal_last_record_mismatch",
            "seal_missing": "seal_missing",
        }.get(seal.get("reason"), "seal_invalid")
    elif bad_signatures:
        situation = "signatures_invalid"
    else:
        situation = "ok"

    return {
        "case_id": str(case.id),
        "protocol_number": case.protocol_number,
        "deleted": case.deleted_at is not None,
        "situation": situation,
        "records": len(records),
        "links": links,
        "seal": seal,
        "unsigned_records": unsigned,
        "invalid_signatures": bad_signatures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case-id", type=str, default="", help="UUID do caso (opcional)")
    parser.add_argument("--json", type=str, default="", help="Grava o relatorio completo neste arquivo")
    args = parser.parse_args()

    settings = get_settings()
    engine = create_engine(settings.DATABASE_URL)
    db = sessionmaker(bind=engine)()
    if engine.dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION READ ONLY"))

    try:
        query = db.query(Case)
        if args.case_id:
            query = query.filter(Case.id == uuid.UUID(args.case_id))
        signing = CustodySigningService()
        results = [audit_case(db, case, signing) for case in query.order_by(Case.created_at.asc())]
    finally:
        db.rollback()
        db.close()

    summary: dict[str, int] = {}
    for r in results:
        summary[r["situation"]] = summary.get(r["situation"], 0) + 1

    for r in results:
        if r["situation"] != "ok":
            detail = r["links"].get("reason") or r["seal"].get("reason") or ""
            print(f"{r['situation']:<26} {r['protocol_number']:<30} {r['case_id']} {detail}")
    print(json.dumps({"cases": len(results), "by_situation": summary}, ensure_ascii=False))

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "database": engine.url.render_as_string(hide_password=True),
                    "summary": summary,
                    "cases": results,
                },
                f,
                ensure_ascii=False,
                indent=2,
                default=str,
            )

    return 0 if all(r["situation"] == "ok" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
