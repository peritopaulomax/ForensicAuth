"""Cache de Document para API on-demand (somente leitura da evidência)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

from forensics.pdf.inspector.document import Document, PdfOpenError

MAX_BYTES = 80 * 1024 * 1024
MAX_SESSIONS = 8
TTL_SECONDS = 30 * 60


@dataclass
class _Entry:
    document: Document
    evidence_id: str
    path: str
    password: str
    last_used: float


_guard = threading.Lock()
_sessions: Dict[str, _Entry] = {}


def _evict_locked(now: float) -> None:
    expired = [k for k, e in _sessions.items() if now - e.last_used > TTL_SECONDS]
    for k in expired:
        _sessions.pop(k).document.close()
    while len(_sessions) > MAX_SESSIONS:
        oldest = min(_sessions.items(), key=lambda kv: kv[1].last_used)[0]
        _sessions.pop(oldest).document.close()


def get_document(
    evidence_id: str,
    file_path: str,
    password: str = "",
) -> Document:
    """Retorna Document aberto para a evidência (reusa cache se path/senha iguais)."""
    key = str(evidence_id)
    path = str(Path(file_path).resolve())
    pwd = password or ""
    now = time.monotonic()

    with _guard:
        _evict_locked(now)
        entry = _sessions.get(key)
        if entry and entry.path == path and entry.password == pwd:
            entry.last_used = now
            return entry.document
        if entry:
            entry.document.close()
            _sessions.pop(key, None)

    data = Path(path).read_bytes()
    if len(data) > MAX_BYTES:
        raise PdfOpenError("O arquivo passa de 80 MB.")
    document = Document.open_bytes(data, Path(path).name, pwd)

    with _guard:
        _evict_locked(time.monotonic())
        # Corrida: outro thread pode ter criado a mesma chave.
        old = _sessions.get(key)
        if old and old.path == path and old.password == pwd:
            document.close()
            old.last_used = time.monotonic()
            return old.document
        if old:
            old.document.close()
        _sessions[key] = _Entry(
            document=document,
            evidence_id=key,
            path=path,
            password=pwd,
            last_used=time.monotonic(),
        )
        return document


def drop_document(evidence_id: str) -> None:
    with _guard:
        entry = _sessions.pop(str(evidence_id), None)
    if entry:
        entry.document.close()
