"""Marcas de migracao unica da custodia e alertas permanentes ao administrador."""

import uuid

from sqlalchemy import Column, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.types import JSON

from app.database import Base
from app.utils import utc_now


class CustodyMigration(Base):
    """Uma linha por migracao de custodia ja aplicada (nunca roda duas vezes)."""

    __tablename__ = "custody_migrations"

    name = Column(String(64), primary_key=True)
    applied_at = Column(DateTime, default=utc_now, nullable=False)
    report = Column(JSON, nullable=False, default=dict)


class SystemAlert(Base):
    """Alerta que so sai da faixa de aviso quando um administrador registra ciencia.

    Nao ha rota de exclusao: o alerta e a ciencia ficam no historico.
    """

    __tablename__ = "system_alerts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind = Column(String(64), nullable=False)
    severity = Column(String(16), nullable=False, default="critical")
    message = Column(Text, nullable=False)
    details = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    acknowledged_at = Column(DateTime, nullable=True)
    acknowledged_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    acknowledgement_note = Column(Text, nullable=True)
