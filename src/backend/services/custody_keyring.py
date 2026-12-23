"""Chaves que conferem as assinaturas de um caso: a local e as de origem (VCP).

Chaves de origem so valem se vierem de um elo desta cadeia assinado pela chave
local (``case_imported`` ou ``origin_keys_recovered``). Quem so escreve no banco
nao consegue acrescentar uma chave: teria de assinar o elo com a chave local.

Situacao de cada assinatura:
  local               confere com a chave desta instalacao
  origin              confere com uma chave de origem; a origem nao e confirmada
  origin_key_missing  elo anterior a importacao e nenhuma chave de origem disponivel
  invalid             nao confere (adulteracao, ou chave local trocada)
  unsigned            elo historico sem assinatura
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from models.custody_record import CustodyRecord
from services.custody_signing_service import (
    CustodySigningService,
    _decode_public_key,
    format_fingerprint,
    public_key_fingerprint,
    verify_with_public_key,
)

ORIGIN_KEY_RECORD_TYPES = ("case_imported", "origin_keys_recovered")

STATUS_LABELS = {
    "local": "válida pela chave desta instalação",
    "origin": "válida pela chave de origem, origem não confirmada",
    "origin_key_missing": "chave de origem ausente",
    "invalid": "inválida",
    "unsigned": "sem assinatura",
}


@dataclass
class OriginKey:
    fingerprint: str
    public_key_pem: str
    label: str | None
    source_record_id: str
    source_record_type: str
    package_sha256: str | None
    public_key: Ed25519PublicKey = field(repr=False, compare=False, default=None)  # type: ignore[assignment]

    def as_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "fingerprint_display": format_fingerprint(self.fingerprint),
            "public_key_pem": self.public_key_pem,
            "label": self.label,
            "source_record_id": self.source_record_id,
            "source_record_type": self.source_record_type,
            "package_sha256": self.package_sha256,
        }


def keys_from_details(details: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Lista ``origin_keys`` de um elo, com a impressao digital recalculada."""
    out: list[dict[str, Any]] = []
    for entry in (details or {}).get("origin_keys") or []:
        pem = (entry or {}).get("public_key_pem") or ""
        try:
            pub = _decode_public_key(pem)
        except Exception:
            continue
        fp = public_key_fingerprint(pub)
        if entry.get("fingerprint") and entry["fingerprint"] != fp:
            continue
        out.append({"fingerprint": fp, "public_key_pem": pem, "label": entry.get("label"), "public_key": pub})
    return out


class CaseKeyRing:
    def __init__(
        self,
        records: Iterable[CustodyRecord],
        signing: CustodySigningService | None = None,
        record_hash_ok=None,
    ):
        self.signing = signing or CustodySigningService()
        self.records = sorted(records, key=lambda r: int(r.chain_sequence or 0))
        self.local_fingerprint = self.signing.fingerprint
        self.origin_keys: list[OriginKey] = []
        self.declared_unverified: set[str] = set()
        self.import_boundary = 0
        for rec in self.records:
            if rec.record_type not in ORIGIN_KEY_RECORD_TYPES:
                continue
            if not self.signing.verify_local(rec.record_hash, rec.system_signature):
                continue
            if record_hash_ok is not None and not record_hash_ok(rec):
                continue
            details = rec.details or {}
            if rec.record_type == "case_imported":
                self.import_boundary = max(self.import_boundary, int(rec.chain_sequence or 0))
                self.declared_unverified.update(str(x) for x in details.get("unverified_record_ids") or [])
            for key in keys_from_details(details):
                if key["fingerprint"] == self.local_fingerprint:
                    continue
                if any(k.fingerprint == key["fingerprint"] for k in self.origin_keys):
                    continue
                self.origin_keys.append(
                    OriginKey(
                        fingerprint=key["fingerprint"],
                        public_key_pem=key["public_key_pem"],
                        label=key["label"],
                        source_record_id=str(rec.id),
                        source_record_type=rec.record_type,
                        package_sha256=details.get("package_sha256"),
                        public_key=key["public_key"],
                    )
                )

    def is_imported(self, chain_sequence: int | None) -> bool:
        return self.import_boundary > 0 and int(chain_sequence or 0) < self.import_boundary

    def check_digest(self, digest_hex: str, signature_b64: str | None, *, imported: bool, record_id: str | None = None) -> tuple[str, str | None]:
        if not signature_b64:
            return "unsigned", None
        if self.signing.verify_local(digest_hex, signature_b64):
            return "local", self.local_fingerprint
        if not imported:
            return "invalid", None
        for key in self.origin_keys:
            if verify_with_public_key(key.public_key, digest_hex, signature_b64):
                return "origin", key.fingerprint
        if not self.origin_keys or (record_id is not None and record_id in self.declared_unverified):
            return "origin_key_missing", None
        return "invalid", None

    def check_record(self, rec: CustodyRecord) -> tuple[str, str | None]:
        return self.check_digest(
            rec.record_hash,
            rec.system_signature,
            imported=self.is_imported(rec.chain_sequence),
            record_id=str(rec.id),
        )

    def summarize(self) -> dict[str, Any]:
        by_status: dict[str, list[dict[str, Any]]] = {k: [] for k in STATUS_LABELS}
        for rec in self.records:
            status, fp = self.check_record(rec)
            by_status[status].append(
                {"record_id": str(rec.id), "chain_sequence": rec.chain_sequence, "fingerprint": fp}
            )
        checked = sum(len(v) for k, v in by_status.items() if k != "unsigned")
        return {
            "checked": checked,
            "valid_local": len(by_status["local"]),
            "valid_origin": by_status["origin"],
            "origin_key_missing": by_status["origin_key_missing"],
            "invalid": by_status["invalid"],
            "unsigned": len(by_status["unsigned"]),
            "local_key": {
                "fingerprint": self.local_fingerprint,
                "fingerprint_display": format_fingerprint(self.local_fingerprint),
            },
            "origin_keys": [k.as_dict() for k in self.origin_keys],
            "import_boundary": self.import_boundary or None,
            "status": signature_situation(by_status),
            "status_label": STATUS_LABELS.get(signature_situation(by_status), ""),
        }


def signature_situation(by_status: dict[str, list]) -> str:
    if by_status.get("invalid"):
        return "invalid"
    if by_status.get("origin_key_missing"):
        return "origin_key_missing"
    if by_status.get("origin"):
        return "origin"
    return "local"


def keyring_for_case(db, case_id: uuid.UUID, signing: CustodySigningService | None = None) -> CaseKeyRing:
    from services.custody_service import CustodyService

    records = db.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).all()
    svc = CustodyService(db)
    return CaseKeyRing(records, signing, record_hash_ok=svc._record_hash_matches)
