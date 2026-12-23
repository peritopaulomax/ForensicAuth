"""Persistência do painel hexadecimal: marcações, revisões e templates."""

import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.types import JSON

from app.database import Base
from app.utils import utc_now


class HexAnnotation(Base):
    __tablename__ = "hex_annotations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    evidence_id = Column(UUID(as_uuid=True), ForeignKey("evidences.id"), nullable=False)
    evidence_sha256 = Column(String(64), nullable=False)
    thread_id = Column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4)
    ranges = Column(JSON, nullable=False)
    view = Column(String(64), nullable=False, default="file")
    title = Column(String(255), nullable=False)
    note = Column(Text, nullable=False, default="")
    color = Column(String(16), nullable=False, default="#f59e0b")
    nature = Column(String(32), nullable=False, default="fact")
    version = Column(Integer, nullable=False, default=1)
    revision = Column(Integer, nullable=False, default=1)
    previous_id = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    deleted_at = Column(DateTime, nullable=True)


class HexFindingReview(Base):
    __tablename__ = "hex_finding_reviews"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    evidence_id = Column(UUID(as_uuid=True), ForeignKey("evidences.id"), nullable=False)
    finding_key = Column(String(255), nullable=False)
    decision = Column(String(32), nullable=False)
    justification = Column(Text, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)


class HexTemplate(Base):
    __tablename__ = "hex_templates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(120), nullable=False)
    version = Column(Integer, nullable=False, default=1)
    source = Column(Text, nullable=False)
    sha256 = Column(String(64), nullable=False)
    license = Column(String(64), nullable=False, default="")
    status = Column(String(32), nullable=False, default="draft")
    author_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    submitted_at = Column(DateTime, nullable=True)
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_note = Column(Text, nullable=True)
    previous_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
