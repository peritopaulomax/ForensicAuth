"""Full forensic integrity verification for a case."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.config import get_settings
from models.case_closure import CaseClosure, CaseClosureSignature
from models.custody_record import CustodyRecord
from models.evidence import Evidence
from services.case_lifecycle_service import ForensicManifestBuilder
from services.custody_service import CustodyService
from services.custody_signing_service import CustodySigningService

_FILE_HASH_WORKERS = max(1, min(16, int(os.environ.get("FORENSIC_FILE_HASH_WORKERS", "8"))))


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical_details(details: Any) -> dict:
    if not details:
        return {}
    return json.loads(json.dumps(details, sort_keys=True, default=str))


def _disk_hashes_for_evidences(evidences: list[Evidence]) -> dict[str, str | None]:
    """Parallel SHA-256 of evidence files on disk (one read per evidence)."""

    def _hash_one(ev: Evidence) -> tuple[str, str | None]:
        path = Path(ev.file_path)
        if not path.is_file():
            return str(ev.id), None
        return str(ev.id), _file_sha256(path)

    if not evidences:
        return {}

    workers = min(_FILE_HASH_WORKERS, len(evidences))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pairs = list(pool.map(_hash_one, evidences))
    return dict(pairs)


class ForensicIntegrityService:
    def __init__(self, db: Session):
        self.db = db
        self.settings = get_settings()
        self.custody = CustodyService(db)
        self.signing = CustodySigningService()

    def verify_case_forensic_integrity(self, case_id: uuid.UUID) -> dict[str, Any]:
        chain_result = self.custody.verify_chain(case_id)

        records = (
            self.db.query(CustodyRecord)
            .filter(CustodyRecord.case_id == case_id)
            .order_by(CustodyRecord.chain_sequence.asc())
            .all()
        )

        from services.custody_keyring import CaseKeyRing

        ring = CaseKeyRing(records, self.signing, record_hash_ok=self.custody._record_hash_matches)
        signature_summary = ring.summarize()
        checked_sigs = signature_summary["checked"]
        invalid_sigs: List[dict] = [
            {"record_id": item["record_id"], "chain_sequence": item["chain_sequence"]}
            for item in signature_summary["invalid"]
        ]
        record_by_id = {str(r.id): r for r in records}

        missing_files: List[dict] = []
        hash_mismatch: List[dict] = []
        files_checked = 0

        evidences = (
            self.db.query(Evidence)
            .filter(Evidence.case_id == case_id, Evidence.deleted_at.is_(None))
            .all()
        )
        disk_hashes = _disk_hashes_for_evidences(evidences)
        files_checked = len(evidences)

        for ev in evidences:
            disk_hash = disk_hashes.get(str(ev.id))
            if disk_hash is None:
                missing_files.append(
                    {
                        "evidence_id": str(ev.id),
                        "path": ev.file_path,
                        "original_filename": ev.original_filename,
                    }
                )
                continue
            if disk_hash != ev.sha256:
                hash_mismatch.append(
                    {
                        "evidence_id": str(ev.id),
                        "expected": ev.sha256,
                        "actual": disk_hash,
                        "original_filename": ev.original_filename,
                    }
                )

        upload_by_evidence: dict[str, str] = {}
        for rec in records:
            if rec.record_type == "evidence_upload" and rec.evidence_id and rec.sha256_input:
                upload_by_evidence[str(rec.evidence_id)] = rec.sha256_input

        for ev in evidences:
            upload_hash = upload_by_evidence.get(str(ev.id))
            if upload_hash and upload_hash != ev.sha256:
                hash_mismatch.append(
                    {
                        "evidence_id": str(ev.id),
                        "expected": ev.sha256,
                        "actual": upload_hash,
                        "source": "custody_upload_mismatch",
                    }
                )

        provenance_issues: List[dict] = []
        evidence_sha_by_id = {str(e.id): e.sha256 for e in evidences}

        for rec in records:
            if rec.record_type != "derivative_saved":
                continue
            if rec.sha256_output:
                out_ev = next(
                    (e for e in evidences if e.sha256 == rec.sha256_output),
                    None,
                )
                if out_ev:
                    disk = disk_hashes.get(str(out_ev.id))
                    if disk and disk != rec.sha256_output:
                        hash_mismatch.append(
                            {
                                "evidence_id": str(out_ev.id),
                                "expected": rec.sha256_output,
                                "actual": disk,
                                "source": "derivative_saved_record",
                            }
                        )

        for ev in evidences:
            meta = ev.extra_metadata or {}
            prov = meta.get("provenance")
            if not prov:
                continue
            parents = prov.get("parent_inputs") or []
            for pin in parents:
                pid = pin.get("evidence_id")
                psha = pin.get("sha256")
                if pid and psha:
                    known = evidence_sha_by_id.get(str(pid))
                    if known and known != psha:
                        provenance_issues.append(
                            {
                                "evidence_id": str(ev.id),
                                "issue": "parent_sha_mismatch",
                                "parent_evidence_id": str(pid),
                            }
                        )
            out = prov.get("output") or {}
            if out.get("sha256") and out.get("sha256") != ev.sha256:
                provenance_issues.append(
                    {
                        "evidence_id": str(ev.id),
                        "issue": "output_sha_mismatch",
                    }
                )

            for rec in records:
                if rec.record_type != "derivative_saved":
                    continue
                if rec.sha256_output != ev.sha256:
                    continue
                rec_prov = (rec.details or {}).get("provenance")
                if rec_prov:
                    if _canonical_details(rec_prov) != _canonical_details(prov):
                        provenance_issues.append(
                            {
                                "evidence_id": str(ev.id),
                                "issue": "custody_provenance_drift",
                                "record_id": str(rec.id),
                            }
                        )

        closure_results: List[dict] = []
        closures = (
            self.db.query(CaseClosure)
            .filter(CaseClosure.case_id == case_id)
            .order_by(CaseClosure.closure_sequence.asc())
            .all()
        )
        builder = ForensicManifestBuilder()
        for cl in closures:
            stored = cl.manifest_json or {}
            recomputed = builder.hash_manifest(
                {k: v for k, v in stored.items() if k != "manifest_sha256"}
            ) if stored else ""
            manifest_valid = recomputed == cl.manifest_sha256
            anchor = record_by_id.get(str(cl.custody_record_id)) if cl.custody_record_id else None
            imported = ring.is_imported(anchor.chain_sequence) if anchor is not None else ring.import_boundary > 0
            primary_status, _ = ring.check_digest(
                cl.manifest_sha256, cl.system_signature, imported=imported
            )
            sig_valid = primary_status in ("local", "origin")
            extra_invalid = []
            extra_missing = []
            for add in cl.additional_signatures or []:
                status, _ = ring.check_digest(cl.manifest_sha256, add.system_signature, imported=imported)
                if status == "origin_key_missing":
                    extra_missing.append(str(add.id))
                elif status not in ("local", "origin"):
                    extra_invalid.append(str(add.id))
            closure_results.append(
                {
                    "closure_sequence": cl.closure_sequence,
                    "closure_id": str(cl.id),
                    "manifest_valid": manifest_valid,
                    "primary_signature_valid": sig_valid,
                    "primary_signature_status": primary_status,
                    "additional_invalid": extra_invalid,
                    "additional_origin_key_missing": extra_missing,
                    "signatures_valid": (sig_valid or primary_status == "origin_key_missing")
                    and not extra_invalid,
                }
            )

        warnings: List[str] = []
        if checked_sigs < len(records):
            warnings.append(
                f"{len(records) - checked_sigs} registro(s) historico(s) sem assinatura Ed25519"
            )
        if signature_summary["valid_origin"]:
            warnings.append(
                f"{len(signature_summary['valid_origin'])} assinatura(s) válida(s) pela chave de origem, "
                "origem não confirmada"
            )
        if signature_summary["origin_key_missing"]:
            warnings.append(
                f"{len(signature_summary['origin_key_missing'])} assinatura(s) com chave de origem ausente"
            )
        for item in chain_result.get("acknowledged_divergences") or []:
            warnings.append(
                f"Divergência de selo reconhecida pelo administrador no elo {item['chain_sequence']}"
                f" ({item.get('actor_username') or item['user_id']}): {item.get('justification') or ''}"
            )

        valid = (
            chain_result.get("valid", False)
            and not invalid_sigs
            and not missing_files
            and not hash_mismatch
            and not provenance_issues
            and all(c.get("signatures_valid", True) for c in closure_results)
            and all(c.get("manifest_valid", True) for c in closure_results)
        )

        if not valid:
            status = "compromised"
        elif signature_summary["origin_key_missing"]:
            status = "origin_key_missing"
        elif signature_summary["valid_origin"]:
            status = "origin_unconfirmed"
        elif chain_result.get("acknowledged_divergences"):
            status = "divergence_acknowledged"
        else:
            status = "verified"

        return {
            "valid": valid,
            "status": status,
            "chain": chain_result,
            "signatures": {
                "checked": checked_sigs,
                "invalid": invalid_sigs,
                "valid_local": signature_summary["valid_local"],
                "valid_origin": signature_summary["valid_origin"],
                "origin_key_missing": signature_summary["origin_key_missing"],
                "status": signature_summary["status"],
                "status_label": signature_summary["status_label"],
                "local_key": signature_summary["local_key"],
                "origin_keys": [
                    {k: v for k, v in key.items() if k != "public_key_pem"}
                    for key in signature_summary["origin_keys"]
                ],
            },
            "files": {
                "checked": files_checked,
                "missing": missing_files,
                "hash_mismatch": hash_mismatch,
            },
            "provenance": {"issues": provenance_issues},
            "closures": closure_results,
            "warnings": warnings,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
