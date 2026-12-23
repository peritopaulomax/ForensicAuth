"""Export/import of forensic cases as Verification Case Package (VCP) ZIP archives."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import socket
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from models.analysis_job import AnalysisJob
from models.case import Case
from models.case_closure import CaseClosure, CaseClosureSignature
from models.custody_record import CustodyRecord
from models.evidence import Evidence
from models.user import User
from services.case_access import assert_can_create_case, get_accessible_case
from services.case_lifecycle_service import ForensicManifestBuilder
from services.custody_service import CustodyService
from services.custody_signing_service import CustodySigningService

VCP_SCHEMA_VERSION = "1"


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def _iso_ts(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _naive_utc(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _deletion_by_evidence_id(records: list) -> dict[str, dict[str, Any]]:
    """Elo evidence_deleted é a prova de que o binário saiu de propósito."""
    found: dict[str, dict[str, Any]] = {}
    for rec in records or []:
        if rec.get("record_type") != "evidence_deleted" or not rec.get("evidence_id"):
            continue
        details = rec.get("details") or {}
        found[str(rec["evidence_id"])] = {
            "sha256": rec.get("sha256_input") or details.get("sha256"),
            "deleted_at": rec.get("timestamp"),
            "deleted_by": rec.get("user_id"),
        }
    return found


def _file_label(name: str | None, evidence_id: Any, sha: str) -> str:
    shown = name or "arquivo"
    short = f"{sha[:12]}…" if sha else "?"
    return f"{shown} (evidencia {evidence_id}, sha256 {short})"


_BRASILIA = timezone(timedelta(hours=-3), "BRT")


def deleted_case_notice(db: Session, case: Case) -> dict[str, Any]:
    """Aviso de reimportacao de caso excluido aqui; a saida e restaurar, nunca substituir."""
    deleter = db.query(User).filter(User.id == case.deleted_by).first() if case.deleted_by else None
    deleted_by_name = deleter.username if deleter else "usuario desconhecido"
    deleted_at = _naive_utc(case.deleted_at)
    when = (
        deleted_at.replace(tzinfo=timezone.utc).astimezone(_BRASILIA).strftime("%d/%m/%Y")
        if deleted_at
        else "data desconhecida"
    )
    return {
        "case_id": str(case.id),
        "deleted_at": _iso_ts(case.deleted_at),
        "deleted_by": str(case.deleted_by) if case.deleted_by else None,
        "deleted_by_username": deleter.username if deleter else None,
        "restorable": True,
        "message": (
            f"Este caso já existe aqui e foi excluído em {when} por {deleted_by_name}. "
            "Você pode restaurar o caso usando este mesmo pacote."
        ),
    }


class CaseTransferService:
    """Build, validate and ingest VCP packages."""

    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.settings = settings or get_settings()
        self.signing = CustodySigningService(self.settings)

    def export_case(
        self,
        case_id: uuid.UUID,
        current_user: User,
        output_path: Path,
    ) -> Path:
        case = get_accessible_case(self.db, case_id, current_user)

        records = (
            self.db.query(CustodyRecord)
            .filter(CustodyRecord.case_id == case_id)
            .order_by(CustodyRecord.chain_sequence.asc())
            .all()
        )
        evidence_ids_in_chain = {r.evidence_id for r in records if r.evidence_id}
        evidences = self.db.query(Evidence).filter(Evidence.case_id == case_id).all()
        if evidence_ids_in_chain:
            present = {e.id for e in evidences}
            missing = evidence_ids_in_chain - present
            if missing:
                evidences.extend(
                    self.db.query(Evidence).filter(Evidence.id.in_(missing)).all()
                )
        closures = (
            self.db.query(CaseClosure)
            .filter(CaseClosure.case_id == case_id)
            .order_by(CaseClosure.closure_sequence.asc())
            .all()
        )
        closure_sigs: list[dict] = []
        for cl in closures:
            for sig in cl.additional_signatures or []:
                closure_sigs.append(
                    {
                        "id": str(sig.id),
                        "closure_id": str(sig.closure_id),
                        "user_id": str(sig.user_id),
                        "system_signature": sig.system_signature,
                        "signed_at": _iso_ts(sig.signed_at),
                    }
                )

        user_ids: set[uuid.UUID] = {case.created_by}
        if case.assigned_to:
            user_ids.add(case.assigned_to)
        for r in records:
            user_ids.add(r.user_id)
        for e in evidences:
            user_ids.add(e.uploaded_by)
            if e.deleted_by:
                user_ids.add(e.deleted_by)
        for cl in closures:
            user_ids.add(cl.signed_by)

        job_ids = {r.job_id for r in records if r.job_id}
        jobs_payload: list[dict] = []
        if job_ids:
            jobs = self.db.query(AnalysisJob).filter(AnalysisJob.id.in_(job_ids)).all()
            for j in jobs:
                jobs_payload.append(
                    {
                        "id": str(j.id),
                        "evidence_id": str(j.evidence_id),
                        "technique": j.technique,
                        "status": j.status,
                        "parameters": j.parameters or {},
                        "result_path": j.result_path,
                        "result_sha256": j.result_sha256,
                        "artifact_sha256": j.artifact_sha256,
                        "runtime_manifest": j.runtime_manifest or {},
                        "determinism_profile": j.determinism_profile,
                        "created_by": str(j.created_by),
                        "created_at": _iso_ts(j.created_at),
                    }
                )
                user_ids.add(j.created_by)

        users = self.db.query(User).filter(User.id.in_(user_ids)).all()
        users_payload = [
            {
                "id": str(u.id),
                "username": u.username,
                "email": u.email,
                "role": u.role,
            }
            for u in users
        ]

        deleted_ids_in_chain = {
            str(rec.evidence_id)
            for rec in records
            if rec.record_type == "evidence_deleted" and rec.evidence_id
        }
        unsigned_deletion = [
            ev
            for ev in evidences
            if ev.deleted_at is not None and str(ev.id) not in deleted_ids_in_chain
        ]
        if unsigned_deletion:
            labels = "; ".join(
                _file_label(ev.original_filename or ev.filename, ev.id, ev.sha256 or "")
                for ev in unsigned_deletion
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    "Exportacao interrompida: evidencia marcada como excluida sem elo "
                    f"evidence_deleted na cadeia: {labels}"
                ),
            )

        sha_sources: dict[str, Path] = {}
        active_without_file: list[Evidence] = []
        for ev in evidences:
            if ev.deleted_at is not None:
                continue
            if not ev.sha256:
                active_without_file.append(ev)
                continue
            path = Path(ev.file_path)
            if path.is_file():
                sha_sources.setdefault(ev.sha256, path)
            else:
                active_without_file.append(ev)
        missing_active = [
            ev
            for ev in active_without_file
            if not ev.sha256 or ev.sha256 not in sha_sources
        ]
        if missing_active:
            labels = "; ".join(
                _file_label(ev.original_filename or ev.filename, ev.id, ev.sha256 or "")
                for ev in missing_active
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    "Exportacao interrompida: arquivo ausente no disco para evidencia "
                    f"ainda ativa: {labels}"
                ),
            )
        file_entries = {
            sha: _sha256_file(path) for sha, path in sha_sources.items()
        }

        case_payload = {
            "id": str(case.id),
            "protocol_number": case.protocol_number,
            "inquiry_number": case.inquiry_number,
            "process_number": case.process_number,
            "title": case.title,
            "description": case.description,
            "status": case.status,
            "created_by": str(case.created_by),
            "assigned_to": str(case.assigned_to) if case.assigned_to else None,
            "created_at": _iso_ts(case.created_at),
            "updated_at": _iso_ts(case.updated_at),
        }

        evidences_payload = []
        for ev in evidences:
            evidences_payload.append(
                {
                    "id": str(ev.id),
                    "case_id": str(ev.case_id),
                    "filename": ev.filename,
                    "original_filename": ev.original_filename,
                    "file_size": ev.file_size,
                    "file_type": ev.file_type,
                    "mime_type": ev.mime_type,
                    "sha256": ev.sha256,
                    "extra_metadata": ev.extra_metadata or {},
                    "uploaded_by": str(ev.uploaded_by),
                    "created_at": _iso_ts(ev.created_at),
                    "deleted_at": _iso_ts(ev.deleted_at) if ev.deleted_at else None,
                    "deleted_by": str(ev.deleted_by) if ev.deleted_by else None,
                    "storage_kind": (
                        "derivative"
                        if "derivative" in str(ev.file_path).replace("\\", "/").lower()
                        else "upload"
                    ),
                }
            )

        records_payload = []
        for rec in records:
            records_payload.append(
                {
                    "id": str(rec.id),
                    "record_type": rec.record_type,
                    "case_id": str(rec.case_id),
                    "evidence_id": str(rec.evidence_id) if rec.evidence_id else None,
                    "job_id": str(rec.job_id) if rec.job_id else None,
                    "user_id": str(rec.user_id),
                    "sha256_input": rec.sha256_input,
                    "sha256_output": rec.sha256_output,
                    "sha256_params": rec.sha256_params,
                    "details": rec.details or {},
                    "previous_record_hash": rec.previous_record_hash,
                    "record_hash": rec.record_hash,
                    "chain_sequence": rec.chain_sequence,
                    "system_signature": rec.system_signature,
                    "signing_key_id": rec.signing_key_id,
                    "timestamp": _iso_ts(rec.timestamp),
                }
            )

        closures_payload = []
        for cl in closures:
            closures_payload.append(
                {
                    "id": str(cl.id),
                    "case_id": str(cl.case_id),
                    "closure_sequence": cl.closure_sequence,
                    "manifest_sha256": cl.manifest_sha256,
                    "manifest_json": cl.manifest_json or {},
                    "signature_mode": cl.signature_mode,
                    "system_signature": cl.system_signature,
                    "signed_by": str(cl.signed_by),
                    "signed_at": _iso_ts(cl.signed_at),
                    "custody_record_id": str(cl.custody_record_id)
                    if cl.custody_record_id
                    else None,
                    "accepts_additional_signatures": cl.accepts_additional_signatures,
                }
            )

        package_meta = {
            "vcp_schema_version": VCP_SCHEMA_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "exported_by": str(current_user.id),
            "exported_by_username": current_user.username,
            "origin": {
                "app_name": self.settings.APP_NAME,
                "app_version": self.settings.APP_VERSION,
                "hostname": socket.gethostname(),
                "docker_image": self.settings.FORENSICAUTH_IMAGE_TAG or None,
                "docker_image_digest": self.settings.FORENSICAUTH_IMAGE_DIGEST or None,
            },
            "case_id": str(case.id),
            "protocol_number": case.protocol_number,
            "file_manifest": file_entries,
        }
        keys_payload, unverified = self._export_keys(case.id)
        # Impressoes digitais dentro do package.json: o package_sha256 passa a cobri-las.
        package_meta["signing_keys"] = [
            {"fingerprint": k["fingerprint"], "role": k["role"], "label": k.get("label")}
            for k in keys_payload
        ]
        package_meta["unverified_record_ids"] = unverified
        package_meta["package_sha256"] = hashlib.sha256(
            _canonical_json(
                {k: v for k, v in package_meta.items() if k != "package_sha256"}
            ).encode("utf-8")
        ).hexdigest()

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("package.json", _canonical_json(package_meta))
            zf.writestr("case/case.json", _canonical_json(case_payload))
            zf.writestr("case/users.json", _canonical_json(users_payload))
            zf.writestr("case/evidences.json", _canonical_json(evidences_payload))
            zf.writestr(
                "case/custody_records.json", _canonical_json(records_payload)
            )
            if jobs_payload:
                zf.writestr("case/analysis_jobs.json", _canonical_json(jobs_payload))
            zf.writestr("case/closures.json", _canonical_json(closures_payload))
            zf.writestr(
                "case/closure_signatures.json", _canonical_json(closure_sigs)
            )
            zf.writestr("crypto/signing_key_id.txt", self.signing.key_id)
            zf.writestr("crypto/public_key.pem", self.signing.public_key_pem())
            zf.writestr("crypto/keys.json", _canonical_json(keys_payload))

            for sha, src in sha_sources.items():
                zf.write(src, f"files/{sha}")

        return output_path

    def _export_keys(self, case_id: uuid.UUID) -> tuple[list[dict[str, Any]], list[str]]:
        """Chave desta instalacao e todas as de origem que conferem elos do caso."""
        from services.custody_keyring import keyring_for_case

        ring = keyring_for_case(self.db, case_id, self.signing)
        summary = ring.summarize()
        keys = [
            {
                "fingerprint": self.signing.fingerprint,
                "public_key_pem": self.signing.public_key_pem(),
                "label": self.signing.key_id,
                "role": "exporter",
            }
        ]
        for key in ring.origin_keys:
            keys.append(
                {
                    "fingerprint": key.fingerprint,
                    "public_key_pem": key.public_key_pem,
                    "label": key.label,
                    "role": "origin",
                    "source_package_sha256": key.package_sha256,
                }
            )
        unverified = [item["record_id"] for item in summary["origin_key_missing"]]
        return keys, unverified

    def _read_package(self, zip_path: Path) -> dict[str, Any]:
        if not zip_path.is_file():
            raise HTTPException(status_code=400, detail="Arquivo VCP (Verification Case Package) invalido")
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())

            def read_json(name: str) -> Any:
                if name not in names:
                    raise HTTPException(
                        status_code=400, detail=f"Pacote incompleto: falta {name}"
                    )
                return json.loads(zf.read(name).decode("utf-8"))

            package = read_json("package.json")
            if package.get("vcp_schema_version") != VCP_SCHEMA_VERSION:
                raise HTTPException(
                    status_code=400,
                    detail="Versao de schema VCP nao suportada",
                )

            return {
                "zip": zf,
                "package": package,
                "case": read_json("case/case.json"),
                "users": read_json("case/users.json"),
                "evidences": read_json("case/evidences.json"),
                "custody_records": read_json("case/custody_records.json"),
                "closures": read_json("case/closures.json"),
                "closure_signatures": read_json("case/closure_signatures.json"),
                "signing_key_id": zf.read("crypto/signing_key_id.txt")
                .decode("utf-8")
                .strip(),
                "public_key_pem": zf.read("crypto/public_key.pem").decode("utf-8"),
                "zip_path": zip_path,
            }

    def validate_package(self, zip_path: Path, db: Session | None = None) -> dict[str, Any]:
        """Dry-run validation without DB writes."""
        with zipfile.ZipFile(zip_path, "r") as zf:
            payload = self._load_from_zipfile(zf, zip_path)

        issues: list[str] = []
        # Aviso, nao bloqueio: VCPs de versoes antigas nao podem ser recusados por isso.
        # A recuperacao de chave de origem exige o hash (recover_origin_keys).
        package_sha256_ok = self._package_sha256_ok(payload["package"])
        file_report = self._validate_files(payload, issues)
        chain_report = self._validate_chain(payload, issues)
        sig_report = self._validate_signatures(payload, issues)
        closure_report = self._validate_closures(payload, issues)

        conflict_report: dict[str, Any] = {"ok": True, "conflicts": []}
        if db is not None:
            conflict_report = self._check_import_conflicts(db, payload, issues)

        valid = (
            not issues
            and file_report.get("ok", False)
            and chain_report.get("valid", False)
            and sig_report.get("ok", False)
            and closure_report.get("ok", False)
            and conflict_report.get("ok", True)
        )

        return {
            "valid": valid,
            "issues": issues,
            "package": {
                "protocol_number": payload["case"].get("protocol_number"),
                "case_id": payload["case"].get("id"),
                "exported_at": payload["package"].get("exported_at"),
                "origin": payload["package"].get("origin"),
                "package_sha256": payload["package"].get("package_sha256"),
                "package_sha256_ok": package_sha256_ok,
            },
            "files": file_report,
            "chain": chain_report,
            "signatures": sig_report,
            "closures": closure_report,
            "conflicts": conflict_report,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _load_from_zipfile(self, zf: zipfile.ZipFile, zip_path: Path) -> dict[str, Any]:
        names = set(zf.namelist())

        def read_json(name: str) -> Any:
            if name not in names:
                raise HTTPException(
                    status_code=400, detail=f"Pacote incompleto: falta {name}"
                )
            return json.loads(zf.read(name).decode("utf-8"))

        package = read_json("package.json")
        if package.get("vcp_schema_version") != VCP_SCHEMA_VERSION:
            raise HTTPException(
                status_code=400, detail="Versao de schema VCP nao suportada"
            )

        analysis_jobs: list = []
        if "case/analysis_jobs.json" in names:
            analysis_jobs = read_json("case/analysis_jobs.json")

        return {
            "package": package,
            "case": read_json("case/case.json"),
            "users": read_json("case/users.json"),
            "evidences": read_json("case/evidences.json"),
            "analysis_jobs": analysis_jobs,
            "custody_records": read_json("case/custody_records.json"),
            "closures": read_json("case/closures.json"),
            "closure_signatures": read_json("case/closure_signatures.json"),
            "signing_key_id": zf.read("crypto/signing_key_id.txt").decode("utf-8").strip(),
            "public_key_pem": zf.read("crypto/public_key.pem").decode("utf-8"),
            "keys": read_json("crypto/keys.json") if "crypto/keys.json" in names else [],
            "zip_path": zip_path,
            "zip_names": names,
        }

    def _validate_files(self, payload: dict, issues: list[str]) -> dict[str, Any]:
        """Binário obrigatório só para evidência ativa.

        Evidência com elo ``evidence_deleted`` na cadeia exportada não traz
        ``files/{sha256}``. Pacotes antigos podem ainda listar esse hash no
        ``file_manifest``; a ausência continua válida.
        """
        manifest = payload["package"].get("file_manifest") or {}
        deletions = _deletion_by_evidence_id(payload.get("custody_records"))
        evidences = payload.get("evidences") or []
        names = payload["zip_names"]

        active_by_sha: dict[str, list[dict]] = {}
        deleted_by_sha: dict[str, list[dict]] = {}
        unsigned_deletion: list[dict] = []
        for ev in evidences:
            sha = ev.get("sha256") or ""
            eid = str(ev.get("id"))
            chain_deleted = eid in deletions
            if ev.get("deleted_at") and not chain_deleted:
                unsigned_deletion.append(ev)
            if not sha:
                if not chain_deleted:
                    active_by_sha.setdefault("", []).append(ev)
                continue
            if chain_deleted:
                deleted_by_sha.setdefault(sha, []).append(ev)
            else:
                active_by_sha.setdefault(sha, []).append(ev)

        missing: list[dict] = []
        mismatch: list[dict] = []
        omitted: list[dict] = []
        checked = 0
        zf = zipfile.ZipFile(payload["zip_path"], "r")
        try:
            checked_shas: set[str] = set()

            def _check_bytes(sha: str, expected: str | None) -> None:
                nonlocal checked
                if sha in checked_shas:
                    return
                checked_shas.add(sha)
                data = zf.read(f"files/{sha}")
                actual = hashlib.sha256(data).hexdigest()
                checked += 1
                if actual != sha or (expected is not None and actual != expected):
                    mismatch.append(
                        {
                            "sha256": sha,
                            "expected": expected if expected is not None else sha,
                            "actual": actual,
                        }
                    )

            for sha, evs in active_by_sha.items():
                arc = f"files/{sha}" if sha else ""
                if not sha or arc not in names:
                    for ev in evs:
                        missing.append(
                            {
                                "sha256": sha,
                                "path": arc,
                                "evidence_id": ev.get("id"),
                                "filename": ev.get("original_filename") or ev.get("filename"),
                            }
                        )
                    continue
                _check_bytes(sha, manifest.get(sha))

            for sha, expected in manifest.items():
                if sha in active_by_sha:
                    continue
                arc = f"files/{sha}"
                owners = deleted_by_sha.get(sha) or []
                if arc not in names:
                    if owners:
                        for ev in owners:
                            omitted.append(
                                {
                                    "sha256": sha,
                                    "evidence_id": ev.get("id"),
                                    "filename": ev.get("original_filename")
                                    or ev.get("filename"),
                                    "reason": "evidence_deleted",
                                }
                            )
                    else:
                        missing.append(
                            {
                                "sha256": sha,
                                "path": arc,
                                "evidence_id": None,
                                "filename": None,
                            }
                        )
                    continue
                _check_bytes(sha, expected)

            omitted_ids = {item.get("evidence_id") for item in omitted}
            for sha, evs in deleted_by_sha.items():
                if f"files/{sha}" in names:
                    continue
                for ev in evs:
                    if ev.get("id") in omitted_ids:
                        continue
                    omitted.append(
                        {
                            "sha256": sha,
                            "evidence_id": ev.get("id"),
                            "filename": ev.get("original_filename") or ev.get("filename"),
                            "reason": "evidence_deleted",
                        }
                    )
        finally:
            zf.close()

        if unsigned_deletion:
            labels = "; ".join(
                _file_label(
                    ev.get("original_filename") or ev.get("filename"),
                    ev.get("id"),
                    ev.get("sha256") or "",
                )
                for ev in unsigned_deletion[:8]
            )
            issues.append(
                "Evidencia marcada como excluida sem elo evidence_deleted na cadeia: "
                + labels
            )
        if missing:
            labels = []
            for item in missing[:8]:
                if item.get("filename") or item.get("evidence_id"):
                    labels.append(
                        _file_label(item.get("filename"), item.get("evidence_id"), item["sha256"])
                    )
                else:
                    labels.append(f"files/{item['sha256']}")
            extra = len(missing) - len(labels)
            message = f"{len(missing)} arquivo(s) ausente(s) no pacote: " + "; ".join(labels)
            if extra:
                message += f"; e mais {extra}"
            issues.append(message)
        if mismatch:
            issues.append(f"{len(mismatch)} arquivo(s) com hash divergente")

        return {
            "ok": not missing and not mismatch and not unsigned_deletion,
            "checked": checked,
            "missing": missing,
            "hash_mismatch": mismatch,
            "omitted_deleted": omitted,
        }

    def _validate_chain(self, payload: dict, issues: list[str]) -> dict[str, Any]:
        records = sorted(
            payload["custody_records"],
            key=lambda r: int(r.get("chain_sequence") or 0),
        )
        if not records:
            return {"valid": True, "records_checked": 0}

        svc = CustodyService(self.db)
        invalid = None
        for rec in records:
            obj = CustodyRecord(
                record_type=rec["record_type"],
                case_id=uuid.UUID(rec["case_id"]),
                evidence_id=uuid.UUID(rec["evidence_id"]) if rec.get("evidence_id") else None,
                job_id=uuid.UUID(rec["job_id"]) if rec.get("job_id") else None,
                user_id=uuid.UUID(rec["user_id"]),
                sha256_input=rec.get("sha256_input"),
                sha256_output=rec.get("sha256_output"),
                sha256_params=rec.get("sha256_params"),
                details=rec.get("details") or {},
                previous_record_hash=rec.get("previous_record_hash"),
                record_hash=rec["record_hash"],
                chain_sequence=int(rec.get("chain_sequence") or 0),
                timestamp=datetime.fromisoformat(
                    rec["timestamp"].replace("Z", "+00:00")
                ).replace(tzinfo=None),
            )
            if not svc._record_hash_matches(obj):
                invalid = rec.get("id")
                issues.append(f"Hash invalido no registro {invalid}")
                break

        ordered, err, orphans = svc._build_chain_ordered_list(
            [
                CustodyRecord(
                    id=uuid.UUID(r["id"]),
                    record_type=r["record_type"],
                    case_id=uuid.UUID(r["case_id"]),
                    previous_record_hash=r.get("previous_record_hash"),
                    record_hash=r["record_hash"],
                    chain_sequence=int(r.get("chain_sequence") or 0),
                    timestamp=datetime.fromisoformat(
                        r["timestamp"].replace("Z", "+00:00")
                    ).replace(tzinfo=None),
                    user_id=uuid.UUID(r["user_id"]),
                )
                for r in records
            ]
        )
        valid = invalid is None and err is None and not orphans
        if err:
            issues.append(f"Cadeia invalida: {err}")
        if orphans:
            issues.append(f"{len(orphans)} registro(s) orfao(s) na cadeia exportada")

        for idx, rec in enumerate(ordered or [], start=1):
            if int(rec.chain_sequence or 0) != idx:
                valid = False
                issues.append("Gap de chain_sequence na cadeia exportada")
                break

        return {
            "valid": valid,
            "records_checked": len(records),
            "first_invalid": invalid,
        }

    @staticmethod
    def _package_keys(payload: dict, issues: list[str] | None = None) -> list[dict[str, Any]]:
        """Chave de quem exportou + chaves de origem do keys.json, com impressao conferida.

        Se o package.json lista as impressoes (``signing_keys``), so valem chaves listadas:
        assim o package_sha256 cobre tambem as chaves.
        """
        from services.custody_signing_service import _decode_public_key, public_key_fingerprint

        listed = {
            k.get("fingerprint")
            for k in (payload["package"].get("signing_keys") or [])
            if k.get("fingerprint")
        }
        candidates = [
            {"public_key_pem": payload["public_key_pem"], "label": payload.get("signing_key_id"), "role": "exporter"}
        ] + list(payload.get("keys") or [])
        keys: list[dict[str, Any]] = []
        for entry in candidates:
            try:
                pub = _decode_public_key(entry.get("public_key_pem") or "")
            except Exception:
                if issues is not None:
                    issues.append("Chave publica invalida no pacote")
                continue
            fp = public_key_fingerprint(pub)
            if entry.get("fingerprint") and entry["fingerprint"] != fp:
                if issues is not None:
                    issues.append("Impressao digital de chave nao confere com a chave do pacote")
                continue
            if listed and fp not in listed:
                if issues is not None:
                    issues.append("Chave no pacote fora da lista coberta pelo package_sha256")
                continue
            if any(k["fingerprint"] == fp for k in keys):
                continue
            keys.append(
                {
                    "fingerprint": fp,
                    "public_key_pem": entry["public_key_pem"],
                    "label": entry.get("label"),
                    "role": entry.get("role") or "origin",
                    "public_key": pub,
                }
            )
        return keys

    @staticmethod
    def _package_sha256_ok(package: dict) -> bool:
        declared = package.get("package_sha256")
        if not declared:
            return False
        recomputed = hashlib.sha256(
            _canonical_json({k: v for k, v in package.items() if k != "package_sha256"}).encode("utf-8")
        ).hexdigest()
        return recomputed == declared

    def _validate_signatures(self, payload: dict, issues: list[str]) -> dict[str, Any]:
        from services.custody_signing_service import verify_with_public_key

        local_issues: list[str] = []
        keys = self._package_keys(payload, local_issues)
        issues.extend(sorted(set(local_issues)))
        if not keys:
            issues.append("Chave publica invalida no pacote")
            return {"ok": False, "checked": 0, "invalid": []}

        declared_unverified = {
            str(x) for x in (payload["package"].get("unverified_record_ids") or [])
        }
        invalid: list[str] = []
        missing: list[str] = []
        by_key: dict[str, int] = {}
        checked = 0
        for rec in payload["custody_records"]:
            sig = rec.get("system_signature")
            if not sig:
                continue
            checked += 1
            fp = next(
                (k["fingerprint"] for k in keys if verify_with_public_key(k["public_key"], rec["record_hash"], sig)),
                None,
            )
            if fp:
                by_key[fp] = by_key.get(fp, 0) + 1
            elif str(rec["id"]) in declared_unverified:
                missing.append(rec["id"])
            else:
                invalid.append(rec["id"])

        if invalid:
            issues.append(
                f"{len(invalid)} assinatura(s) Ed25519 nao conferem com nenhuma chave do pacote"
            )

        return {
            "ok": not invalid,
            "checked": checked,
            "invalid": invalid,
            "origin_key_missing": missing,
            "by_key": by_key,
            "keys": [
                {"fingerprint": k["fingerprint"], "role": k["role"], "label": k["label"]} for k in keys
            ],
        }

    def _validate_closures(self, payload: dict, issues: list[str]) -> dict[str, Any]:
        from services.custody_signing_service import verify_with_public_key

        keys = self._package_keys(payload)
        builder = ForensicManifestBuilder()
        invalid = []
        for cl in payload["closures"]:
            stored = cl.get("manifest_json") or {}
            recomputed = builder.hash_manifest(
                {k: v for k, v in stored.items() if k != "manifest_sha256"}
            )
            if recomputed != cl.get("manifest_sha256"):
                invalid.append({"closure_id": cl["id"], "reason": "manifest_hash"})
                continue
            sig = cl.get("system_signature")
            if sig and not any(
                verify_with_public_key(k["public_key"], cl["manifest_sha256"], sig) for k in keys
            ):
                invalid.append({"closure_id": cl["id"], "reason": "primary_sig"})

        for sig in payload["closure_signatures"]:
            cl = next(
                (c for c in payload["closures"] if c["id"] == sig["closure_id"]),
                None,
            )
            if not cl:
                invalid.append({"signature_id": sig["id"], "reason": "orphan_sig"})
                continue
            if not any(
                verify_with_public_key(k["public_key"], cl["manifest_sha256"], sig["system_signature"])
                for k in keys
            ):
                invalid.append({"signature_id": sig["id"], "reason": "extra_sig"})

        if invalid:
            issues.append(f"{len(invalid)} fechamento(s)/assinatura(s) invalidos")

        return {"ok": not invalid, "invalid": invalid}

    def _check_import_conflicts(
        self, db: Session, payload: dict, issues: list[str]
    ) -> dict[str, Any]:
        case_id = uuid.UUID(payload["case"]["id"])
        protocol = payload["case"]["protocol_number"]
        conflicts: list[dict[str, Any]] = []
        deleted_case: dict[str, Any] | None = None

        existing = db.query(Case).filter(Case.id == case_id).first()
        if existing:
            if existing.deleted_at is None:
                conflicts.append({"type": "case_id_exists", "case_id": str(case_id)})
            else:
                deleted_case = deleted_case_notice(db, existing)
                conflicts.append({"type": "case_deleted_here", **deleted_case})
                issues.append(deleted_case["message"])

        if (
            db.query(Case)
            .filter(Case.protocol_number == protocol, Case.deleted_at.is_(None))
            .first()
        ):
            conflicts.append(
                {"type": "protocol_exists", "protocol_number": protocol}
            )

        if conflicts and deleted_case is None:
            issues.append("Conflito de importacao com casos existentes")

        ok = not conflicts
        return {
            "ok": ok,
            "conflicts": conflicts,
            "deleted_case": deleted_case,
            "message": (
                deleted_case["message"]
                if deleted_case
                else ("Conflito de importacao com casos existentes" if conflicts else None)
            ),
        }

    def import_case(
        self,
        zip_path: Path,
        current_user: User,
        *,
        skip_conflict_check: bool = False,
    ) -> dict[str, Any]:
        assert_can_create_case(current_user)
        report = self.validate_package(
            zip_path, db=None if skip_conflict_check else self.db
        )
        deleted_case = (report.get("conflicts") or {}).get("deleted_case")
        if deleted_case:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={**deleted_case, "deleted_case": deleted_case},
            )
        if not report["valid"]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "message": "Verification Case Package (VCP) falhou na validacao",
                    "report": report,
                },
            )

        with zipfile.ZipFile(zip_path, "r") as zf:
            payload = self._load_from_zipfile(zf, zip_path)

        if not skip_conflict_check:
            conflicts = self._check_import_conflicts(self.db, payload, [])
            if not conflicts["ok"]:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        **conflicts,
                        "message": conflicts["message"],
                    },
                )

        case_data = payload["case"]
        case_id = uuid.UUID(case_data["id"])

        existing_case = self.db.query(Case).filter(Case.id == case_id).first()
        if existing_case:
            if existing_case.deleted_at is not None:
                notice = deleted_case_notice(self.db, existing_case)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={**notice, "deleted_case": notice},
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "message": (
                        "Ja existe um caso ativo com este ID. "
                        "Exclua o caso ou importe em outra instancia."
                    ),
                    "case_id": str(case_id),
                    "protocol_number": existing_case.protocol_number,
                },
            )

        self._ensure_stub_users(self._collect_users_for_import(payload))

        case = Case(
            id=case_id,
            protocol_number=case_data["protocol_number"],
            inquiry_number=case_data.get("inquiry_number"),
            process_number=case_data.get("process_number"),
            title=case_data["title"],
            description=case_data.get("description"),
            status=(
                "aberto"
                if case_data.get("status") in (None, "em_andamento")
                else case_data["status"]
            ),
            created_by=uuid.UUID(case_data["created_by"]),
            assigned_to=(
                uuid.UUID(case_data["assigned_to"])
                if case_data.get("assigned_to")
                else None
            ),
            created_at=datetime.fromisoformat(
                case_data["created_at"].replace("Z", "+00:00")
            ).replace(tzinfo=None),
            updated_at=datetime.fromisoformat(
                case_data["updated_at"].replace("Z", "+00:00")
            ).replace(tzinfo=None),
        )
        self.db.add(case)
        self.db.flush()

        upload_root = Path(self.settings.UPLOAD_DIR)
        deriv_root = Path(self.settings.DERIVATIVES_DIR)
        upload_root.mkdir(parents=True, exist_ok=True)
        deriv_root.mkdir(parents=True, exist_ok=True)

        deletions = _deletion_by_evidence_id(payload.get("custody_records"))
        with zipfile.ZipFile(zip_path, "r") as zf:
            zip_names = set(zf.namelist())
            for ev in payload["evidences"]:
                sha = ev["sha256"]
                deletion = deletions.get(str(ev["id"]))
                kind = ev.get("storage_kind", "upload")
                if kind == "derivative":
                    dest_dir = deriv_root / str(case_id)
                else:
                    dest_dir = upload_root / str(case_id)
                if deletion:
                    dest_path = ""
                    deleted_at = _naive_utc(deletion.get("deleted_at")) or _naive_utc(
                        ev.get("deleted_at")
                    )
                    deleted_by_raw = deletion.get("deleted_by") or ev.get("deleted_by")
                else:
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest = dest_dir / ev["filename"]
                    arc = f"files/{sha}"
                    if arc not in zip_names:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=(
                                "Arquivo ausente no pacote para evidencia ativa: "
                                + _file_label(
                                    ev.get("original_filename") or ev.get("filename"),
                                    ev.get("id"),
                                    sha,
                                )
                            ),
                        )
                    with zf.open(arc) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
                    dest_path = str(dest)
                    deleted_at = None
                    deleted_by_raw = None

                evidence = Evidence(
                    id=uuid.UUID(ev["id"]),
                    case_id=case_id,
                    filename=ev["filename"],
                    original_filename=ev["original_filename"],
                    file_path=dest_path,
                    file_size=ev["file_size"],
                    file_type=ev["file_type"],
                    mime_type=ev.get("mime_type"),
                    sha256=ev["sha256"],
                    extra_metadata=ev.get("extra_metadata") or {},
                    uploaded_by=uuid.UUID(ev["uploaded_by"]),
                    created_at=datetime.fromisoformat(
                        ev["created_at"].replace("Z", "+00:00")
                    ).replace(tzinfo=None),
                    deleted_at=deleted_at,
                    deleted_by=uuid.UUID(str(deleted_by_raw)) if deleted_by_raw else None,
                )
                self.db.add(evidence)

        self.db.flush()

        self._ensure_stub_evidences(payload, case_id, case_data)
        self._sync_analysis_jobs_for_import(payload)

        for rec in payload["custody_records"]:
            self.db.add(
                CustodyRecord(
                    id=uuid.UUID(rec["id"]),
                    record_type=rec["record_type"],
                    case_id=case_id,
                    evidence_id=(
                        uuid.UUID(rec["evidence_id"])
                        if rec.get("evidence_id")
                        else None
                    ),
                    job_id=(
                        uuid.UUID(rec["job_id"]) if rec.get("job_id") else None
                    ),
                    user_id=uuid.UUID(rec["user_id"]),
                    sha256_input=rec.get("sha256_input"),
                    sha256_output=rec.get("sha256_output"),
                    sha256_params=rec.get("sha256_params"),
                    details=rec.get("details") or {},
                    previous_record_hash=rec.get("previous_record_hash"),
                    record_hash=rec["record_hash"],
                    chain_sequence=int(rec.get("chain_sequence") or 0),
                    system_signature=rec.get("system_signature"),
                    signing_key_id=rec.get("signing_key_id"),
                    timestamp=datetime.fromisoformat(
                        rec["timestamp"].replace("Z", "+00:00")
                    ).replace(tzinfo=None),
                )
            )
        # O fechamento aponta para custody_records.id. Sem este flush o
        # SQLAlchemy pode inserir case_closures antes da cadeia.
        self.db.flush()

        for cl in payload["closures"]:
            self.db.add(
                CaseClosure(
                    id=uuid.UUID(cl["id"]),
                    case_id=case_id,
                    closure_sequence=cl["closure_sequence"],
                    manifest_sha256=cl["manifest_sha256"],
                    manifest_json=cl.get("manifest_json") or {},
                    signature_mode=cl.get("signature_mode", "system"),
                    system_signature=cl.get("system_signature"),
                    signed_by=uuid.UUID(cl["signed_by"]),
                    signed_at=datetime.fromisoformat(
                        cl["signed_at"].replace("Z", "+00:00")
                    ).replace(tzinfo=None),
                    custody_record_id=(
                        uuid.UUID(cl["custody_record_id"])
                        if cl.get("custody_record_id")
                        else None
                    ),
                    accepts_additional_signatures=cl.get(
                        "accepts_additional_signatures", "false"
                    ),
                )
            )

        for sig in payload["closure_signatures"]:
            self.db.add(
                CaseClosureSignature(
                    id=uuid.UUID(sig["id"]),
                    closure_id=uuid.UUID(sig["closure_id"]),
                    user_id=uuid.UUID(sig["user_id"]),
                    system_signature=sig["system_signature"],
                    signed_at=datetime.fromisoformat(
                        sig["signed_at"].replace("Z", "+00:00")
                    ).replace(tzinfo=None),
                )
            )

        self.db.flush()

        import_meta = payload["package"].get("origin") or {}
        import_details: dict[str, Any] = {
            "imported_at": datetime.now(timezone.utc).isoformat(),
            "source_case_id": case_data["id"],
            "source_protocol": case_data["protocol_number"],
            "source_origin": import_meta,
            "package_sha256": payload["package"].get("package_sha256"),
            "records_imported": len(payload["custody_records"]),
            "evidences_imported": len(payload["evidences"]),
            # Chaves que conferem os elos trazidos; este elo e assinado pela chave local,
            # e e dele que a verificacao tira as chaves de origem.
            "origin_keys": [
                {"fingerprint": k["fingerprint"], "public_key_pem": k["public_key_pem"], "label": k["label"], "role": k["role"]}
                for k in self._package_keys(payload)
                if k["fingerprint"] != self.signing.fingerprint
            ],
            "unverified_record_ids": [str(x) for x in report["signatures"].get("origin_key_missing") or []],
        }
        CustodyService(self.db).create_record(
            record_type="case_imported",
            case_id=case_id,
            user_id=current_user.id,
            details=import_details,
        )

        self.db.commit()

        chain = CustodyService(self.db).verify_chain(case_id)
        return {
            "case_id": str(case_id),
            "protocol_number": case_data["protocol_number"],
            "chain_valid": chain.get("valid"),
            "records_imported": len(payload["custody_records"]),
            "evidences_imported": len(payload["evidences"]),
            "signatures": {
                "by_key": report["signatures"].get("by_key"),
                "origin_key_missing": len(report["signatures"].get("origin_key_missing") or []),
            },
        }

    def recover_origin_keys(self, case_id: uuid.UUID, zip_path: Path, admin: User) -> dict[str, Any]:
        """Administrador informa o VCP original; as chaves dele entram num elo proprio.

        O pacote so e aceito se o package_sha256 recalculado bater com o declarado e
        com o de um elo case_imported deste caso. Cada chave so entra se conferir pelo
        menos um elo trazido na importacao.
        """
        from services.custody_keyring import keyring_for_case
        from services.custody_signing_service import verify_with_public_key

        if getattr(admin, "role", None) != "admin":
            raise HTTPException(status_code=403, detail="Somente administrador informa o VCP original")
        case = self.db.query(Case).filter(Case.id == case_id).first()
        if case is None:
            raise HTTPException(status_code=404, detail="Caso nao encontrado")
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                payload = self._load_from_zipfile(zf, zip_path)
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=422, detail="Arquivo enviado nao e um pacote VCP") from exc

        package = payload["package"]
        if not self._package_sha256_ok(package):
            raise HTTPException(
                status_code=422,
                detail="package.json do pacote nao confere com o package_sha256 declarado",
            )
        ring = keyring_for_case(self.db, case_id, self.signing)
        imports = [
            r
            for r in ring.records
            if r.record_type == "case_imported"
            and self.signing.verify_local(r.record_hash, r.system_signature)
        ]
        match = next(
            (r for r in imports if (r.details or {}).get("package_sha256") == package["package_sha256"]),
            None,
        )
        if match is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Este pacote nao e o que foi importado neste caso (package_sha256 diferente).",
                    "package_sha256": package["package_sha256"],
                    "imported_package_sha256": [(r.details or {}).get("package_sha256") for r in imports],
                },
            )

        imported_records = [
            r for r in ring.records if int(r.chain_sequence or 0) < int(match.chain_sequence or 0) and r.system_signature
        ]
        known = {k.fingerprint for k in ring.origin_keys} | {ring.local_fingerprint}
        accepted: list[dict[str, Any]] = []
        for key in self._package_keys(payload):
            if key["fingerprint"] in known:
                continue
            verified = sum(
                1
                for r in imported_records
                if verify_with_public_key(key["public_key"], r.record_hash, r.system_signature)
            )
            if verified:
                accepted.append(
                    {
                        "fingerprint": key["fingerprint"],
                        "public_key_pem": key["public_key_pem"],
                        "label": key["label"],
                        "role": key["role"],
                        "records_verified": verified,
                    }
                )
        if not accepted:
            raise HTTPException(
                status_code=422,
                detail="Nenhuma chave nova deste pacote confere os elos importados deste caso.",
            )

        record = CustodyService(self.db).create_record(
            record_type="origin_keys_recovered",
            case_id=case_id,
            user_id=admin.id,
            details={
                "package_sha256": package["package_sha256"],
                "case_imported_record_id": str(match.id),
                "origin_keys": accepted,
                "note": "Chaves recuperadas do VCP original informado pelo administrador; origem nao confirmada.",
            },
        )
        summary = keyring_for_case(self.db, case_id, self.signing).summarize()
        return {
            "record_id": str(record.id),
            "keys_added": [
                {"fingerprint": k["fingerprint"], "records_verified": k["records_verified"]} for k in accepted
            ],
            "signatures": summary,
        }

    def _sync_analysis_jobs_for_import(self, payload: dict) -> None:
        """Insere jobs do VCP e stubs da cadeia; reutiliza linhas ja existentes."""
        seen: set[uuid.UUID] = set()

        def _remember(job_id: uuid.UUID) -> bool:
            if job_id in seen:
                return True
            seen.add(job_id)
            return False

        def _exists(job_id: uuid.UUID) -> bool:
            return (
                self.db.query(AnalysisJob).filter(AnalysisJob.id == job_id).first()
                is not None
            )

        for job in payload.get("analysis_jobs") or []:
            job_id = uuid.UUID(str(job["id"]))
            if _remember(job_id) or _exists(job_id):
                continue
            created = job.get("created_at")
            self.db.add(
                AnalysisJob(
                    id=job_id,
                    evidence_id=uuid.UUID(str(job["evidence_id"])),
                    technique=str(job.get("technique") or "vcp_import")[:50],
                    status=str(job.get("status") or "purged"),
                    parameters=job.get("parameters") or {},
                    result_path=job.get("result_path"),
                    result_sha256=job.get("result_sha256"),
                    artifact_sha256=job.get("artifact_sha256"),
                    runtime_manifest=job.get("runtime_manifest") or {},
                    determinism_profile=job.get("determinism_profile"),
                    created_by=uuid.UUID(str(job["created_by"])),
                    created_at=(
                        datetime.fromisoformat(created.replace("Z", "+00:00")).replace(
                            tzinfo=None
                        )
                        if created
                        else datetime.now(timezone.utc).replace(tzinfo=None)
                    ),
                )
            )

        for rec in payload.get("custody_records") or []:
            raw_job = rec.get("job_id")
            if not raw_job:
                continue
            job_id = uuid.UUID(str(raw_job))
            if _remember(job_id) or _exists(job_id):
                continue
            raw_ev = rec.get("evidence_id")
            if not raw_ev:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "message": (
                            f"Registro de custodia {rec.get('id')} referencia job "
                            f"{job_id} sem evidence_id — pacote incompleto"
                        ),
                    },
                )
            details = rec.get("details") or {}
            technique = details.get("technique") or details.get("operation") or "vcp_import"
            if not isinstance(technique, str) or not technique.strip():
                technique = "vcp_import"
            self.db.add(
                AnalysisJob(
                    id=job_id,
                    evidence_id=uuid.UUID(str(raw_ev)),
                    technique=technique[:50],
                    status="purged",
                    parameters={"imported_vcp_stub": True},
                    created_by=uuid.UUID(str(rec["user_id"])),
                )
            )

        self.db.flush()

    def _ensure_stub_evidences(
        self, payload: dict, case_id: uuid.UUID, case_data: dict
    ) -> None:
        """Evidencias referenciadas na cadeia mas ausentes de evidences.json (ex.: soft-deleted)."""
        known = {str(e["id"]) for e in payload.get("evidences") or []}
        created_by = uuid.UUID(str(case_data["created_by"]))
        deletions = _deletion_by_evidence_id(payload.get("custody_records"))
        placeholder_sha = "0" * 64

        for rec in payload.get("custody_records") or []:
            raw_ev = rec.get("evidence_id")
            if not raw_ev:
                continue
            key = str(raw_ev)
            if key in known:
                continue
            ev_uuid = uuid.UUID(key)
            if self.db.query(Evidence).filter(Evidence.id == ev_uuid).first():
                known.add(key)
                continue

            details = rec.get("details") or {}
            name = (
                details.get("original_filename")
                or details.get("filename")
                or f"imported_{key[:8]}.bin"
            )
            sha = rec.get("sha256_output") or rec.get("sha256_input") or placeholder_sha
            if len(sha) != 64:
                sha = placeholder_sha
            ftype = details.get("file_type") or details.get("media") or "imagem"
            if ftype not in ("imagem", "audio", "video", "pdf"):
                ftype = "imagem"

            deletion = deletions.get(key)
            self.db.add(
                Evidence(
                    id=ev_uuid,
                    case_id=case_id,
                    filename=str(name)[:255],
                    original_filename=str(name)[:255],
                    file_path="",
                    file_size=0,
                    file_type=ftype,
                    mime_type=details.get("mime_type"),
                    sha256=sha,
                    extra_metadata={
                        "imported_vcp_stub": True,
                        "purged_with_case": deletion is None,
                    },
                    uploaded_by=uuid.UUID(str(rec.get("user_id", created_by))),
                    created_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    deleted_at=_naive_utc(deletion.get("deleted_at")) if deletion else None,
                    deleted_by=(
                        uuid.UUID(str(deletion["deleted_by"]))
                        if deletion and deletion.get("deleted_by")
                        else None
                    ),
                )
            )
            known.add(key)

        self.db.flush()

    def _collect_users_for_import(self, payload: dict) -> list[dict]:
        """Garante stubs para todos os user_id referenciados no pacote."""
        by_id: dict[str, dict] = {str(u["id"]): dict(u) for u in payload.get("users") or []}

        def ensure(uid: str | None, fallback_username: str) -> None:
            if not uid:
                return
            key = str(uid)
            if key not in by_id:
                by_id[key] = {
                    "id": key,
                    "username": fallback_username,
                    "email": f"{fallback_username}@imported.local",
                    "role": "perito",
                }

        case_data = payload.get("case") or {}
        ensure(case_data.get("created_by"), "imported_creator")
        ensure(case_data.get("assigned_to"), "imported_assignee")
        for rec in payload.get("custody_records") or []:
            ensure(rec.get("user_id"), f"imported_user_{str(rec.get('user_id', ''))[:8]}")
        for cl in payload.get("closures") or []:
            ensure(cl.get("signed_by"), f"imported_signer_{str(cl.get('signed_by', ''))[:8]}")
        for sig in payload.get("closure_signatures") or []:
            ensure(sig.get("user_id"), f"imported_sig_{str(sig.get('user_id', ''))[:8]}")
        for ev in payload.get("evidences") or []:
            ensure(ev.get("uploaded_by"), f"imported_uploader_{str(ev.get('uploaded_by', ''))[:8]}")
            ensure(ev.get("deleted_by"), f"imported_deleter_{str(ev.get('deleted_by', ''))[:8]}")
        for job in payload.get("analysis_jobs") or []:
            ensure(job.get("created_by"), f"imported_job_{str(job.get('created_by', ''))[:8]}")

        return list(by_id.values())

    def _ensure_stub_users(self, users: list[dict]) -> None:
        for u in users:
            uid = uuid.UUID(u["id"])
            existing = self.db.query(User).filter(User.id == uid).first()
            if existing:
                continue
            username = u["username"]
            if self.db.query(User).filter(User.username == username).first():
                username = f"{username}_imported_{str(uid)[:8]}"
            email = u.get("email") or f"{username}@imported.local"
            if self.db.query(User).filter(User.email == email).first():
                email = f"{username}+{str(uid)[:8]}@imported.local"
            self.db.add(
                User(
                    id=uid,
                    username=username,
                    email=email,
                    hashed_password="!",
                    role=u.get("role") or "perito",
                    is_active=False,
                    password_set=False,
                )
            )
        self.db.flush()
