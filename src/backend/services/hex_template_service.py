"""Ciclo de template: rascunho, envio, aprovação ou devolução."""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy.orm import Session

from app.utils import utc_now
from forensics.binary_map.templates.ksy import KsyError, validate_ksy
from models.hex_panel import HexTemplate
from models.user import User


# Aprovado que saiu de uso: some das listas, mas o registro de quem aprovou e do texto continua.
RETIRED = "retired"


def _sha(source: str) -> str:
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def create_template(db: Session, user: User, name: str, source: str, license_name: str) -> HexTemplate:
    validate_ksy(source)
    row = HexTemplate(
        name=name,
        source=source,
        sha256=_sha(source),
        license=license_name or "",
        status="draft",
        author_id=user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def visible_templates(db: Session, user: User) -> list[HexTemplate]:
    rows = db.query(HexTemplate).filter(HexTemplate.status != RETIRED).order_by(HexTemplate.created_at.desc()).all()
    out = []
    for row in rows:
        if row.status == "approved" or row.author_id == user.id or user.role == "admin":
            out.append(row)
    return out


def submit_template(db: Session, row: HexTemplate, user: User) -> HexTemplate:
    if row.author_id != user.id:
        raise PermissionError("só o autor envia o template")
    if row.status not in ("draft", "returned"):
        raise ValueError("template não está em rascunho")
    row.status = "submitted"
    row.submitted_at = utc_now()
    db.commit()
    db.refresh(row)
    return row


def approve_template(db: Session, row: HexTemplate, user: User) -> HexTemplate:
    if user.role != "admin":
        raise PermissionError("só o administrador aprova")
    if row.status != "submitted":
        raise ValueError("template não foi enviado")
    row.status = "approved"
    row.reviewed_by = user.id
    row.reviewed_at = utc_now()
    row.review_note = None
    db.commit()
    db.refresh(row)
    return row


def return_template(db: Session, row: HexTemplate, user: User, reason: str) -> HexTemplate:
    if user.role != "admin":
        raise PermissionError("só o administrador devolve")
    if not reason.strip():
        raise ValueError("motivo obrigatório")
    row.status = "returned"
    row.reviewed_by = user.id
    row.reviewed_at = utc_now()
    row.review_note = reason.strip()
    db.commit()
    db.refresh(row)
    return row


def update_draft(db: Session, row: HexTemplate, user: User, name: str, source: str) -> HexTemplate:
    """Rascunho, devolvido ou enviado muda no lugar e volta a rascunho. Aprovado não muda."""
    if row.author_id != user.id:
        raise PermissionError("só o autor altera")
    if row.status == "approved":
        raise ValueError("template aprovado não muda; crie uma versão nova")
    validate_ksy(source)
    row.name = name.strip() or row.name
    row.source = source
    row.sha256 = _sha(source)
    row.status = "draft"
    row.submitted_at = None
    db.commit()
    db.refresh(row)
    return row


def new_version(db: Session, row: HexTemplate, user: User, source: str, name: str | None = None) -> HexTemplate:
    if row.author_id != user.id and not (row.status == "approved"):
        raise PermissionError("só o autor altera")
    validate_ksy(source)
    created = HexTemplate(
        name=(name or "").strip() or row.name,
        version=row.version + 1,
        source=source,
        sha256=_sha(source),
        license=row.license,
        status="draft",
        author_id=user.id,
        previous_id=row.id,
    )
    db.add(created)
    db.commit()
    db.refresh(created)
    return created


def template_or_404(db: Session, template_id: uuid.UUID) -> HexTemplate | None:
    return db.query(HexTemplate).filter(HexTemplate.id == template_id, HexTemplate.status != RETIRED).first()


def remove_template(db: Session, row: HexTemplate, user: User) -> str:
    """Nunca aprovado: apaga. Aprovado: sai de uso, com o registro guardado.

    Derivado já salvo não depende disto: a receita dele tem o texto do template.
    """
    if row.status == "approved":
        if user.role != "admin":
            raise PermissionError("template aprovado é usado por outros peritos: só o administrador retira de uso")
        row.status = RETIRED
        db.commit()
        return RETIRED
    if row.author_id != user.id:
        raise PermissionError("só o autor exclui um template não aprovado")
    db.delete(row)
    db.commit()
    return "deleted"


def safe_validate(source: str) -> dict:
    try:
        validate_ksy(source)
    except KsyError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True}
