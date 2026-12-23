"""Leitura de um arquivo: o índice dela e a impressão digital que permite conferi-la depois."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.engine import build_and_store
from forensics.binary_map.export import Target
from forensics.binary_map.identify import identify
from forensics.binary_map.index_store import index_path, meta, open_index
from forensics.binary_map.source import ByteSource

# Tudo que o leitor concluiu. `meta` fica de fora porque guarda a data do arquivo em disco.
_TABLES = ("nodes", "coverage", "findings", "series", "times", "units")


def target(path: str, evidence_id: str, filename: str, sha256: str, results_dir: str | Path) -> Target:
    """Arquivo e índice dele, montado agora se faltar ou se o arquivo em disco mudou de data."""
    with ByteSource(path) as src:
        index = index_path(results_dir, evidence_id, sha256, identify(src, filename)["format"])
        mtime = src.mtime()
    if not (index.is_file() and _mtime(index) == mtime):
        build_and_store(path, results_dir, evidence_id, filename, sha256)
    return Target(path=path, filename=filename, sha256=sha256, index=index)


def _mtime(index: Path) -> float | None:
    conn = open_index(index)
    try:
        return meta(conn).get("mtime")
    finally:
        conn.close()


def describe(index: Path) -> dict:
    """Resumo da leitura. Duas leituras iguais dão o mesmo `structure_sha256`."""
    conn = open_index(index)
    try:
        info = meta(conn)
        digest = hashlib.sha256()
        for table in _TABLES:
            digest.update(table.encode())
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):  # noqa: S608 - nomes fixos acima
                digest.update(json.dumps(list(row)).encode())
        findings = [json.loads(row["payload"]) for row in conn.execute("SELECT payload FROM findings ORDER BY idx")]
    finally:
        conn.close()
    return {
        "format": info["format"],
        "file_size": info["file_size"],
        "evidence_sha256": info["evidence_sha256"],
        "reader_version": READER_BUNDLE_VERSION,
        "coverage": info["coverage_summary"],
        "findings_v2": findings,
        "partial": info["partial"],
        "stop_reason": info["stop_reason"],
        "structure_sha256": digest.hexdigest(),
    }
