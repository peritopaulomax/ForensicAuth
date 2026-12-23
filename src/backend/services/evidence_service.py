"""Evidence upload service — handles file storage, SHA-256 hashing, and metadata."""

import hashlib
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Dict

from sqlalchemy.orm import Session

from app.config import get_settings
from models.case import Case
from models.evidence import Evidence
from services.case_access import assert_case_not_closed
from services.custody_service import CustodyService
from services.audio_evidence_metadata import AUDIO_TECHNICAL_KEY, probe_audio_for_upload
from services.evidence_classification import (
    EVIDENCE_LABEL_MAX_LEN,
    evidence_item_label,
    evidence_label_prefix,
    evidence_label_prefix_from_metadata,
    is_derived,
    is_reference,
    reference_technique,
)

# Supported MIME type → evidence_type mapping
MIME_TYPE_MAP = {
    "image/jpeg": "imagem",
    "image/png": "imagem",
    "image/tiff": "imagem",
    "image/bmp": "imagem",
    "image/webp": "imagem",
    "image/heic": "imagem",
    "image/heif": "imagem",
    "image/jp2": "imagem",
    "image/jpx": "imagem",
    "image/jpeg2000": "imagem",
    "audio/mpeg": "audio",
    "audio/mp3": "audio",
    "audio/wav": "audio",
    "audio/x-wav": "audio",
    "audio/ogg": "audio",
    "audio/opus": "audio",
    "audio/mp4": "audio",
    "audio/m4a": "audio",
    "audio/x-m4a": "audio",
    "audio/aac": "audio",
    "video/mp4": "video",
    "video/avi": "video",
    "video/x-msvideo": "video",
    "video/mpeg": "video",
    "video/mp2t": "video",
    "video/MP2T": "video",
    "application/pdf": "pdf",
    "application/zip": "documento",
    "application/x-zip-compressed": "documento",
    "application/xml": "documento",
    "text/xml": "documento",
    "application/json": "documento",
    "text/json": "documento",
}

# Todo formato que o inspetor hexadecimal le precisa constar aqui (test_evidence.py confere).
AUDIO_EXTENSIONS = frozenset(
    ".mp3 .wav .wave .bwf .rf64 .ogg .opus .oga .m4a .aac .adts .flac .amr .awb .wma .mka .rmi".split()
)
EXTENSIONS_BY_TYPE = {
    "imagem": frozenset(
        (
            ".jpg .jpeg .png .gif .tiff .tif .bmp .webp .heic .heif .hif .ani .cdr .jb2 .jbig2 "
            ".jp2 .jpx .j2k .jpf .j2c .jpc .jpm .dng .nef .cr2 .arw .gpr"
        ).split()
    ),
    "video": frozenset(
        (
            ".mp4 .m4v .mov .3gp .3g2 .avi .divx .mpeg .mpg .ts .mts .m2ts .m2t .tod "
            ".mkv .mks .webm .wmv .asf"
        ).split()
    ),
    "pdf": frozenset({".pdf"}),
    "documento": frozenset(
        (
            ".zip .docx .docm .dotx .xlsx .xlsm .pptx .pptm .vsdx .odt .ods .odp .epub .apk .jar .kmz "
            ".xml .xmp .plist .kml .gpx .xsd .xsl .rss .json .geojson"
        ).split()
    ),
}

# Compatibilidade com testes e chamadas antigas. O limite efetivo vem de Settings.
MAX_FILE_SIZE = 5 * 1024 * 1024 * 1024


def max_evidence_bytes() -> int:
    return int(get_settings().MAX_EVIDENCE_BYTES)


class EvidenceUploadError(Exception):
    """Raised when evidence upload fails validation or storage."""

    pass


class EvidenceService:
    """Service for uploading and managing evidence files."""

    def __init__(self, db: Session):
        self.db = db
        self.settings = get_settings()

    def _compute_sha256(self, file_obj: BinaryIO) -> str:
        """Compute SHA-256 hash of a file-like object."""
        file_obj.seek(0)
        sha256 = hashlib.sha256()
        for chunk in iter(lambda: file_obj.read(8192), b""):
            sha256.update(chunk)
        file_obj.seek(0)
        return sha256.hexdigest()

    def _infer_file_type(self, mime_type: str | None, filename: str) -> str:
        """Infer evidence type from MIME type or filename extension."""
        ext = Path(filename).suffix.lower()
        # Extensao de audio vence MIME ambiguo (browsers mandam video/mp4 para .m4a).
        if ext in AUDIO_EXTENSIONS:
            return "audio"
        if mime_type:
            mapped = MIME_TYPE_MAP.get(mime_type.lower())
            if mapped:
                return mapped
        # Extension when MIME is missing or unmapped.
        for file_type, extensions in EXTENSIONS_BY_TYPE.items():
            if ext in extensions:
                return file_type
        raise EvidenceUploadError(f"Tipo de arquivo nao suportado: {ext or mime_type}")

    @staticmethod
    def _duplicate_role_label(evidence: Evidence) -> str:
        if is_derived(evidence):
            return "derivado"
        if is_reference(evidence):
            tech = reference_technique(evidence) or "referencia"
            return f"referencia ({tech})"
        return "evidencia"

    def _raise_if_active_duplicate(self, case_id: uuid.UUID, sha256: str) -> None:
        existing = (
            self.db.query(Evidence)
            .filter(
                Evidence.case_id == case_id,
                Evidence.sha256 == sha256,
                Evidence.deleted_at.is_(None),
            )
            .first()
        )
        if not existing:
            return
        role = self._duplicate_role_label(existing)
        raise EvidenceUploadError(
            f"Arquivo identico ja consta neste caso como {role}: {existing.original_filename}."
        )

    def _lock_case_row(self, case_id: uuid.UUID) -> Case | None:
        return (
            self.db.query(Case)
            .filter(Case.id == case_id)
            .with_for_update()
            .first()
        )

    @staticmethod
    def _normalize_evidence_label(label: str | None) -> str:
        return (label or "").strip()

    def _used_evidence_labels(
        self,
        case_id: uuid.UUID,
        exclude_id: uuid.UUID | None = None,
    ) -> set[str]:
        rows = self.db.query(Evidence).filter(Evidence.case_id == case_id).all()
        used: set[str] = set()
        for ev in rows:
            if exclude_id is not None and ev.id == exclude_id:
                continue
            current = evidence_item_label(ev)
            if current:
                used.add(current.casefold())
        return used

    def _next_evidence_label(self, case_id: uuid.UUID, prefix: str) -> str:
        used = self._used_evidence_labels(case_id)
        index = 1
        while True:
            candidate = f"{prefix}{index}"
            if candidate.casefold() not in used:
                return candidate
            index += 1

    def _resolve_upload_evidence_label(
        self,
        case_id: uuid.UUID,
        extra_metadata: Dict[str, Any],
        requested: str | None,
    ) -> str:
        explicit = self._normalize_evidence_label(requested) or self._normalize_evidence_label(
            extra_metadata.get("evidence_label") if extra_metadata else None
        )
        if explicit:
            if len(explicit) > EVIDENCE_LABEL_MAX_LEN:
                raise EvidenceUploadError(
                    f"Rotulo da evidencia excede {EVIDENCE_LABEL_MAX_LEN} caracteres"
                )
            if explicit.casefold() in self._used_evidence_labels(case_id):
                raise EvidenceUploadError(
                    f"Rotulo da evidencia ja usado neste caso: {explicit}"
                )
            return explicit
        prefix = evidence_label_prefix_from_metadata(extra_metadata)
        return self._next_evidence_label(case_id, prefix)

    def upload_evidence(
        self,
        case_id: uuid.UUID,
        filename: str,
        mime_type: str | None,
        file_obj: BinaryIO,
        uploaded_by: uuid.UUID,
        extra_metadata: Dict[str, Any] | None = None,
        evidence_label: str | None = None,
    ) -> Evidence:
        """Upload a new evidence file.

        Args:
            case_id: UUID of the case this evidence belongs to.
            filename: Original filename.
            mime_type: MIME type of the file (optional).
            file_obj: File-like object (must be seekable).
            uploaded_by: UUID of the uploading user.

        Returns:
            The created Evidence record.
        """
        case = self.db.query(Case).filter(Case.id == case_id).first()
        if case:
            assert_case_not_closed(case)

        self._lock_case_row(case_id)

        file_obj.seek(0, 2)  # Seek to end
        file_size = file_obj.tell()
        file_obj.seek(0)

        if file_size == 0:
            raise EvidenceUploadError("Arquivo vazio nao permitido")
        limit = max_evidence_bytes()
        if file_size > limit:
            raise EvidenceUploadError(
                f"Arquivo excede o tamanho maximo de {limit // (1024 * 1024)} MB"
            )
        upload_dir = Path(self.settings.UPLOAD_DIR)
        upload_dir.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(upload_dir).free
        margin = int(self.settings.UPLOAD_DISK_MARGIN_BYTES)
        if free < file_size + margin:
            raise EvidenceUploadError(
                "Espaco em disco insuficiente para gravar a evidencia"
            )

        file_type = self._infer_file_type(mime_type, filename)

        sha256 = self._compute_sha256(file_obj)

        self._raise_if_active_duplicate(case_id, sha256)

        upload_metadata = dict(extra_metadata or {})
        assigned_label = self._resolve_upload_evidence_label(
            case_id, upload_metadata, evidence_label
        )
        upload_metadata["evidence_label"] = assigned_label

        evidence_id = uuid.uuid4()
        ext = Path(filename).suffix
        stored_filename = f"{evidence_id}{ext}"
        file_path = upload_dir / stored_filename

        file_obj.seek(0)
        with open(file_path, "wb") as dest:
            shutil.copyfileobj(file_obj, dest)

        if file_type == "audio":
            try:
                audio_technical = probe_audio_for_upload(str(file_path))
                if audio_technical:
                    upload_metadata[AUDIO_TECHNICAL_KEY] = audio_technical
            except Exception:
                pass

        evidence = Evidence(
            id=evidence_id,
            case_id=case_id,
            filename=stored_filename,
            original_filename=filename,
            file_path=str(file_path),
            file_size=file_size,
            file_type=file_type,
            mime_type=mime_type,
            sha256=sha256,
            extra_metadata=upload_metadata,
            uploaded_by=uploaded_by,
        )
        self.db.add(evidence)
        self.db.commit()
        self.db.refresh(evidence)

        from services.peritus_va_materializer import mark_peritus_binding_modified

        case_row = self.db.query(Case).filter(Case.id == case_id).first()
        if case_row and getattr(case_row, "storage_mode", "va") == "peritus":
            mark_peritus_binding_modified(self.settings, case_id)

        custody = CustodyService(self.db)
        custody.create_record(
            record_type="evidence_upload",
            case_id=case_id,
            evidence_id=evidence.id,
            user_id=uploaded_by,
            sha256_input=sha256,
            sha256_output=sha256,
            details={
                "provenance_schema_version": "1",
                "original_filename": filename,
                "file_type": file_type,
                "file_size": file_size,
                "mime_type": mime_type,
                "sha256": sha256,
                "evidence_id": str(evidence.id),
                **upload_metadata,
            },
        )

        return evidence

    def delete_evidence(
        self,
        evidence_id: uuid.UUID,
        deleted_by: uuid.UUID,
        deletion_reason: str | None = None,
        related: Dict[str, Any] | None = None,
    ) -> None:
        """Soft-delete evidence after logging to custody chain and removing the file."""
        evidence = (
            self.db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.deleted_at.is_(None))
            .first()
        )
        if not evidence:
            raise EvidenceUploadError("Evidencia nao encontrada")

        details: Dict[str, Any] = {
            "provenance_schema_version": "1",
            "evidence_id": str(evidence.id),
            "original_filename": evidence.original_filename,
            "file_type": evidence.file_type,
            "file_size": evidence.file_size,
            "sha256": evidence.sha256,
            "file_path": evidence.file_path,
            "deletion_reason": deletion_reason or "user_request",
        }
        if related:
            details.update(related)

        custody = CustodyService(self.db)
        custody.create_record(
            record_type="evidence_deleted",
            case_id=evidence.case_id,
            evidence_id=evidence.id,
            user_id=deleted_by,
            sha256_input=evidence.sha256,
            details=details,
        )

        file_path = Path(evidence.file_path)
        if file_path.exists():
            file_path.unlink()

        evidence.deleted_at = datetime.now(timezone.utc).replace(tzinfo=None)
        evidence.deleted_by = deleted_by
        self.db.commit()

    def delete_evidence_batch(
        self,
        case_id: uuid.UUID,
        evidence_ids: list[uuid.UUID],
        deleted_by: uuid.UUID,
        include_dependent_derivatives: bool = False,
    ) -> Dict[str, Any]:
        """Exclui alvos e, opcionalmente, derivados exclusivamente dependentes.

        Commit por item: uma falha isolada nao desfaz os elos de custodia ja gravados.
        Dependentes saem antes dos alvos, para que o elo do alvo liste o que caiu com ele.
        """
        from services.evidence_dependents import EvidenceDependentsResolver

        resolver = EvidenceDependentsResolver(self.db)
        plan = resolver.deletion_plan(case_id, evidence_ids, include_dependent_derivatives)
        cascade_ids = plan["cascade_ids"]
        parent_by_dependent = {
            dependent["evidence_id"]: [
                parent["evidence_id"] for parent in dependent["parents"] if parent["in_scope"]
            ]
            for dependent in plan["dependents"]
        }

        deleted: list[str] = []
        dependents_deleted: list[str] = []
        failed: list[Dict[str, str]] = []

        for dependent_id in cascade_ids:
            try:
                self.delete_evidence(
                    uuid.UUID(dependent_id),
                    deleted_by=deleted_by,
                    deletion_reason="parent_deleted",
                    related={"parent_evidence_ids": parent_by_dependent.get(dependent_id, [])},
                )
                dependents_deleted.append(dependent_id)
            except EvidenceUploadError as exc:
                failed.append({"evidence_id": dependent_id, "detail": str(exc)})
            except Exception as exc:  # falha inesperada: descarta o item e segue o lote
                self.db.rollback()
                failed.append({"evidence_id": dependent_id, "detail": str(exc)})

        related_targets: Dict[str, Any] = {}
        if dependents_deleted:
            related_targets["dependent_derivatives_deleted"] = dependents_deleted

        for evidence_id in evidence_ids:
            try:
                self.delete_evidence(
                    evidence_id,
                    deleted_by=deleted_by,
                    deletion_reason="user_request",
                    related=related_targets or None,
                )
                deleted.append(str(evidence_id))
            except EvidenceUploadError as exc:
                failed.append({"evidence_id": str(evidence_id), "detail": str(exc)})
            except Exception as exc:  # falha inesperada: descarta o item e segue o lote
                self.db.rollback()
                failed.append({"evidence_id": str(evidence_id), "detail": str(exc)})

        return {
            "deleted": deleted,
            "dependents_deleted": dependents_deleted,
            "retained_dependents": plan["retained_dependents"],
            "failed": failed,
        }

    def update_questioned_group_label(
        self,
        evidence_id: uuid.UUID,
        group_label: str,
        user_id: uuid.UUID,
    ) -> Evidence:
        """Update questioned_group_label and register custody event."""
        from services.evidence_classification import is_case_evidence, questioned_group_label

        rotulo = (group_label or "").strip()
        if not rotulo:
            raise EvidenceUploadError("Informe o rotulo do grupo de questionados")
        if len(rotulo) > 120:
            raise EvidenceUploadError("Rotulo excede 120 caracteres")

        evidence = (
            self.db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.deleted_at.is_(None))
            .first()
        )
        if not evidence:
            raise EvidenceUploadError("Evidencia nao encontrada")
        if not is_case_evidence(evidence):
            raise EvidenceUploadError(
                "Rotulo de questionados so se aplica a evidencias do caso (nao referencias/derivados)"
            )

        old_label = questioned_group_label(evidence)
        if old_label == rotulo:
            return evidence

        meta = dict(evidence.extra_metadata or {})
        meta["questioned_group_label"] = rotulo
        evidence.extra_metadata = meta
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(evidence, "extra_metadata")
        self.db.flush()

        custody = CustodyService(self.db)
        custody.create_record(
            record_type="evidence_group_label_changed",
            case_id=evidence.case_id,
            evidence_id=evidence.id,
            user_id=user_id,
            sha256_input=evidence.sha256,
            sha256_output=evidence.sha256,
            details={
                "provenance_schema_version": "1",
                "evidence_id": str(evidence.id),
                "original_filename": evidence.original_filename,
                "old_group_label": old_label,
                "new_group_label": rotulo,
                "label_kind": "questioned",
            },
        )
        self.db.commit()
        self.db.refresh(evidence)
        return evidence

    def update_reference_group_label(
        self,
        evidence_id: uuid.UUID,
        group_label: str,
        user_id: uuid.UUID,
    ) -> Evidence:
        """Update reference_group_label for a global reference (custody-tracked)."""
        from services.evidence_classification import (
            is_global_reference,
            reference_group_label,
        )

        rotulo = (group_label or "").strip()
        if not rotulo:
            raise EvidenceUploadError("Informe o rotulo do grupo de referencias")
        if len(rotulo) > 120:
            raise EvidenceUploadError("Rotulo excede 120 caracteres")

        evidence = (
            self.db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.deleted_at.is_(None))
            .first()
        )
        if not evidence:
            raise EvidenceUploadError("Evidencia nao encontrada")
        if not is_global_reference(evidence):
            raise EvidenceUploadError(
                "Rotulo de referencia so se aplica a referencias globais"
            )

        old_label = reference_group_label(evidence)
        if old_label == rotulo:
            return evidence

        meta = dict(evidence.extra_metadata or {})
        meta["reference_group_label"] = rotulo
        evidence.extra_metadata = meta
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(evidence, "extra_metadata")
        self.db.flush()

        custody = CustodyService(self.db)
        custody.create_record(
            record_type="evidence_group_label_changed",
            case_id=evidence.case_id,
            evidence_id=evidence.id,
            user_id=user_id,
            sha256_input=evidence.sha256,
            sha256_output=evidence.sha256,
            details={
                "provenance_schema_version": "1",
                "evidence_id": str(evidence.id),
                "original_filename": evidence.original_filename,
                "old_group_label": old_label,
                "new_group_label": rotulo,
                "label_kind": "global_reference",
                "reference_type": meta.get("reference_type"),
            },
        )
        self.db.commit()
        self.db.refresh(evidence)
        return evidence

    def update_group_label(
        self,
        evidence_id: uuid.UUID,
        group_label: str,
        user_id: uuid.UUID,
    ) -> Evidence:
        """Dispatch label update to questioned or global-reference path."""
        from services.evidence_classification import is_case_evidence, is_global_reference

        evidence = (
            self.db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.deleted_at.is_(None))
            .first()
        )
        if not evidence:
            raise EvidenceUploadError("Evidencia nao encontrada")
        if is_case_evidence(evidence):
            return self.update_questioned_group_label(
                evidence_id=evidence_id,
                group_label=group_label,
                user_id=user_id,
            )
        if is_global_reference(evidence):
            return self.update_reference_group_label(
                evidence_id=evidence_id,
                group_label=group_label,
                user_id=user_id,
            )
        raise EvidenceUploadError(
            "Rotulo so se aplica a questionados do caso ou referencias globais"
        )

    def update_evidence_label(
        self,
        evidence_id: uuid.UUID,
        evidence_label: str,
        user_id: uuid.UUID,
    ) -> Evidence:
        """Update the short exam label of a questioned item or reference."""
        rotulo = self._normalize_evidence_label(evidence_label)
        if not rotulo:
            raise EvidenceUploadError("Informe o rotulo da evidencia")
        if len(rotulo) > EVIDENCE_LABEL_MAX_LEN:
            raise EvidenceUploadError(
                f"Rotulo da evidencia excede {EVIDENCE_LABEL_MAX_LEN} caracteres"
            )

        evidence = (
            self.db.query(Evidence)
            .filter(Evidence.id == evidence_id, Evidence.deleted_at.is_(None))
            .first()
        )
        if not evidence:
            raise EvidenceUploadError("Evidencia nao encontrada")
        if is_derived(evidence):
            raise EvidenceUploadError(
                "Rotulo da evidencia so se aplica a questionados e referencias"
            )

        case = self.db.query(Case).filter(Case.id == evidence.case_id).first()
        if case:
            assert_case_not_closed(case)
        self._lock_case_row(evidence.case_id)

        old_label = evidence_item_label(evidence)
        if old_label == rotulo:
            return evidence
        if rotulo.casefold() in self._used_evidence_labels(
            evidence.case_id, exclude_id=evidence.id
        ):
            raise EvidenceUploadError(
                f"Rotulo da evidencia ja usado neste caso: {rotulo}"
            )

        meta = dict(evidence.extra_metadata or {})
        meta["evidence_label"] = rotulo
        evidence.extra_metadata = meta
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(evidence, "extra_metadata")
        self.db.flush()

        custody = CustodyService(self.db)
        custody.create_record(
            record_type="evidence_label_changed",
            case_id=evidence.case_id,
            evidence_id=evidence.id,
            user_id=user_id,
            sha256_input=evidence.sha256,
            sha256_output=evidence.sha256,
            details={
                "provenance_schema_version": "1",
                "evidence_id": str(evidence.id),
                "original_filename": evidence.original_filename,
                "old_evidence_label": old_label,
                "new_evidence_label": rotulo,
                "label_kind": "reference" if is_reference(evidence) else "questioned",
            },
        )
        self.db.commit()
        self.db.refresh(evidence)
        return evidence

    def assign_missing_evidence_labels(
        self,
        case_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> list[Evidence]:
        """Assign Qn/Rn to active questioned items and references that still have no label."""
        case = self.db.query(Case).filter(Case.id == case_id).first()
        if case:
            assert_case_not_closed(case)
        self._lock_case_row(case_id)

        rows = (
            self.db.query(Evidence)
            .filter(Evidence.case_id == case_id, Evidence.deleted_at.is_(None))
            .order_by(Evidence.created_at.asc())
            .all()
        )
        updated: list[Evidence] = []
        for evidence in rows:
            if is_derived(evidence):
                continue
            if evidence_item_label(evidence):
                continue
            prefix = evidence_label_prefix(evidence)
            rotulo = self._next_evidence_label(case_id, prefix)
            meta = dict(evidence.extra_metadata or {})
            meta["evidence_label"] = rotulo
            evidence.extra_metadata = meta
            from sqlalchemy.orm.attributes import flag_modified

            flag_modified(evidence, "extra_metadata")
            self.db.flush()
            custody = CustodyService(self.db)
            custody.create_record(
                record_type="evidence_label_changed",
                case_id=evidence.case_id,
                evidence_id=evidence.id,
                user_id=user_id,
                sha256_input=evidence.sha256,
                sha256_output=evidence.sha256,
                details={
                    "provenance_schema_version": "1",
                    "evidence_id": str(evidence.id),
                    "original_filename": evidence.original_filename,
                    "old_evidence_label": "",
                    "new_evidence_label": rotulo,
                    "label_kind": "reference" if is_reference(evidence) else "questioned",
                    "assigned_automatically": True,
                },
            )
            updated.append(evidence)

        if updated:
            self.db.commit()
            for evidence in updated:
                self.db.refresh(evidence)
        return updated
