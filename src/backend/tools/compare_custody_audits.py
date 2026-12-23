"""Compara dois relatorios de audit_custody_chains.py (antes e depois de uma subida).

Uso (a partir de src/backend):

  python tools/compare_custody_audits.py antes.json depois.json [--markdown saida.md]

Um caso fica PIOR quando:
  - sumiu do relatorio;
  - a gravidade subiu (ok < origem nao confirmada < chave ausente < falha);
  - perdeu elos, ou algum elo que existia mudou de hash;
  - ganhou assinatura invalida.
Codigo de saida 1 se algum caso piorou. Caso novo no "depois" so e listado.
"""
from __future__ import annotations

import argparse
import json
import sys


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _severity(entry: dict) -> int:
    if "severity" in entry:
        return int(entry["severity"])
    return 0 if entry.get("situation") == "ok" else 3


def compare(before: dict, after: dict) -> list[dict]:
    after_by_id = {c["case_id"]: c for c in after["cases"]}
    rows: list[dict] = []
    for b in before["cases"]:
        a = after_by_id.pop(b["case_id"], None)
        row = {
            "case_id": b["case_id"],
            "protocol_number": b.get("protocol_number"),
            "before": b.get("situation"),
            "after": a.get("situation") if a else None,
            "records_before": b.get("records"),
            "records_after": a.get("records") if a else None,
            "worse": [],
        }
        if a is None:
            row["worse"].append("caso ausente no relatorio depois")
            rows.append(row)
            continue
        if _severity(a) > _severity(b):
            row["worse"].append(f"gravidade {_severity(b)} -> {_severity(a)}")
        if (a.get("records") or 0) < (b.get("records") or 0):
            row["worse"].append("perdeu elos")
        before_hashes = b.get("record_hashes") or {}
        after_hashes = a.get("record_hashes") or {}
        if before_hashes and after_hashes:
            gone = [rid for rid in before_hashes if rid not in after_hashes]
            changed = [rid for rid, h in before_hashes.items() if rid in after_hashes and after_hashes[rid] != h]
            if gone:
                row["worse"].append(f"{len(gone)} elo(s) que existiam sumiram")
            if changed:
                row["worse"].append(f"{len(changed)} elo(s) existente(s) mudaram de hash")
        new_invalid = set(a.get("invalid_signatures") or []) - set(b.get("invalid_signatures") or [])
        if new_invalid:
            row["worse"].append(f"{len(new_invalid)} assinatura(s) invalida(s) nova(s)")
        rows.append(row)
    for a in after_by_id.values():
        rows.append(
            {
                "case_id": a["case_id"],
                "protocol_number": a.get("protocol_number"),
                "before": None,
                "after": a.get("situation"),
                "records_before": None,
                "records_after": a.get("records"),
                "worse": [],
                "new": True,
            }
        )
    return rows


def to_markdown(rows: list[dict]) -> str:
    lines = [
        "| Caso | Protocolo | Antes | Depois | Elos antes | Elos depois | Piorou? |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        worse = "; ".join(r["worse"]) if r["worse"] else ("caso novo" if r.get("new") else "não")
        lines.append(
            f"| {r['case_id'][:8]} | {r.get('protocol_number') or ''} | {r['before'] or '—'} | "
            f"{r['after'] or '—'} | {r['records_before'] if r['records_before'] is not None else '—'} | "
            f"{r['records_after'] if r['records_after'] is not None else '—'} | {worse} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--markdown", default="")
    args = parser.parse_args()
    rows = compare(_load(args.before), _load(args.after))
    md = to_markdown(rows)
    print(md)
    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as f:
            f.write(md)
    return 1 if any(r["worse"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
