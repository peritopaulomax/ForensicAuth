"""Custody chain service — immutable audit log with SHA-256 chaining."""

import hashlib
import json
import logging
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

_CASE_CHAIN_LOCKS: dict[uuid.UUID, threading.RLock] = defaultdict(threading.RLock)
_CASE_LOCKS_GUARD = threading.Lock()

from models.case import Case
from models.custody_record import CustodyRecord
from models.analysis_job import AnalysisJob
from services.custody_signing_service import CustodySigningService


logger = logging.getLogger(__name__)

SEAL_DECISION_RECORD_TYPE = "custody_seal_decision"

# Elos que podem selar por cima de selo ausente ou divergente. Fora daqui o selo
# divergente fica como esta, para a verificacao continuar acusando.
_SEAL_OVERRIDES = {
    "case_imported": "caso novo nesta instalacao, cadeia trazida pelo pacote",
    SEAL_DECISION_RECORD_TYPE: "decisao do administrador registrada neste elo",
}


class CustodyService:
    """Service for creating and verifying chain-of-custody records."""

    def __init__(self, db: Session):
        self.db = db

    def _lock_case_row(self, case_id: uuid.UUID) -> Case | None:
        """SELECT ... FOR UPDATE na linha do caso (PostgreSQL); serializa API e workers."""
        # populate_existing descartaria alteracoes do caso ainda nao gravadas na sessao.
        self.db.flush()
        return (
            self.db.query(Case)
            .filter(Case.id == case_id)
            .with_for_update()
            .populate_existing()
            .first()
        )

    def seal_divergence(self, case: Case, tail: CustodyRecord | None) -> str | None:
        """Motivo pelo qual o selo atual nao fecha no ultimo elo, ou None se fecha."""
        if tail is None:
            if case.custody_seal or case.custody_seal_signature:
                return "seal_without_records"
            return None
        if not case.custody_seal or not case.custody_seal_signature:
            return "seal_missing"
        if case.custody_seal_record_hash != tail.record_hash:
            return "last_record_hash_mismatch"
        if case.custody_seal_timestamp is None:
            return "seal_hash_mismatch"
        expected = self._compute_case_seal(
            tail.record_hash, case.custody_seal_timestamp.replace(tzinfo=None)
        )
        if case.custody_seal != expected:
            return "seal_hash_mismatch"
        if not CustodySigningService().verify_local(case.custody_seal, case.custody_seal_signature):
            return "signature_invalid"
        return None

    @staticmethod
    def _canonical_details(details: Any) -> dict[str, Any]:
        """Normaliza JSON para o hash bater apos leitura do banco (Postgres/SQLite)."""
        if not details:
            return {}
        return json.loads(json.dumps(details, sort_keys=True, default=str))

    def _compute_hash(self, record: CustodyRecord, *, legacy_details: bool = False) -> str:
        """Compute SHA-256 hash for a custody record."""
        if legacy_details:
            details_payload = record.details or {}
        else:
            details_payload = self._canonical_details(record.details)

        payload = {
            "record_type": record.record_type,
            "case_id": str(record.case_id),
            "evidence_id": str(record.evidence_id) if record.evidence_id else "",
            "job_id": str(record.job_id) if record.job_id else "",
            "user_id": str(record.user_id),
            "sha256_input": record.sha256_input or "",
            "sha256_output": record.sha256_output or "",
            "sha256_params": record.sha256_params or "",
            "details": details_payload,
            "previous_record_hash": record.previous_record_hash or "",
            "chain_sequence": int(record.chain_sequence or 0),
            "timestamp": record.timestamp.replace(tzinfo=None).isoformat() if record.timestamp else "",
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _compute_hash_legacy_no_sequence(self, record: CustodyRecord) -> str:
        """Hash de registros anteriores a chain_sequence (pre-reparo)."""
        details_payload = self._canonical_details(record.details)
        payload = {
            "record_type": record.record_type,
            "case_id": str(record.case_id),
            "evidence_id": str(record.evidence_id) if record.evidence_id else "",
            "job_id": str(record.job_id) if record.job_id else "",
            "user_id": str(record.user_id),
            "sha256_input": record.sha256_input or "",
            "sha256_output": record.sha256_output or "",
            "sha256_params": record.sha256_params or "",
            "details": details_payload,
            "previous_record_hash": record.previous_record_hash or "",
            "timestamp": record.timestamp.replace(tzinfo=None).isoformat() if record.timestamp else "",
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _record_hash_matches(self, record: CustodyRecord) -> bool:
        if record.record_hash == self._compute_hash(record):
            return True
        if record.record_hash == self._compute_hash(record, legacy_details=True):
            return True
        if record.record_hash == self._compute_hash_legacy_no_sequence(record):
            return True
        return False

    @staticmethod
    def _compute_case_seal(record_hash: str, timestamp: datetime) -> str:
        """Compute SHA-256 seal over the last record hash and a timestamp."""
        payload = {
            "record_hash": record_hash,
            "timestamp": timestamp.replace(tzinfo=None).isoformat(),
            "version": "1",
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def update_case_custody_seal(self, case_id: uuid.UUID) -> dict[str, Any] | None:
        """Recompute and sign the chain-closure seal for a case.

        Should be called whenever the custody chain is appended to.
        """
        case = self.db.query(Case).filter(Case.id == case_id).first()
        if case is None:
            return None

        # Force flush so the just-added record is visible to the seal query.
        self.db.flush()

        last_record = (
            self.db.query(CustodyRecord)
            .filter(CustodyRecord.case_id == case_id)
            .order_by(CustodyRecord.chain_sequence.desc())
            .first()
        )
        if last_record is None:
            case.custody_seal = None
            case.custody_seal_signature = None
            case.custody_seal_record_hash = None
            case.custody_seal_timestamp = None
            return None

        timestamp = datetime.now(timezone.utc).replace(tzinfo=None)
        seal = self._compute_case_seal(last_record.record_hash, timestamp)
        signed = CustodySigningService().sign_digest_hex(seal)

        case.custody_seal = seal
        case.custody_seal_signature = signed["signature_b64"]
        case.custody_seal_record_hash = last_record.record_hash
        case.custody_seal_timestamp = timestamp

        return {
            "case_id": str(case_id),
            "seal": seal,
            "record_hash": last_record.record_hash,
            "timestamp": timestamp.isoformat(),
            "signing_key_id": signed["signing_key_id"],
        }

    def verify_case_custody_seal(self, case_id: uuid.UUID) -> dict[str, Any]:
        """Verify the chain-closure seal for a case."""
        case = self.db.query(Case).filter(Case.id == case_id).first()
        if case is None:
            return {"valid": False, "reason": "case_not_found"}

        last_record = (
            self.db.query(CustodyRecord)
            .filter(CustodyRecord.case_id == case_id)
            .order_by(CustodyRecord.chain_sequence.desc())
            .first()
        )
        # Caso novo / ainda sem eventos forenses: ausencia de selo e de elos e esperada.
        if last_record is None:
            if not case.custody_seal and not case.custody_seal_signature:
                return {"valid": True, "reason": "chain_empty"}
            return {"valid": False, "reason": "chain_empty"}

        if not case.custody_seal or not case.custody_seal_signature:
            return {"valid": False, "reason": "seal_missing"}

        if case.custody_seal_record_hash != last_record.record_hash:
            return {
                "valid": False,
                "reason": "last_record_hash_mismatch",
                "sealed_record_hash": case.custody_seal_record_hash,
                "actual_record_hash": last_record.record_hash,
            }

        expected_seal = self._compute_case_seal(
            last_record.record_hash,
            case.custody_seal_timestamp.replace(tzinfo=None) if case.custody_seal_timestamp else datetime.now(timezone.utc).replace(tzinfo=None),
        )
        if case.custody_seal != expected_seal:
            return {
                "valid": False,
                "reason": "seal_hash_mismatch",
                "sealed_hash": case.custody_seal,
                "expected_hash": expected_seal,
            }

        signature_valid = CustodySigningService().verify_local(
            case.custody_seal,
            case.custody_seal_signature,
        )
        if not signature_valid:
            return {"valid": False, "reason": "signature_invalid"}

        return {"valid": True, "record_hash": last_record.record_hash}

    @staticmethod
    def _canonical_genesis(records: list[CustodyRecord]) -> CustodyRecord | None:
        """Genesis canonico = primeiro registro sem elo anterior (timestamp, id)."""
        genesis = [r for r in records if not (r.previous_record_hash or "").strip()]
        if not genesis:
            return None
        genesis.sort(key=lambda r: (r.timestamp or "", str(r.id)))
        return genesis[0]

    def _walk_chain_from(
        self, primary: CustodyRecord, records: list[CustodyRecord]
    ) -> tuple[list[CustodyRecord], list[CustodyRecord]]:
        """Segue encadeamento criptografico a partir do genesis canonico."""
        ordered: list[CustodyRecord] = []
        visited: set[str] = set()
        current: CustodyRecord | None = primary

        while current is not None:
            cur_id = str(current.id)
            if cur_id in visited:
                break
            visited.add(cur_id)
            ordered.append(current)
            current = next(
                (
                    r
                    for r in records
                    if (r.previous_record_hash or "") == current.record_hash
                ),
                None,
            )

        orphans = [r for r in records if str(r.id) not in visited]
        return ordered, orphans

    def _build_chain_ordered_list(
        self, records: list[CustodyRecord]
    ) -> tuple[list[CustodyRecord] | None, str | None, list[CustodyRecord]]:
        """Ordem canonica pela cadeia criptografica; genesis duplicado usa o mais antigo."""
        if not records:
            return [], None, []

        primary = self._canonical_genesis(records)
        if primary is None:
            return None, "invalid_genesis", []

        ordered, orphans = self._walk_chain_from(primary, records)
        if not ordered:
            return None, "invalid_genesis", orphans

        if orphans:
            return ordered, None, orphans

        return ordered, None, []

    def _find_chain_tail(self, records: list[CustodyRecord]) -> CustodyRecord | None:
        """Ultimo elo: record_hash nao referenciado como previous de outro registro."""
        if not records:
            return None
        referenced = {(r.previous_record_hash or "") for r in records}
        tails = [r for r in records if r.record_hash not in referenced]
        if len(tails) == 1:
            return tails[0]
        if len(tails) == 0:
            return None
        tails.sort(key=lambda r: (int(r.chain_sequence or 0), r.timestamp or "", str(r.id)))
        return tails[-1]

    def _allocate_chain_sequence(self, case_id: uuid.UUID) -> tuple[int, CustodyRecord | None]:
        """Proxima sequencia e elo anterior = cauda criptografica da cadeia."""
        self.db.flush()
        records = (
            self.db.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).all()
        )
        previous = self._find_chain_tail(records)
        if previous is None and records:
            ordered, err, _orphans = self._build_chain_ordered_list(records)
            if err is None and ordered:
                previous = ordered[-1]
        next_seq = int(previous.chain_sequence or 0) + 1 if previous else 1
        return next_seq, previous

    def _enrich_actor_details(
        self, user_id: uuid.UUID, details: Optional[Dict[str, Any]]
    ) -> dict[str, Any]:
        from models.user import User

        payload = dict(details or {})
        user = self.db.query(User).filter(User.id == user_id).first()
        if user:
            payload.setdefault("actor_username", user.username)
            payload.setdefault("actor_role", user.role)
        return payload

    def create_record(
        self,
        record_type: str,
        case_id: uuid.UUID,
        user_id: uuid.UUID,
        evidence_id: Optional[uuid.UUID] = None,
        job_id: Optional[uuid.UUID] = None,
        sha256_input: Optional[str] = None,
        sha256_output: Optional[str] = None,
        sha256_params: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        *,
        commit: bool = True,
    ) -> CustodyRecord:
        """Create a new custody record, linking it to the previous record in the chain.

        O selo so avanca se, antes do elo novo, ele fechava no ultimo elo. Se nao
        fechava (elo removido ou alterado por fora da aplicacao), o elo entra e o
        selo fica como estava: a divergencia continua visivel ate o administrador
        registrar a decisao em elo proprio.
        """
        timestamp = datetime.now(timezone.utc).replace(tzinfo=None)

        with _CASE_LOCKS_GUARD:
            lock = _CASE_CHAIN_LOCKS[case_id]
        with lock:
            case = self._lock_case_row(case_id)
            next_seq, previous_record = self._allocate_chain_sequence(case_id)
            divergence = self.seal_divergence(case, previous_record) if case is not None else None
            reseal = divergence is None or record_type in _SEAL_OVERRIDES
            if divergence is not None and record_type == "case_imported":
                # Importacao so sela caso que nasceu nesta transacao (sem selo).
                reseal = divergence == "seal_missing" and not case.custody_seal_signature
            fresh_import = record_type == "case_imported" and reseal
            if divergence is not None and not fresh_import:
                logger.error(
                    "Caso %s: selo nao fecha no ultimo elo (%s); elo %s acrescentado %s",
                    case_id,
                    divergence,
                    record_type,
                    "e selo refeito: " + _SEAL_OVERRIDES[record_type] if reseal else "sem refazer o selo",
                )

            record = CustodyRecord(
                record_type=record_type,
                case_id=case_id,
                evidence_id=evidence_id,
                job_id=job_id,
                user_id=user_id,
                sha256_input=sha256_input,
                sha256_output=sha256_output,
                sha256_params=sha256_params,
                details=self._enrich_actor_details(user_id, details),
                chain_sequence=next_seq,
                previous_record_hash=(
                    previous_record.record_hash if previous_record else None
                ),
                timestamp=timestamp,
            )
            if record.id is None:
                record.id = uuid.uuid4()
            record.record_hash = self._compute_hash(record)

            signed = CustodySigningService().sign_digest_hex(record.record_hash)
            record.system_signature = signed["signature_b64"]
            record.signing_key_id = signed["signing_key_id"]

            self.db.add(record)
            if reseal:
                self.update_case_custody_seal(case_id)
            if commit:
                self.db.commit()
                self.db.refresh(record)
            else:
                self.db.flush()

            return record

    def current_seal_divergence(self, case_id: uuid.UUID) -> dict[str, Any] | None:
        case = self.db.query(Case).filter(Case.id == case_id).first()
        if case is None:
            return None
        records = self.db.query(CustodyRecord).filter(CustodyRecord.case_id == case_id).all()
        tail = self._find_chain_tail(records)
        reason = self.seal_divergence(case, tail)
        if reason is None:
            return None
        return {
            "reason": reason,
            "sealed_record_hash": case.custody_seal_record_hash,
            "sealed_record_present": any(
                r.record_hash == case.custody_seal_record_hash for r in records
            ),
            "seal": case.custody_seal,
            "seal_signature": case.custody_seal_signature,
            "seal_timestamp": case.custody_seal_timestamp.isoformat()
            if case.custody_seal_timestamp
            else None,
            "tail_record_id": str(tail.id) if tail else None,
            "tail_record_hash": tail.record_hash if tail else None,
            "tail_chain_sequence": tail.chain_sequence if tail else None,
            "records_now": len(records),
        }

    def record_seal_divergence_decision(
        self, case_id: uuid.UUID, admin_user, decision: str, justification: str
    ) -> CustodyRecord:
        """Elo proprio com a decisao do administrador sobre selo divergente.

        O elo guarda o selo antigo inteiro (hash, assinatura, data, elo selado) e o
        estado encontrado, e so entao o selo volta a acompanhar a cadeia.
        """
        if getattr(admin_user, "role", None) != "admin":
            raise PermissionError("Somente administrador registra decisao sobre selo divergente")
        justification = (justification or "").strip()
        if len(justification) < 10:
            raise ValueError("Justificativa obrigatoria (minimo de 10 caracteres)")
        divergence = self.current_seal_divergence(case_id)
        if divergence is None:
            raise ValueError("O selo deste caso fecha no ultimo elo; nao ha divergencia a decidir")
        return self.create_record(
            record_type=SEAL_DECISION_RECORD_TYPE,
            case_id=case_id,
            user_id=admin_user.id,
            details={
                "decision": decision,
                "justification": justification,
                "divergence": divergence,
                "links_at_decision": self.verify_chain_links(case_id),
            },
        )

    def acknowledged_divergences(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        rows = (
            self.db.query(CustodyRecord)
            .filter(
                CustodyRecord.case_id == case_id,
                CustodyRecord.record_type == SEAL_DECISION_RECORD_TYPE,
            )
            .order_by(CustodyRecord.chain_sequence.asc())
            .all()
        )
        return [
            {
                "record_id": str(r.id),
                "chain_sequence": r.chain_sequence,
                "timestamp": r.timestamp.isoformat() if r.timestamp else None,
                "user_id": str(r.user_id),
                "actor_username": (r.details or {}).get("actor_username"),
                "decision": (r.details or {}).get("decision"),
                "justification": (r.details or {}).get("justification"),
                "reason": ((r.details or {}).get("divergence") or {}).get("reason"),
            }
            for r in rows
        ]

    def verify_record(self, record_id: uuid.UUID) -> Dict[str, Any]:
        """Verify a single custody record hash."""
        record = self.db.query(CustodyRecord).filter(CustodyRecord.id == record_id).first()
        if not record:
            raise ValueError(f"Registro {record_id} nao encontrado")

        from services.custody_keyring import STATUS_LABELS, keyring_for_case

        computed = self._compute_hash(record)
        signature_valid = None
        signature_status = "unsigned"
        signature_fingerprint = None
        if record.system_signature:
            ring = keyring_for_case(self.db, record.case_id)
            signature_status, signature_fingerprint = ring.check_record(record)
            signature_valid = signature_status in ("local", "origin")
        return {
            "valid": self._record_hash_matches(record),
            "record": record,
            "computed_hash": computed,
            "signature_valid": signature_valid,
            "signature_status": signature_status,
            "signature_status_label": STATUS_LABELS.get(signature_status),
            "signature_fingerprint": signature_fingerprint,
        }

    def verify_chain(self, case_id: uuid.UUID) -> Dict[str, Any]:
        """Verificacao estrita: estrutura, sequencia 1..n, encadeamento, hash e selo."""
        result = self.verify_chain_links(case_id)
        acknowledged = self.acknowledged_divergences(case_id)
        if acknowledged:
            result["acknowledged_divergences"] = acknowledged
        if not result["valid"]:
            return result

        seal_check = self.verify_case_custody_seal(case_id)
        if not seal_check["valid"]:
            return {
                "valid": False,
                "records_checked": result["records_checked"],
                "first_invalid": None,
                "reason": f"custody_seal_invalid:{seal_check.get('reason', 'unknown')}",
                "seal_details": seal_check,
                "compromised": True,
                **({"acknowledged_divergences": acknowledged} if acknowledged else {}),
            }

        return {**result, "seal_valid": True}

    def verify_chain_links(self, case_id: uuid.UUID) -> Dict[str, Any]:
        """Estrutura, sequencia 1..n, encadeamento e hash de cada elo (sem o selo)."""
        records = (
            self.db.query(CustodyRecord)
            .filter(CustodyRecord.case_id == case_id)
            .all()
        )

        ordered, structure_reason, orphans = self._build_chain_ordered_list(records)
        if structure_reason:
            return {
                "valid": False,
                "records_checked": len(records),
                "first_invalid": str(records[0].id) if records else None,
                "reason": structure_reason,
            }
        if orphans:
            return {
                "valid": False,
                "records_checked": len(records),
                "first_invalid": str(orphans[0].id),
                "reason": "unlinked_custody_records",
            }

        assert ordered is not None
        prev_hash: str | None = None
        for idx, record in enumerate(ordered, start=1):
            if int(record.chain_sequence or 0) != idx:
                return {
                    "valid": False,
                    "records_checked": len(records),
                    "first_invalid": str(record.id),
                    "reason": "chain_sequence_gap",
                }
            stored_prev = record.previous_record_hash or None
            expected_prev = prev_hash or None
            if stored_prev != expected_prev:
                return {
                    "valid": False,
                    "records_checked": len(records),
                    "first_invalid": str(record.id),
                    "reason": "previous_record_hash_mismatch",
                }
            if not self._record_hash_matches(record):
                return {
                    "valid": False,
                    "records_checked": len(records),
                    "first_invalid": str(record.id),
                    "reason": "record_hash_mismatch",
                }
            prev_hash = record.record_hash

        return {
            "valid": True,
            "records_checked": len(records),
            "first_invalid": None,
        }

    def recompute_job_hash(self, job_id: uuid.UUID) -> Dict[str, Any]:
        """Recompute artifact/result hashes for a completed analysis job."""
        import json

        from core.reproducibility import compute_artifact_sha256

        job = self.db.query(AnalysisJob).filter(AnalysisJob.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")

        original_hash = job.result_sha256 or ""
        original_artifact = job.artifact_sha256 or ""
        new_hash = original_hash
        new_artifact = original_artifact

        result_dir = Path(job.result_path) if job.result_path else None
        if result_dir and result_dir.is_dir():
            result_json = result_dir / "result.json"
            if result_json.is_file():
                sha256 = hashlib.sha256()
                with open(result_json, "rb") as f:
                    for chunk in iter(lambda: f.read(8192), b""):
                        sha256.update(chunk)
                new_hash = sha256.hexdigest()
                with open(result_json, encoding="utf-8") as f:
                    result_payload = json.load(f)
                new_artifact, _, _ = compute_artifact_sha256(
                    job.technique, result_dir, result_payload
                )
        elif result_dir and result_dir.is_file():
            sha256 = hashlib.sha256()
            with open(result_dir, "rb") as f:
                for chunk in iter(lambda: f.read(8192), b""):
                    sha256.update(chunk)
            new_hash = sha256.hexdigest()

        artifact_reproducible = (
            bool(original_artifact) and new_artifact == original_artifact
        )
        result_reproducible = bool(original_hash) and new_hash == original_hash

        return {
            "reproducible": artifact_reproducible or result_reproducible,
            "artifact_reproducible": artifact_reproducible,
            "result_reproducible": result_reproducible,
            "original_hash": original_hash,
            "new_hash": new_hash,
            "original_artifact_sha256": original_artifact,
            "new_artifact_sha256": new_artifact,
            "determinism_profile": job.determinism_profile,
        }
