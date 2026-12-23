"""Auditoria somente leitura das cadeias de custodia (rodar antes e depois do deploy).

Uso (a partir de src/backend, com conda activate forensicauth):

  python tools/audit_custody_chains.py                 # todos os casos
  python tools/audit_custody_chains.py --case-id <uuid>
  python tools/audit_custody_chains.py --json relatorio.json

Nada e gravado: a transacao e somente leitura (PostgreSQL) e sempre desfeita.
Codigo de saida 1 quando algum caso exige atencao.

Situacoes (gravidade 0 a 3; compare_custody_audits.py usa a gravidade):
  ok                         cadeia, selo e assinaturas verificam (0)
  origin_unconfirmed         assinaturas de elos importados conferem pela chave de origem (1)
  divergence_acknowledged    selo ja divergiu e o administrador registrou decisao em elo (1)
  origin_key_missing         elos importados sem chave de origem para conferir (2)
  links_invalid              elos quebrados/adulterados; a versao antiga reconstruia e
                             reassinava este caso em silencio no proximo restart
  seal_last_record_mismatch  elos validos, mas o selo aponta para outro ultimo elo:
                             reconstrucao antiga ou remocao do ultimo registro
  seal_missing               elos validos sem selo: falha (o startup nao cria selo)
  seal_invalid               selo presente mas nao confere (hash ou assinatura)
  signatures_invalid         elos validos, mas ha assinatura Ed25519 que nao confere
"""
from __future__ import annotations

import argparse
import hashlib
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


SEVERITY = {
    "ok": 0,
    "origin_unconfirmed": 1,
    "divergence_acknowledged": 1,
    "origin_key_missing": 2,
    "seal_missing": 3,
    "seal_last_record_mismatch": 3,
    "seal_invalid": 3,
    "signatures_invalid": 3,
    "links_invalid": 3,
}


def audit_case(db, case: Case, signing: CustodySigningService) -> dict:
    from services.custody_keyring import CaseKeyRing

    svc = CustodyService(db)
    records = (
        db.query(CustodyRecord)
        .filter(CustodyRecord.case_id == case.id)
        .order_by(CustodyRecord.chain_sequence.asc())
        .all()
    )
    links = svc.verify_chain_links(case.id)
    seal = svc.verify_case_custody_seal(case.id)
    ring = CaseKeyRing(records, signing, record_hash_ok=svc._record_hash_matches)
    signatures = ring.summarize()
    acknowledged = svc.acknowledged_divergences(case.id)

    if not links["valid"]:
        situation = "links_invalid"
    elif not seal["valid"]:
        situation = {
            "last_record_hash_mismatch": "seal_last_record_mismatch",
            "seal_missing": "seal_missing",
        }.get(seal.get("reason"), "seal_invalid")
    elif signatures["invalid"]:
        situation = "signatures_invalid"
    elif signatures["origin_key_missing"]:
        situation = "origin_key_missing"
    elif signatures["valid_origin"]:
        situation = "origin_unconfirmed"
    elif acknowledged:
        situation = "divergence_acknowledged"
    else:
        situation = "ok"

    tail = svc._find_chain_tail(records)
    return {
        "case_id": str(case.id),
        "protocol_number": case.protocol_number,
        "deleted": case.deleted_at is not None,
        "situation": situation,
        "severity": SEVERITY[situation],
        "records": len(records),
        "tail_record_hash": tail.record_hash if tail else None,
        "record_hashes_sha256": hashlib.sha256(
            "".join(f"{r.id}:{r.record_hash};" for r in sorted(records, key=lambda r: str(r.id))).encode()
        ).hexdigest(),
        "record_hashes": {str(r.id): r.record_hash for r in records},
        "links": links,
        "seal": seal,
        "unsigned_records": signatures["unsigned"],
        "invalid_signatures": [x["record_id"] for x in signatures["invalid"]],
        "origin_key_missing": [x["record_id"] for x in signatures["origin_key_missing"]],
        "valid_origin": [x["record_id"] for x in signatures["valid_origin"]],
        "origin_keys": [k["fingerprint"] for k in signatures["origin_keys"]],
        "acknowledged_divergences": acknowledged,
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
                    "local_key_fingerprint": signing.fingerprint,
                    "cases": results,
                },
                f,
                ensure_ascii=False,
                indent=2,
                default=str,
            )

    return 0 if all(r["severity"] == 0 for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
