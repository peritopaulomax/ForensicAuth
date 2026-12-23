"""Marcações versionadas. Edição com revisão velha não sobrescreve."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.utils import utc_now
from models.hex_panel import HexAnnotation, HexFindingReview


class AnnotationConflict(Exception):
    pass


def list_annotations(db: Session, evidence_id: uuid.UUID) -> list[HexAnnotation]:
    rows = (
        db.query(HexAnnotation)
        .filter(HexAnnotation.evidence_id == evidence_id)
        .order_by(HexAnnotation.created_at.asc())
        .all()
    )
    latest: dict[uuid.UUID, HexAnnotation] = {}
    for row in rows:
        latest[row.thread_id] = row
    return [row for row in latest.values() if row.deleted_at is None]


def create_annotation(db: Session, evidence, user_id, payload: dict) -> HexAnnotation:
    row = HexAnnotation(
        evidence_id=evidence.id,
        evidence_sha256=evidence.sha256,
        thread_id=uuid.uuid4(),
        ranges=payload["ranges"],
        view=payload.get("view") or "file",
        title=payload["title"],
        note=payload.get("note") or "",
        color=payload.get("color") or "#f59e0b",
        nature=payload.get("nature") or "fact",
        created_by=user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def revise_annotation(db: Session, current: HexAnnotation, user_id, payload: dict, expected_revision: int) -> HexAnnotation:
    if current.revision != expected_revision or current.deleted_at is not None:
        raise AnnotationConflict("a marcação mudou desde a leitura")
    row = HexAnnotation(
        evidence_id=current.evidence_id,
        evidence_sha256=current.evidence_sha256,
        thread_id=current.thread_id,
        ranges=payload.get("ranges", current.ranges),
        view=payload.get("view", current.view),
        title=payload.get("title", current.title),
        note=payload.get("note", current.note),
        color=payload.get("color", current.color),
        nature=payload.get("nature", current.nature),
        version=current.version + 1,
        revision=current.revision + 1,
        previous_id=current.id,
        created_by=user_id,
        deleted_at=utc_now() if payload.get("deleted") else None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def latest_thread(db: Session, evidence_id: uuid.UUID, thread_id: uuid.UUID) -> HexAnnotation | None:
    return (
        db.query(HexAnnotation)
        .filter(HexAnnotation.evidence_id == evidence_id, HexAnnotation.thread_id == thread_id)
        .order_by(HexAnnotation.revision.desc())
        .first()
    )


def review_finding(db: Session, evidence_id, user_id, finding_key: str, decision: str, justification: str) -> HexFindingReview:
    if decision not in ("relevant", "explained", "irrelevant"):
        raise ValueError("decisão inválida")
    if not justification.strip():
        raise ValueError("justificativa obrigatória")
    row = HexFindingReview(
        evidence_id=evidence_id,
        finding_key=finding_key,
        decision=decision,
        justification=justification.strip(),
        created_by=user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
