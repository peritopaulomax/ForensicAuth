"""Índice SQLite reconstruível, chaveado por evidência, hash e versão do leitor."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from forensics.binary_map import READER_BUNDLE_VERSION

INDEX_QUOTA_BYTES = 512 * 1024 * 1024
DIR_QUOTA_BYTES = 20 * 1024 * 1024 * 1024

# Faixas aninhadas: cada intervalo entra no menor nível em que cabe num só compartimento.
BIN_SHIFTS = (16, 20, 24, 28, 32, 36, 40, 63)
OVERLAY_FIELD_CAP = 20_000

_NODE_COLUMNS = (
    "id", "parent_id", "name", "label", "type", "ranges", "bits", "value", "display", "status",
    "nature", "spec_ref", "view", "children_count", "category", "help", "time", "duration",
    "has_finding", "finding", "lo", "hi",
)


def index_path(results_dir: str | Path, evidence_id: str, sha256: str, reader_id: str) -> Path:
    safe_reader = reader_id.replace("/", "_")
    return Path(results_dir) / "hex-index" / str(evidence_id) / sha256 / f"{safe_reader}-{READER_BUNDLE_VERSION}.sqlite"


def span_bin(start: int, end: int) -> int:
    last = max(start, end - 1)
    for level, shift in enumerate(BIN_SHIFTS):
        if start >> shift == last >> shift:
            return (level << 56) | (start >> shift)
    return len(BIN_SHIFTS) - 1 << 56


def _bins_for(start: int, end: int) -> list[tuple[int, int]]:
    last = max(start, end - 1)
    return [((level << 56) | (start >> shift), (level << 56) | (last >> shift)) for level, shift in enumerate(BIN_SHIFTS)]


def write_index(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    try:
        conn.executescript(
            """
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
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
                children_count INTEGER,
                category TEXT,
                help TEXT,
                time REAL,
                duration REAL,
                has_finding INTEGER,
                finding TEXT,
                lo INTEGER,
                hi INTEGER
            );
            CREATE TABLE spans (node_id INTEGER, bin INTEGER, lo INTEGER, hi INTEGER, leaf INTEGER);
            CREATE TABLE coverage (start INTEGER, length INTEGER, status TEXT);
            CREATE TABLE findings (idx INTEGER PRIMARY KEY, payload TEXT);
            CREATE TABLE series (
                parent_id INTEGER, name TEXT, start INTEGER, stride INTEGER,
                count INTEGER, item_size INTEGER, status TEXT
            );
            CREATE TABLE times (offset INTEGER, seconds REAL, precision TEXT);
            CREATE TABLE units (
                idx INTEGER PRIMARY KEY, offset INTEGER, size INTEGER, time REAL,
                duration REAL, node_id INTEGER, kind TEXT
            );
            """
        )
        meta_keys = (
            "schema_version", "evidence_sha256", "file_size", "format", "reader", "partial",
            "stop_reason", "coverage_summary", "mtime", "summary",
        )
        conn.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            [(key, json.dumps(payload.get(key))) for key in meta_keys],
        )
        node_rows = []
        span_rows = []
        frames = payload.get("frames") or {}
        for node in payload["nodes"]:
            ranges = node["ranges"]
            start = min((r[0] for r in ranges), default=None)
            end = max((r[0] + r[1] for r in ranges), default=None)
            node_rows.append(
                (
                    node["id"], node["parent_id"], node["name"], node["label"], node["type"],
                    json.dumps(ranges), json.dumps(node["bits"]), json.dumps(node["value"]),
                    node["display"], node["status"], node["nature"], node["spec_ref"], node["view"],
                    node["children_count"], node.get("category"), node.get("help") or "",
                    node.get("time"), node.get("duration"), int(bool(node.get("has_finding"))), node.get("finding"), start, end,
                )
            )
            if node["view"] != "file":
                continue
            leaf = int(node["children_count"] == 0)
            for offset, length in ranges:
                span_rows.append((node["id"], span_bin(offset, offset + length), offset, offset + length, leaf))
            for offset, length in frames.get(node["id"], ()):
                span_rows.append((node["id"], span_bin(offset, offset + length), offset, offset + length, 1))
        conn.executemany(f"INSERT INTO nodes VALUES ({','.join('?' * len(_NODE_COLUMNS))})", node_rows)
        conn.executemany("INSERT INTO spans VALUES (?,?,?,?,?)", span_rows)
        conn.executemany(
            "INSERT INTO coverage(start, length, status) VALUES (?,?,?)",
            [(r["start"], r["length"], r["status"]) for r in payload["coverage"]],
        )
        conn.executemany(
            "INSERT INTO findings(idx, payload) VALUES (?,?)",
            [(idx, json.dumps(item)) for idx, item in enumerate(payload["findings"])],
        )
        conn.executemany(
            "INSERT INTO series VALUES (?,?,?,?,?,?,?)",
            [
                (s["parent_id"], s["name"], s["start"], s["stride"], s["count"], s["item_size"], s["status"])
                for s in payload.get("series") or []
            ],
        )
        conn.executemany(
            "INSERT INTO times(offset, seconds, precision) VALUES (?,?,?)",
            [(m["offset"], m["seconds"], m["precision"]) for m in payload.get("time_marks") or []],
        )
        conn.executemany(
            "INSERT INTO units VALUES (?,?,?,?,?,?,?)",
            [
                (i, u["offset"], u["size"], u["time"], u["duration"], u["node_id"], u["kind"])
                for i, u in enumerate(payload.get("units") or [])
            ],
        )
        conn.executescript(
            """
            CREATE INDEX nodes_parent ON nodes(parent_id, id);
            CREATE INDEX spans_bin ON spans(bin, lo);
            CREATE INDEX units_time ON units(time);
            CREATE INDEX units_offset ON units(offset);
            CREATE INDEX units_node ON units(node_id);
            CREATE INDEX coverage_start ON coverage(start);
            """
        )
        conn.commit()
    finally:
        conn.close()
    if tmp.stat().st_size > INDEX_QUOTA_BYTES:
        tmp.unlink()
        raise RuntimeError("índice excedeu a cota de 512 MB")
    tmp.replace(path)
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
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def meta(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT key, value FROM meta").fetchall()
    return {row["key"]: json.loads(row["value"]) for row in rows}


def get_node(conn: sqlite3.Connection, node_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
    return _node(row) if row else None


def count_children(conn: sqlite3.Connection, parent_id: int | None) -> int:
    if parent_id is None:
        return conn.execute("SELECT COUNT(*) FROM nodes WHERE parent_id IS NULL").fetchone()[0]
    row = conn.execute("SELECT children_count FROM nodes WHERE id = ?", (parent_id,)).fetchone()
    return int(row[0]) if row else 0


def position_among_siblings(conn: sqlite3.Connection, node_id: int) -> int | None:
    row = conn.execute("SELECT parent_id FROM nodes WHERE id = ?", (node_id,)).fetchone()
    if row is None:
        return None
    if row["parent_id"] is None:
        return conn.execute("SELECT COUNT(*) FROM nodes WHERE parent_id IS NULL AND id < ?", (node_id,)).fetchone()[0]
    return conn.execute(
        "SELECT COUNT(*) FROM nodes WHERE parent_id = ? AND id < ?", (row["parent_id"], node_id)
    ).fetchone()[0]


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
        direct = conn.execute("SELECT COUNT(*) FROM nodes WHERE parent_id = ?", (parent_id,)).fetchone()[0]
        series_cursor = max(0, cursor - direct)
        nodes.extend(_series_page(conn, parent_id, series_cursor, limit - len(nodes)))
    return nodes


def _series_page(conn, parent_id, cursor, limit) -> list[dict]:
    series = conn.execute("SELECT * FROM series WHERE parent_id = ?", (parent_id,)).fetchall()
    out = []
    for item in series:
        stride = item["stride"] or item["item_size"] or 1
        for i in range(cursor, min(item["count"], cursor + limit - len(out))):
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
                    "category": "payload",
                    "help": "",
                    "time": None,
                    "duration": None,
                    "has_finding": False,
                    "finding": None,
                }
            )
        if len(out) >= limit:
            break
        cursor = max(0, cursor - item["count"])
    return out


def descendants(conn: sqlite3.Connection, parent_id: int, limit: int) -> list[dict]:
    """Primeira página de filhos do nó e dos itens abaixo dele, nível a nível, até o limite de linhas."""
    pages = []
    queue = [parent_id]
    used = 0
    for current in queue:
        if used >= limit:
            break
        items = children(conn, current, 0, 500)
        if not items:
            continue
        pages.append({"parent": current, "nodes": items, "total": count_children(conn, current), "cursor": 0})
        used += len(items)
        queue.extend(item["id"] for item in items if item["id"] > 0 and item["children_count"])
    return pages


def _span_rows(conn: sqlite3.Connection, start: int, end: int, leaf_only: bool) -> dict[int, list[list[int]]]:
    """Trechos por nó que tocam o intervalo."""
    clauses = " OR ".join("(bin BETWEEN ? AND ?)" for _ in BIN_SHIFTS)
    params: list[int] = []
    for lo, hi in _bins_for(start, end):
        params.extend((lo, hi))
    sql = f"SELECT node_id, lo, hi FROM spans WHERE ({clauses}) AND lo < ? AND hi > ?"
    if leaf_only:
        sql += " AND leaf = 1"
    out: dict[int, list[list[int]]] = {}
    for node_id, lo, hi in conn.execute(sql, (*params, end, start)):
        out.setdefault(node_id, []).append([lo, hi - lo])
    return out


def _nodes_by_ids(conn: sqlite3.Connection, ids: list[int]) -> list[dict]:
    out = []
    for i in range(0, len(ids), 900):
        chunk = ids[i : i + 900]
        rows = conn.execute(f"SELECT * FROM nodes WHERE id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
        out.extend(_node(row) for row in rows)
    return out


def node_at(conn: sqlite3.Connection, offset: int) -> list[dict]:
    """Nós que contêm o byte, do mais específico ao mais amplo."""
    hits = _nodes_by_ids(conn, list(_span_rows(conn, offset, offset + 1, leaf_only=False)))
    hits.sort(key=lambda node: (sum(length for _, length in node["ranges"]), -node["id"]))
    return hits


def path_to(conn: sqlite3.Connection, node: dict, cache: dict | None = None) -> list[dict]:
    """Caminho da raiz ao nó, como pares id/nome."""
    cache = {} if cache is None else cache
    out = [{"id": node["id"], "name": node["label"]}]
    parent = node["parent_id"]
    while parent is not None:
        if parent not in cache:
            row = conn.execute("SELECT id, parent_id, label FROM nodes WHERE id = ?", (parent,)).fetchone()
            if row is None:
                break
            cache[parent] = (row["parent_id"], row["label"])
        next_parent, label = cache[parent]
        out.append({"id": parent, "name": label})
        parent = next_parent
    out.reverse()
    return out


def overlay_fields(conn: sqlite3.Connection, start: int, end: int) -> tuple[list[dict], bool]:
    spans = _span_rows(conn, start, end, leaf_only=True)
    truncated = len(spans) > OVERLAY_FIELD_CAP
    nodes = _nodes_by_ids(conn, sorted(spans)[:OVERLAY_FIELD_CAP])
    cache: dict = {}
    paths = {node["id"]: path_to(conn, node, cache) for node in nodes}
    path_ids = sorted({item["id"] for path in paths.values() for item in path})
    units: dict[int, dict] = {}
    for i in range(0, len(path_ids), 900):
        chunk = path_ids[i : i + 900]
        for row in conn.execute(
            f"SELECT idx, node_id, time, duration FROM units WHERE node_id IN ({','.join('?' * len(chunk))})", chunk
        ):
            units[row["node_id"]] = {"index": row["idx"], "time": row["time"], "duration": row["duration"]}
    fields = []
    for node in nodes:
        path = paths[node["id"]]
        unit = next((units[item["id"]] for item in reversed(path) if item["id"] in units), None)
        fields.append(
            {
                "id": node["id"],
                "name": node["label"],
                # Nó com filhos entra só pela moldura, no trecho pedido.
                "ranges": sorted(spans[node["id"]]) if node["children_count"] else node["ranges"],
                "category": node["category"],
                "status": node["status"],
                "display": node["display"],
                "has_finding": node["has_finding"],
                "path": path,
                "unit": unit,
            }
        )
    fields.sort(key=lambda item: (item["ranges"][0][0] if item["ranges"] else 0, item["id"]))
    return fields, truncated


def units_between(conn: sqlite3.Connection, start_s: float | None, end_s: float | None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM units"
    params: list[float] = []
    if start_s is not None or end_s is not None:
        sql += " WHERE time + duration > ? AND time < ?"
        params = [start_s if start_s is not None else float("-inf"), end_s if end_s is not None else float("inf")]
    return conn.execute(sql + " ORDER BY time", params).fetchall()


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
        "category": row["category"],
        "help": row["help"],
        "time": row["time"],
        "duration": row["duration"],
        "has_finding": bool(row["has_finding"]),
        "finding": row["finding"],
    }
