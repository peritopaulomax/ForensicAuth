"""Índice SQLite reconstruível, chaveado por evidência, hash e versão do leitor."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from forensics.binary_map import READER_BUNDLE_VERSION

INDEX_QUOTA_BYTES = 512 * 1024 * 1024
DIR_QUOTA_BYTES = 20 * 1024 * 1024 * 1024


def index_path(results_dir: str | Path, evidence_id: str, sha256: str, reader_id: str) -> Path:
    safe_reader = reader_id.replace("/", "_")
    return Path(results_dir) / "hex-index" / str(evidence_id) / sha256 / f"{safe_reader}-{READER_BUNDLE_VERSION}.sqlite"


def write_index(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE nodes (
                id INTEGER PRIMARY KEY,
                parent_id INTEGER,
                name TEXT,
                label TEXT,
                type TEXT,
                ranges TEXT,
                bits TEXT,
                value TEXT,
                display TEXT,
                status TEXT,
                nature TEXT,
                spec_ref TEXT,
                view TEXT,
                children_count INTEGER
            );
            CREATE TABLE coverage (start INTEGER, length INTEGER, status TEXT);
            CREATE TABLE findings (idx INTEGER PRIMARY KEY, payload TEXT);
            CREATE TABLE series (
                parent_id INTEGER, name TEXT, start INTEGER, stride INTEGER,
                count INTEGER, item_size INTEGER, status TEXT
            );
            CREATE TABLE times (offset INTEGER, seconds REAL, precision TEXT);
            """
        )
        for key in ("evidence_sha256", "file_size", "format", "reader", "partial", "stop_reason", "coverage_summary", "mtime"):
            conn.execute("INSERT INTO meta(key, value) VALUES (?, ?)", (key, json.dumps(payload.get(key))))
        for node in payload["nodes"]:
            conn.execute(
                """INSERT INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    node["id"],
                    node["parent_id"],
                    node["name"],
                    node["label"],
                    node["type"],
                    json.dumps(node["ranges"]),
                    json.dumps(node["bits"]),
                    json.dumps(node["value"]),
                    node["display"],
                    node["status"],
                    node["nature"],
                    node["spec_ref"],
                    node["view"],
                    node["children_count"],
                ),
            )
        for region in payload["coverage"]:
            conn.execute(
                "INSERT INTO coverage(start, length, status) VALUES (?,?,?)",
                (region["start"], region["length"], region["status"]),
            )
        for idx, finding in enumerate(payload["findings"]):
            conn.execute("INSERT INTO findings(idx, payload) VALUES (?,?)", (idx, json.dumps(finding)))
        for series in payload.get("series") or []:
            conn.execute(
                "INSERT INTO series VALUES (?,?,?,?,?,?,?)",
                (
                    series["parent_id"],
                    series["name"],
                    series["start"],
                    series["stride"],
                    series["count"],
                    series["item_size"],
                    series["status"],
                ),
            )
        for mark in payload.get("time_marks") or []:
            conn.execute(
                "INSERT INTO times(offset, seconds, precision) VALUES (?,?,?)",
                (mark["offset"], mark["seconds"], mark["precision"]),
            )
        conn.commit()
    finally:
        conn.close()
    if path.stat().st_size > INDEX_QUOTA_BYTES:
        path.unlink()
        raise RuntimeError("índice excedeu a cota de 512 MB")
    _enforce_dir_quota(path.parents[2])


def _enforce_dir_quota(root: Path) -> None:
    if not root.is_dir():
        return
    files = [item for item in root.rglob("*.sqlite") if item.is_file()]
    files.sort(key=lambda item: item.stat().st_mtime)
    total = sum(item.stat().st_size for item in files)
    while files and total > DIR_QUOTA_BYTES:
        victim = files.pop(0)
        total -= victim.stat().st_size
        victim.unlink()


def open_index(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def meta(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT key, value FROM meta").fetchall()
    return {row["key"]: json.loads(row["value"]) for row in rows}


def children(conn: sqlite3.Connection, parent_id: int | None, cursor: int, limit: int) -> list[dict]:
    limit = max(1, min(limit, 500))
    if parent_id is None:
        rows = conn.execute(
            "SELECT * FROM nodes WHERE parent_id IS NULL ORDER BY id LIMIT ? OFFSET ?",
            (limit, cursor),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM nodes WHERE parent_id = ? ORDER BY id LIMIT ? OFFSET ?",
            (parent_id, limit, cursor),
        ).fetchall()
    nodes = [_node(row) for row in rows]
    if parent_id is not None and len(nodes) < limit:
        nodes.extend(_series_page(conn, parent_id, cursor, limit - len(nodes), len(nodes)))
    return nodes


def _series_page(conn, parent_id, cursor, limit, already) -> list[dict]:
    series = conn.execute("SELECT * FROM series WHERE parent_id = ?", (parent_id,)).fetchall()
    out = []
    for item in series:
        stride = item["stride"] or item["item_size"] or 1
        start_index = max(0, cursor - already)
        for i in range(start_index, min(item["count"], start_index + limit)):
            offset = item["start"] + i * stride
            out.append(
                {
                    "id": -(parent_id * 1_000_000 + i + 1),
                    "parent_id": parent_id,
                    "name": f"{item['name']}_{i}",
                    "label": f"{item['name']} {i}",
                    "type": "series_item",
                    "ranges": [[offset, item["item_size"] or stride]],
                    "bits": None,
                    "value": i,
                    "display": f"{item['name']} {i}",
                    "status": item["status"],
                    "nature": "fact",
                    "spec_ref": "",
                    "view": "file",
                    "children_count": 0,
                }
            )
            if len(out) >= limit:
                return out
    return out


def node_at(conn: sqlite3.Connection, offset: int) -> list[dict]:
    rows = conn.execute("SELECT * FROM nodes").fetchall()
    hits = []
    for row in rows:
        node = _node(row)
        for start, length in node["ranges"]:
            if start <= offset < start + length:
                hits.append(node)
                break
    hits.sort(key=lambda node: sum(length for _, length in node["ranges"]))
    return hits


def _node(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "parent_id": row["parent_id"],
        "name": row["name"],
        "label": row["label"],
        "type": row["type"],
        "ranges": json.loads(row["ranges"]),
        "bits": json.loads(row["bits"]) if row["bits"] else None,
        "value": json.loads(row["value"]) if row["value"] else None,
        "display": row["display"],
        "status": row["status"],
        "nature": row["nature"],
        "spec_ref": row["spec_ref"],
        "view": row["view"],
        "children_count": row["children_count"],
    }
