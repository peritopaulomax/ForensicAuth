"""Restaurar caso excluido: desfaz a exclusao e acrescenta o elo ``case_restored``.

A exclusao preserva linhas e cadeia; so os arquivos saem do disco. O pacote VCP
serve apenas como fonte dos binarios: cada arquivo precisa bater com o SHA-256
ja registrado aqui. Nenhum elo existente e alterado.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from models.analysis_job import AnalysisJob
from models.case import Case
from models.custody_record import CustodyRecord
from models.evidence import Evidence
from models.user import User
from services.case_access import assert_can_restore_case
from services.custody_service import CustodyService

_STATUS_RECORDS = {"case_closed": "fechado", "case_reopened": "aberto"}


def _conflict(message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"message": message, **extra})


def _unprocessable(message: str, **extra: Any) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={"message": message, **extra}
    )


class CaseRestoreService:
    def __init__(self, db: Session, settings: Settings | None = None):
        self.db = db
        self.settings = settings or get_settings()
        self.custody = CustodyService(db)

    def restore_case(self, case_id: uuid.UUID, zip_path: Path, user: User) -> dict[str, Any]:
        # Trava a linha ate o commit: duas restauracoes simultaneas nao escrevem
        # arquivos nem acrescentam dois elos case_restored.
        self.db.flush()
        case = (
            self.db.query(Case)
            .filter(Case.id == case_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if case is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Caso nao encontrado")
        if case.deleted_at is None:
            raise _conflict("Este caso nao esta excluido; nada a restaurar.", case_id=str(case_id))
        assert_can_restore_case(case, user)
        if getattr(case, "storage_mode", "va") == "peritus":
            raise _conflict(
                "Casos Peritus nao podem ser restaurados por pacote VCP.", case_id=str(case_id)
            )

        chain = self.custody.verify_chain(case_id)
        if not chain["valid"]:
            raise _conflict(
                "Cadeia de custodia deste caso nao verifica; restauracao bloqueada.",
                case_id=str(case_id),
                chain=chain,
            )

        records = (
            self.db.query(CustodyRecord)
            .filter(CustodyRecord.case_id == case_id)
            .order_by(CustodyRecord.chain_sequence.asc())
            .all()
        )
        deletion = next((r for r in reversed(records) if r.record_type == "case_deleted"), None)
        if deletion is None:
            raise _conflict(
                "Caso excluido sem o elo case_deleted na cadeia; restauracao bloqueada.",
                case_id=str(case_id),
            )
        deletion_details = deletion.details or {}
        original_protocol = deletion_details.get("original_protocol_number")
        if not original_protocol:
            raise _conflict("Elo case_deleted sem o protocolo original.", case_id=str(case_id))
        if (
            self.db.query(Case)
            .filter(
                Case.protocol_number == original_protocol,
                Case.deleted_at.is_(None),
                Case.id != case_id,
            )
            .first()
        ):
            raise _conflict(
                f"Ja existe um caso ativo com o protocolo {original_protocol}.",
                protocol_number=original_protocol,
            )

        restored_status = "aberto"
        for rec in records:
            if rec.chain_sequence >= deletion.chain_sequence:
                break
            restored_status = _STATUS_RECORDS.get(rec.record_type, restored_status)

        deleted_in_chain = {
            r.evidence_id for r in records if r.record_type == "evidence_deleted" and r.evidence_id
        }
        evidences = self.db.query(Evidence).filter(Evidence.case_id == case_id).all()
        to_restore = [e for e in evidences if e.id not in deleted_in_chain]
        snapshot_sha = {
            item.get("evidence_id"): item.get("sha256")
            for item in (deletion_details.get("snapshot") or {}).get("evidences", [])
        }

        written: list[Path] = []
        try:
            restored = self._restore_files(case_id, zip_path, to_restore, snapshot_sha, written)

            now = datetime.now(timezone.utc).replace(tzinfo=None)
            for ev, dest in restored:
                ev.file_path = str(dest)
                ev.deleted_at = None
                ev.deleted_by = None
                meta = dict(ev.extra_metadata or {})
                meta.pop("purged_with_case", None)
                meta["restored_with_case_at"] = now.isoformat()
                ev.extra_metadata = meta

            purged_jobs = 0
            if to_restore:
                purged_jobs = (
                    self.db.query(AnalysisJob)
                    .filter(
                        AnalysisJob.evidence_id.in_([e.id for e in to_restore]),
                        AnalysisJob.status == "purged",
                    )
                    .count()
                )

            previous_deleted_at = case.deleted_at
            previous_deleted_by = case.deleted_by
            case.deleted_at = None
            case.deleted_by = None
            case.protocol_number = original_protocol
            case.status = restored_status

            package_meta = self._package_meta(zip_path)
            self.custody.create_record(
                record_type="case_restored",
                case_id=case_id,
                user_id=user.id,
                details={
                    "provenance_schema_version": "1",
                    "action": "case_restored",
                    "restored_at": now.isoformat(),
                    "restored_by": str(user.id),
                    "case_deleted_record_id": str(deletion.id),
                    "case_deleted_record_hash": deletion.record_hash,
                    "deleted_at": previous_deleted_at.isoformat() if previous_deleted_at else None,
                    "deleted_by": str(previous_deleted_by) if previous_deleted_by else None,
                    "protocol_number": original_protocol,
                    "restored_status": restored_status,
                    "package_sha256": package_meta.get("package_sha256"),
                    "package_exported_at": package_meta.get("exported_at"),
                    "evidences_restored": [
                        {"evidence_id": str(ev.id), "sha256": ev.sha256} for ev, _ in restored
                    ],
                    "evidences_kept_deleted": sorted(str(e) for e in deleted_in_chain),
                    "analysis_results_not_restored": purged_jobs,
                },
                commit=False,
            )
            self.db.commit()
        except Exception:
            for path in written:
                path.unlink(missing_ok=True)
            raise

        after = self.custody.verify_chain(case_id)
        return {
            "case_id": str(case_id),
            "protocol_number": original_protocol,
            "status": restored_status,
            "evidences_restored": len(restored),
            "evidences_kept_deleted": len(deleted_in_chain),
            "analysis_results_not_restored": purged_jobs,
            "chain_valid": bool(after.get("valid")),
        }

    def _restore_files(
        self,
        case_id: uuid.UUID,
        zip_path: Path,
        evidences: list[Evidence],
        snapshot_sha: dict[str, str | None],
        written: list[Path],
    ) -> list[tuple[Evidence, Path]]:
        try:
            zf = zipfile.ZipFile(zip_path, "r")
        except zipfile.BadZipFile as exc:
            raise _unprocessable("Arquivo enviado nao e um pacote VCP valido.") from exc

        with zf:
            names = set(zf.namelist())
            package_case = self._read_json(zf, names, "case/case.json")
            if str(package_case.get("id")) != str(case_id):
                raise _unprocessable(
                    "Este pacote pertence a outro caso.",
                    package_case_id=package_case.get("id"),
                    case_id=str(case_id),
                )
            storage_kind = {
                str(ev.get("id")): ev.get("storage_kind", "upload")
                for ev in self._read_json(zf, names, "case/evidences.json")
            }

            problems: list[dict[str, Any]] = []
            for ev in evidences:
                expected = ev.sha256 or ""
                recorded = snapshot_sha.get(str(ev.id))
                if not expected or (recorded and recorded != expected):
                    problems.append(
                        {"evidence_id": str(ev.id), "reason": "sha256_registrado_inconsistente"}
                    )
                elif f"files/{expected}" not in names:
                    problems.append(
                        {
                            "evidence_id": str(ev.id),
                            "filename": ev.original_filename,
                            "reason": "arquivo_ausente_no_pacote",
                        }
                    )
            if problems:
                raise _unprocessable(
                    "O pacote nao contem todos os arquivos deste caso.", problems=problems
                )

            restored: list[tuple[Evidence, Path]] = []
            mismatched: list[dict[str, Any]] = []
            for ev in evidences:
                kind = storage_kind.get(str(ev.id), "upload")
                root = self.settings.DERIVATIVES_DIR if kind == "derivative" else self.settings.UPLOAD_DIR
                dest_dir = Path(root) / str(case_id)
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / Path(ev.filename).name
                tmp = dest_dir / f".restore-{uuid.uuid4().hex}"
                written.append(tmp)
                digest = hashlib.sha256()
                with zf.open(f"files/{ev.sha256}") as src, open(tmp, "wb") as out:
                    for chunk in iter(lambda: src.read(1024 * 1024), b""):
                        digest.update(chunk)
                        out.write(chunk)
                actual = digest.hexdigest()
                if actual != ev.sha256:
                    mismatched.append(
                        {
                            "evidence_id": str(ev.id),
                            "filename": ev.original_filename,
                            "expected": ev.sha256,
                            "actual": actual,
                        }
                    )
                    continue
                restored.append((ev, dest))

            if mismatched:
                raise _unprocessable(
                    "SHA-256 de arquivo do pacote nao bate com o registrado na cadeia.",
                    hash_mismatch=mismatched,
                )

        final: list[tuple[Evidence, Path]] = []
        for (ev, dest), tmp in zip(restored, written):
            os.replace(tmp, dest)
            written[written.index(tmp)] = dest
            final.append((ev, dest))
        return final

    @staticmethod
    def _read_json(zf: zipfile.ZipFile, names: set[str], name: str) -> Any:
        if name not in names:
            raise _unprocessable(f"Pacote incompleto: falta {name}")
        return json.loads(zf.read(name).decode("utf-8"))

    @staticmethod
    def _package_meta(zip_path: Path) -> dict[str, Any]:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "package.json" not in zf.namelist():
                return {}
            return json.loads(zf.read("package.json").decode("utf-8"))
