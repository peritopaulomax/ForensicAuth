"""API somente leitura do painel hexadecimal, com ACL do caso."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.dependencies import get_current_user
from forensics.binary_map import jobs
from forensics.binary_map.compare import compare_aligned, compare_bytes, compare_structure, first_difference
from forensics.binary_map.engine import FileChanged, build_and_store
from forensics.binary_map.identify import identify
from forensics.binary_map.index_store import (
    children,
    count_children,
    descendants,
    get_node,
    index_path,
    meta,
    node_at,
    open_index,
    overlay_fields,
    path_to,
    position_among_siblings,
    units_between,
)
from forensics.binary_map.patterns import (
    REPEAT_FILTER,
    constant_runs,
    identical_blocks,
    periodicity,
    structural_repeat,
    unit_key,
)
from forensics.binary_map.search import (
    SearchError,
    parse_hex_pattern,
    parse_structural,
    search_bytes,
    search_number,
    search_regex,
    search_text,
    validate_regex,
)
from forensics.binary_map.source import ByteSource
from forensics.binary_map.stats import byte_classes, entropy_blocks, file_profile, histogram
from forensics.binary_map.templates.catalog import models as template_models
from forensics.binary_map.templates.isolated import apply_template_isolated
from forensics.binary_map.templates.ksy import KsyError, validate_ksy
from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.export import MAX_TEMPLATE, ExportError
from forensics.binary_map.values import inspect_at, scan_dates
from models.case import Case
from models.evidence import Evidence
from models.hex_panel import HexTemplate
from models.user import User
from services.case_access import CaseAccessError, assert_case_not_closed, get_accessible_evidence
from services.hex_annotation_service import (
    AnnotationConflict,
    create_annotation,
    latest_thread,
    list_annotations,
    review_finding,
    revise_annotation,
)
from services.hex_export_service import save_derivatives
from services.hex_template_service import (
    approve_template,
    create_template,
    new_version,
    remove_template,
    return_template,
    submit_template,
    template_or_404,
    update_draft,
    visible_templates,
)

router = APIRouter()
template_router = APIRouter()


class SearchBody(BaseModel):
    mode: str = "hex"
    pattern: str
    offset: int = 0
    length: int | None = None
    encoding: str = "utf-8"
    ignore_case: bool = False
    value: int | None = None
    width: int = 4
    endian: str = "little"


class DateBody(BaseModel):
    offset: int = 0
    length: int | None = None
    start: str
    end: str


class AnnotationBody(BaseModel):
    ranges: list[list[int]]
    title: str
    note: str = ""
    color: str = "#f59e0b"
    nature: str = "fact"
    view: str = "file"
    revision: int | None = None


class ReviewBody(BaseModel):
    decision: str
    justification: str


class TemplateBody(BaseModel):
    name: str
    source: str
    license: str = ""


class ReturnBody(BaseModel):
    reason: str


class ExportBody(BaseModel):
    kind: Literal["quadro", "bytes", "campo", "entropia", "histograma", "achados", "estrutura", "comparacao"]
    offset: int = Field(0, ge=0)
    length: int = Field(1, ge=1)
    node_id: int | None = None
    template_id: uuid.UUID | None = None
    reference_id: uuid.UUID | None = None


class CompareBody(BaseModel):
    reference_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    mode: str = "aligned"


class PatternBody(BaseModel):
    kind: str = "structural"
    block: int = 64


def _evidence(db: Session, evidence_id: uuid.UUID, user: User):
    try:
        return get_accessible_evidence(db, evidence_id, user)
    except CaseAccessError as exc:
        raise HTTPException(status_code=404, detail="Evidência não encontrada") from exc


def _case_open(db: Session, evidence) -> None:
    case = db.query(Case).filter(Case.id == evidence.case_id).first()
    if case:
        assert_case_not_closed(case)


def _index_file(evidence) -> Path | None:
    settings = get_settings()
    with ByteSource(evidence.file_path) as src:
        info = identify(src, evidence.original_filename)
    path = index_path(settings.RESULTS_DIR, str(evidence.id), evidence.sha256, info["format"])
    return path if path.is_file() else None


_CHANGED = "O arquivo mudou desde a verificação. Execute a verificação forense"
_CHANGED_HEADERS = {"X-Hex-Reason": "file_changed"}
IMMEDIATE_BYTES = 64 * 1024 * 1024
# Tempos de unidade somam durações em ponto flutuante; 3.0 pode vir gravado como 3.0000000000000004.
TIME_TOLERANCE_S = 1e-6


def _ensure_intact(evidence, index_meta: dict | None = None) -> None:
    path = Path(evidence.file_path)
    if not path.is_file():
        raise HTTPException(status_code=409, detail=_CHANGED, headers=_CHANGED_HEADERS)
    if path.stat().st_size != int(evidence.file_size):
        raise HTTPException(status_code=409, detail=_CHANGED, headers=_CHANGED_HEADERS)
    if index_meta and index_meta.get("mtime") is not None:
        if abs(path.stat().st_mtime - float(index_meta["mtime"])) > 1e-3:
            raise HTTPException(status_code=409, detail=_CHANGED, headers=_CHANGED_HEADERS)


def _job_response(job: jobs.Job, wait: float | None = None) -> JSONResponse | dict:
    """Resposta imediata em até 5 s. Depois disso o job segue até o fim."""
    jobs.manager.wait(job, jobs.IMMEDIATE_WAIT_S if wait is None else wait)
    if job.status == "done":
        return job.result
    if job.status == "error":
        if job.code == FileChanged.code:
            raise HTTPException(status_code=409, detail=_CHANGED, headers=_CHANGED_HEADERS)
        raise HTTPException(status_code=422, detail=job.error or "Falha no job")
    return JSONResponse(status_code=202, content={"job": job.public()})


def _submit(kind: str, evidence, user: User, work) -> jobs.Job:
    try:
        return jobs.manager.submit(kind, str(user.id), str(evidence.id), work)
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


def _require_index(evidence):
    _ensure_intact(evidence)
    path = _index_file(evidence)
    if path is None:
        raise HTTPException(status_code=202, detail="Estrutura em preparação")
    conn = open_index(path)
    info = meta(conn)
    _ensure_intact(evidence, info)
    return conn, info


@router.get("/{evidence_id}/info")
def info(evidence_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    with ByteSource(evidence.file_path) as src:
        detected = identify(src, evidence.original_filename)
    index = _index_file(evidence)
    case = db.query(Case).filter(Case.id == evidence.case_id).first()
    out = {
        "evidence_id": str(evidence.id),
        "filename": evidence.original_filename,
        "file_size": evidence.file_size,
        "sha256": evidence.sha256,
        "format": detected["format"],
        "index_ready": index is not None,
        "readonly": True,
        "case_closed": bool(case and case.status in ("fechado", "fechamento_pendente")),
        "reader_version": READER_BUNDLE_VERSION,
    }
    if index is not None:
        conn = open_index(index)
        try:
            index_meta = meta(conn)
            _ensure_intact(evidence, index_meta)
            out.update(
                {
                    "summary": index_meta.get("summary") or {},
                    "coverage_summary": index_meta.get("coverage_summary"),
                    "partial": index_meta.get("partial"),
                    "stop_reason": index_meta.get("stop_reason"),
                    "reader": index_meta.get("reader"),
                    "examined_until": _examined_until(conn) if index_meta.get("partial") else None,
                    "findings_count": conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0],
                    "has_units": conn.execute("SELECT 1 FROM units LIMIT 1").fetchone() is not None,
                }
            )
        finally:
            conn.close()
    return out


def _examined_until(conn) -> int:
    """Fim do ultimo trecho interpretado em detalhe; carga opaca nao conta como examinada."""
    row = conn.execute(
        "SELECT MAX(hi) FROM nodes WHERE view = 'file' "
        "AND status IN ('field', 'invalid', 'padding', 'unreferenced')"
    ).fetchone()
    return int(row[0] or 0)


@router.get("/{evidence_id}/bytes")
def read_bytes(
    evidence_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    length: int = Query(256, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    if length > 1024 * 1024:
        raise HTTPException(status_code=422, detail="Trecho maior que o permitido")
    if offset > evidence.file_size:
        raise HTTPException(status_code=416, detail="Posição fora do arquivo")
    with ByteSource(evidence.file_path) as src:
        data = src.read(offset, length)
    return Response(content=data, media_type="application/octet-stream", headers={"X-Offset": str(offset)})


@router.post("/{evidence_id}/index")
def build_index(evidence_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Monta a estrutura. Arquivo grande segue como job; um só por evidência."""
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    running = jobs.manager.find_running("index", str(evidence.id))
    if running is not None:
        return _job_response(running)
    file_path, results_dir = evidence.file_path, get_settings().RESULTS_DIR
    target_id, filename, sha256 = str(evidence.id), evidence.original_filename, evidence.sha256

    def work(job: jobs.Job) -> dict:
        job.report(0.0, "lendo a estrutura")
        payload = build_and_store(file_path, results_dir, target_id, filename, sha256)
        return {"index_ready": True, "format": payload["format"], "coverage": payload["coverage_summary"]}

    return _job_response(_submit("index", evidence, user, work))


@router.get("/{evidence_id}/nodes")
def nodes(
    evidence_id: uuid.UUID,
    parent: int | None = None,
    cursor: int = 0,
    limit: int = 500,
    around: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Filhos paginados. `around` devolve a página que contém aquele nó."""
    evidence = _evidence(db, evidence_id, user)
    conn, _info = _require_index(evidence)
    try:
        limit = max(1, min(limit, 500))
        if around is not None:
            position = position_among_siblings(conn, around)
            if position is None:
                raise HTTPException(status_code=404, detail="Campo não encontrado")
            cursor = position // limit * limit
        items = children(conn, parent, cursor, limit)
        total = count_children(conn, parent)
        next_cursor = cursor + len(items)
        return {
            "nodes": items,
            "total": total,
            "cursor": cursor,
            "next_cursor": next_cursor if next_cursor < total else None,
        }
    finally:
        conn.close()


@router.get("/{evidence_id}/nodes/pages")
def node_pages(
    evidence_id: uuid.UUID,
    around: list[int] = Query(..., max_length=32),
    limit: int = 500,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Várias páginas num pedido só: para cada id, a página de irmãos que o contém."""
    evidence = _evidence(db, evidence_id, user)
    conn, _info = _require_index(evidence)
    try:
        limit = max(1, min(limit, 500))
        pages = []
        for node_id in around:
            node = get_node(conn, node_id)
            position = position_among_siblings(conn, node_id)
            if node is None or position is None:
                raise HTTPException(status_code=404, detail="Campo não encontrado")
            parent = node.get("parent_id")
            cursor = position // limit * limit
            items = children(conn, parent, cursor, limit)
            total = count_children(conn, parent)
            pages.append({"parent": parent, "nodes": items, "total": total, "cursor": cursor})
        return {"pages": pages}
    finally:
        conn.close()


@router.get("/{evidence_id}/nodes/expand")
def nodes_expand(
    evidence_id: uuid.UUID,
    parent: int,
    limit: int = Query(300, ge=1, le=3000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Vários níveis abaixo de um nó num pedido só, para abrir a árvore já expandida."""
    evidence = _evidence(db, evidence_id, user)
    conn, _info = _require_index(evidence)
    try:
        return {"pages": descendants(conn, parent, limit)}
    finally:
        conn.close()


@router.get("/{evidence_id}/nodes/at")
def nodes_at(evidence_id: uuid.UUID, offset: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    if offset < 0 or offset >= evidence.file_size:
        raise HTTPException(status_code=416, detail="Posição fora do arquivo")
    conn, _info = _require_index(evidence)
    try:
        hits = node_at(conn, offset)
        return {"offset": offset, "nodes": hits, "path": path_to(conn, hits[0]) if hits else []}
    finally:
        conn.close()


@router.get("/{evidence_id}/coverage")
def coverage(evidence_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    conn, info = _require_index(evidence)
    try:
        rows = conn.execute("SELECT start, length, status FROM coverage ORDER BY start").fetchall()
        return {"summary": info.get("coverage_summary"), "regions": [dict(row) for row in rows]}
    finally:
        conn.close()


@router.get("/{evidence_id}/findings")
def findings(evidence_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    conn, _info = _require_index(evidence)
    try:
        rows = conn.execute("SELECT payload FROM findings ORDER BY idx").fetchall()
        return {"findings": [json.loads(row["payload"]) for row in rows]}
    finally:
        conn.close()


@router.get("/{evidence_id}/overlay")
def overlay(
    evidence_id: uuid.UUID,
    offset: int = 0,
    length: int = 512,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    if length < 1 or length > 65536 or offset < 0:
        raise HTTPException(status_code=422, detail="Trecho maior que o permitido")
    conn, _info = _require_index(evidence)
    try:
        fields, truncated = overlay_fields(conn, offset, offset + length)
        return {"offset": offset, "length": length, "fields": fields, "truncated": truncated}
    finally:
        conn.close()


@router.get("/{evidence_id}/stats")
def stats(
    evidence_id: uuid.UUID,
    offset: int = 0,
    length: int | None = None,
    block: int = 4096,
    points: int = Query(2000, ge=10, le=2000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Sem `length`: arquivo inteiro, por job, em até 2.000 pontos. Com `length`: só o trecho."""
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    if length is not None:
        if offset < 0 or length < 1 or offset >= evidence.file_size:
            raise HTTPException(status_code=416, detail="Posição fora do arquivo")
        span = min(length, evidence.file_size - offset)
        if span > IMMEDIATE_BYTES:
            raise HTTPException(status_code=422, detail="Seleção maior que 64 MB: use a estatística do arquivo inteiro")
        with ByteSource(evidence.file_path) as src:
            hist = histogram(src, offset, span)
            ent = entropy_blocks(src, offset, span, block)
        hist["classes"] = byte_classes(hist["counts"])
        return {"scope": "selection", "histogram": hist, "entropy": ent, "partial": False}
    cache = _profile_cache(evidence, points)
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    file_path = evidence.file_path

    def work(job: jobs.Job) -> dict:
        with ByteSource(file_path) as src:
            result = file_profile(src, points, report=lambda p, m="": job.report(p, m))
        result["scope"] = "file"
        result["partial"] = False
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(result), encoding="utf-8")
        tmp.replace(cache)
        return result

    return _job_response(_submit("stats", evidence, user, work))


def _profile_cache(evidence, points: int) -> Path:
    root = Path(get_settings().RESULTS_DIR) / "hex-index" / str(evidence.id) / evidence.sha256
    return root / f"profile-{points}.json"

@router.get("/{evidence_id}/values")
def values(evidence_id: uuid.UUID, offset: int = 0, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    if offset < 0 or offset >= evidence.file_size:
        raise HTTPException(status_code=416, detail="Posição fora do arquivo")
    with ByteSource(evidence.file_path) as src:
        return inspect_at(src, offset)


@router.post("/{evidence_id}/search")
def search(evidence_id: uuid.UUID, body: SearchBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Busca no trecho pedido. O que não cabe em 5 s continua como job até o fim."""
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    if body.offset < 0 or body.offset > evidence.file_size:
        raise HTTPException(status_code=416, detail="Posição fora do arquivo")
    length = body.length if body.length is not None else evidence.file_size - body.offset
    length = max(0, min(length, evidence.file_size - body.offset))
    if body.mode == "structural":
        try:
            return _structural(evidence, body.pattern)
        except SearchError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.mode == "field":
        return _field_search(evidence, body.pattern)
    try:
        runner = _search_runner(body)
    except SearchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    file_path = evidence.file_path
    start, end = body.offset, body.offset + length

    def work(job: jobs.Job) -> dict:
        hits: list = []
        pos = start
        window = 64 * 1024 * 1024
        overlap = 4096
        with ByteSource(file_path) as src:
            while pos < end and len(hits) < SEARCH_CAP:
                stop = min(end, pos + window)
                part = runner(src, pos, min(end, stop + overlap) - pos, SEARCH_CAP - len(hits))
                for hit in part["hits"]:
                    at = hit["offset"] if isinstance(hit, dict) else hit
                    if at >= stop:
                        continue
                    last = hits[-1]["offset"] if hits and isinstance(hits[-1], dict) else (hits[-1] if hits else -1)
                    if at > last:
                        hits.append(hit)
                pos = stop
                job.report((pos - start) / max(1, end - start), f"{pos - start} de {end - start} bytes", {"hits": hits[:500], "count": len(hits)})
        return {"hits": hits, "count": len(hits), "partial": len(hits) >= SEARCH_CAP, "cap": SEARCH_CAP, "scanned_until": pos}

    return _job_response(_submit("search", evidence, user, work))


SEARCH_CAP = 10_000
FIELD_PATH_CAP = 2000


def _search_runner(body: SearchBody):
    """Valida o padrão agora e devolve a função que busca um trecho sem teto de tempo."""
    forever = float("inf")
    if body.mode == "hex":
        pattern = parse_hex_pattern(body.pattern)
        return lambda src, off, n, cap: search_bytes(src, pattern, off, n, cap, forever)
    if body.mode == "text":
        if not body.pattern:
            raise SearchError("padrão vazio")
        try:
            body.pattern.encode(body.encoding)
        except (LookupError, UnicodeEncodeError) as exc:
            raise SearchError("texto não pode ser codificado nesta codificação") from exc
        return lambda src, off, n, cap: search_text(src, body.pattern, body.encoding, off, n, body.ignore_case, cap, forever)
    if body.mode == "regex":
        validate_regex(body.pattern)
        return lambda src, off, n, cap: search_regex(src, body.pattern, off, n, cap, forever)
    if body.mode == "number":
        raw = body.value
        if raw is None:
            text = body.pattern.strip().lower().replace(".", "")
            try:
                raw = int(text, 16) if text.startswith("0x") else int(text, 10)
            except ValueError as exc:
                raise SearchError("número inválido") from exc
        width = body.width
        if body.width == 0:
            width = 2 if 0 <= raw < 65536 else 4
        endians = ("little", "big") if body.endian == "both" else (body.endian,)
        for endian in endians:
            search_number(_EmptySource(), raw, width, endian, 0, 0)

        def run(src, off, n, cap):
            merged: list[int] = []
            for endian in endians:
                merged.extend(search_number(src, raw, width, endian, off, n, cap, forever)["hits"])
            merged = sorted(set(merged))[:cap]
            return {"hits": merged}

        return run
    raise SearchError("modo de busca desconhecido")


class _EmptySource:
    size = 0

    def read(self, offset: int, length: int) -> bytes:
        return b""


def _field_search(evidence, text: str) -> dict:
    needle = text.strip().lower()
    if not needle:
        raise HTTPException(status_code=422, detail="padrão vazio")
    conn, _info = _require_index(evidence)
    try:
        like = "%" + needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = conn.execute(
            "SELECT * FROM nodes WHERE parent_id IS NOT NULL AND view = 'file' AND "
            "(lower(label || ' ' || display) LIKE ? ESCAPE '\\') ORDER BY id LIMIT ?",
            (like, SEARCH_CAP + 1),
        ).fetchall()
        hits = []
        cache: dict = {}
        for n, row in enumerate(rows[:SEARCH_CAP]):
            ranges = json.loads(row["ranges"])
            if not ranges:
                continue
            hit = {
                "offset": ranges[0][0],
                "length": ranges[-1][0] + ranges[-1][1] - ranges[0][0],
                "node_id": row["id"],
                "name": row["label"],
                "display": row["display"],
                "children_count": row["children_count"],
                "has_finding": bool(row["has_finding"]),
                "category": row["category"],
                "status": row["status"],
            }
            if n < FIELD_PATH_CAP:
                hit["path"] = path_to(conn, {"id": row["id"], "parent_id": row["parent_id"], "label": row["label"]}, cache)
            hits.append(hit)
        hits.sort(key=lambda item: (item["offset"], item["node_id"]))
        return {"hits": hits, "count": len(hits), "partial": len(rows) > SEARCH_CAP, "cap": SEARCH_CAP}
    finally:
        conn.close()

def _structural(evidence, pattern: str) -> dict:
    path, op, value = parse_structural(pattern)
    conn = None
    index = _index_file(evidence)
    if index is None:
        raise HTTPException(status_code=202, detail="Estrutura em preparação")
    conn = open_index(index)
    try:
        rows = conn.execute("SELECT * FROM nodes").fetchall()
        hits = []
        leaf = path.replace("[", ".").replace("]", "").split(".")[-1]
        for row in rows:
            if row["name"] != leaf and row["label"] != leaf:
                continue
            current = row["display"]
            if _cmp(current, op, value) or _cmp(str(row["value"]), op, value):
                hits.append({"id": row["id"], "name": row["name"], "display": row["display"]})
            if len(hits) >= 10000:
                break
        if not hits:
            names = {row["name"] for row in rows} | {row["label"] for row in rows}
            if leaf not in names:
                return {"hits": [], "partial": False, "message": "campo não encontrado"}
        return {"hits": hits, "partial": len(hits) >= 10000}
    finally:
        conn.close()


def _cmp(current: str, op: str, value: str) -> bool:
    try:
        left, right = float(current), float(value)
    except ValueError:
        left, right = current, value
    return {
        "=": left == right,
        "!=": left != right,
        "<": left < right,
        "<=": left <= right,
        ">": left > right,
        ">=": left >= right,
    }[op]


@router.post("/{evidence_id}/dates")
def dates(evidence_id: uuid.UUID, body: DateBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    start = datetime.fromisoformat(body.start).replace(tzinfo=timezone.utc)
    end = datetime.fromisoformat(body.end).replace(tzinfo=timezone.utc)
    length = body.length if body.length is not None else evidence.file_size
    with ByteSource(evidence.file_path) as src:
        return scan_dates(src, body.offset, length, start, end)


@router.post("/{evidence_id}/patterns")
def patterns(evidence_id: uuid.UUID, body: PatternBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    file_path = evidence.file_path
    if body.kind == "structural":
        index = _index_file(evidence)
        if index is None:
            raise HTTPException(status_code=202, detail="Estrutura em preparação")

        def structural(job: jobs.Job) -> dict:
            return _structural_repeats(index, file_path, job)

        return _job_response(_submit("patterns", evidence, user, structural))
    if body.kind not in ("constant", "periodicity", "identical"):
        raise HTTPException(status_code=422, detail="tipo de padrão desconhecido")
    block = max(4, min(body.block, 4096))

    def raw(job: jobs.Job) -> dict:
        with ByteSource(file_path) as src:
            if body.kind == "constant":
                return {"kind": "constant", "runs": constant_runs(src)}
            if body.kind == "periodicity":
                return {"kind": "periodicity", **periodicity(src, 0, min(src.size, 1024 * 1024))}
            found = identical_blocks(src, block=block, report=lambda p: job.report(p, "comparando blocos"))
            return {"kind": "identical", **found}

    return _job_response(_submit("patterns", evidence, user, raw))


def _structural_repeats(index: Path, file_path: str, job: jobs.Job) -> dict:
    """Pacotes ou quadros idênticos em sequência, pelas unidades do leitor."""
    conn = open_index(index)
    try:
        index_meta = meta(conn)
        rows = conn.execute(
            "SELECT u.offset, u.size, u.time, u.duration, u.node_id, u.kind, n.ranges FROM units u "
            "LEFT JOIN nodes n ON n.id = u.node_id ORDER BY u.idx"
        ).fetchall()
    finally:
        conn.close()
    units = []
    with ByteSource(file_path) as src:
        for i, row in enumerate(rows):
            ranges = json.loads(row["ranges"]) if row["ranges"] else [[row["offset"], row["size"]]]
            content = b"".join(src.read(off, size) for off, size in ranges)
            units.append(
                {
                    "offset": ranges[0][0],
                    "end": ranges[-1][0] + ranges[-1][1],
                    "time": row["time"],
                    "duration": row["duration"],
                    "node_id": row["node_id"],
                    **unit_key(content),
                }
            )
            if i % 5000 == 0:
                job.report(0.8 * i / max(1, len(rows)), f"{i} de {len(rows)} unidades lidas")
    found = structural_repeat(units, report=lambda p: job.report(0.8 + 0.2 * p))
    label = (index_meta.get("summary") or {}).get("unit_label") or "unidades"
    for rep in found["copies"]:
        for side in ("first", "second"):
            rep[side]["ranges"] = [[rep[side]["offset"], rep[side]["end"] - rep[side]["offset"]]]
    return {
        "kind": "structural",
        "units": len(units),
        "unit_label": label,
        "repeats": found["copies"],
        "periodic": found["periodic"],
        "limit_reached": found["limit_reached"],
        "filter": REPEAT_FILTER,
    }

@router.post("/{evidence_id}/compare")
def compare(evidence_id: uuid.UUID, body: CompareBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    if len(body.reference_ids) > 10:
        raise HTTPException(status_code=422, detail="A comparação aceita no máximo 10 padrões")
    if body.mode not in ("structure", "bytes", "aligned"):
        raise HTTPException(status_code=422, detail="modo de comparação desconhecido")
    refs = []
    for ref_id in body.reference_ids:
        ref = _evidence(db, ref_id, user)
        _ensure_intact(ref)
        refs.append((str(ref.id), ref.file_path, ref.original_filename, ref.sha256))
    mine = (str(evidence.id), evidence.file_path, evidence.original_filename, evidence.sha256)
    results_dir = get_settings().RESULTS_DIR
    mode = body.mode

    def work(job: jobs.Job) -> dict:
        out = []
        for n, ref in enumerate(refs):
            ref_id, ref_path, ref_name, _sha = ref
            job.report(n / len(refs), f"padrão {n + 1} de {len(refs)}")
            with ByteSource(mine[1]) as questioned, ByteSource(ref_path) as reference:
                first = first_difference(questioned, reference)
                if mode == "bytes":
                    result = compare_bytes(questioned, reference)
                elif mode == "aligned":
                    result = compare_aligned(questioned, reference)
                else:
                    left = _ensure_index(mine, results_dir)
                    right = _ensure_index(ref, results_dir)
                    a_conn, b_conn = open_index(left), open_index(right)
                    try:
                        result = compare_structure(
                            a_conn, meta(a_conn), b_conn, meta(b_conn), questioned, reference
                        )
                    finally:
                        a_conn.close()
                        b_conn.close()
            result["first_difference"] = first
            out.append({"reference_id": ref_id, "reference_name": ref_name, "result": result})
        return {"comparisons": out}

    return _job_response(_submit("compare", evidence, user, work))


def _ensure_index(item: tuple[str, str, str, str], results_dir) -> Path:
    evidence_id, file_path, filename, sha256 = item
    with ByteSource(file_path) as src:
        detected = identify(src, filename)
    path = index_path(results_dir, evidence_id, sha256, detected["format"])
    if path.is_file():
        return path
    return Path(build_and_store(file_path, results_dir, evidence_id, filename, sha256)["index_path"])


@router.get("/{evidence_id}/time")
def time_map(
    evidence_id: uuid.UUID,
    start: float | None = None,
    end: float | None = None,
    max_points: int = Query(2000, ge=10, le=5000),
    seconds: float | None = None,
    offset: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Pacotes ou quadros por faixa de tempo. Arquivo longo é reduzido por faixa."""
    evidence = _evidence(db, evidence_id, user)
    conn, info_meta = _require_index(evidence)
    try:
        summary = info_meta.get("summary") or {}
        label = summary.get("unit_label") or "unidade"
        total = conn.execute("SELECT COUNT(*) FROM units").fetchone()[0]
        if total == 0:
            return {"units": [], "total": 0, "precision": "este formato não tem mapa de tempo neste leitor"}
        if seconds is not None:
            row = conn.execute(
                "SELECT * FROM units WHERE time <= ? ORDER BY time DESC LIMIT 1", (seconds + TIME_TOLERANCE_S,)
            ).fetchone() or conn.execute("SELECT * FROM units ORDER BY time LIMIT 1").fetchone()
            return {"match": _unit(row), "precision": f"a do {label}"}
        if offset is not None:
            row = conn.execute(
                "SELECT * FROM units WHERE offset <= ? ORDER BY offset DESC LIMIT 1", (offset,)
            ).fetchone()
            hit = row is not None and row["offset"] <= offset < row["offset"] + row["size"]
            return {"match": _unit(row) if hit else None, "precision": f"a do {label}"}
        rows = units_between(conn, start, end)
        bucket = max(1, -(-len(rows) // max_points))
        units = []
        for i in range(0, len(rows), bucket):
            group = rows[i : i + bucket]
            head, tail = group[0], group[-1]
            units.append(
                {
                    "time": head["time"],
                    "duration": tail["time"] + tail["duration"] - head["time"],
                    "offset": head["offset"],
                    "size": max(row["size"] for row in group),
                    "bytes": sum(row["size"] for row in group),
                    "count": len(group),
                    "node_id": head["node_id"],
                }
            )
        last = conn.execute("SELECT MAX(time + duration) FROM units").fetchone()[0]
        return {
            "units": units,
            "total": total,
            "in_range": len(rows),
            "bucket": bucket,
            "reduced": bucket > 1,
            "unit_label": label,
            "duration": last,
            "precision": f"a do {label}",
            "finding_spans": _finding_spans(conn),
        }
    finally:
        conn.close()


def _unit(row) -> dict | None:
    if row is None:
        return None
    return {k: row[k] for k in ("offset", "size", "time", "duration", "node_id", "kind")}


def _units_time(conn, start: int, end: int, biggest: int) -> tuple[float, float] | None:
    row = conn.execute(
        "SELECT MIN(time), MAX(time + duration) FROM units WHERE offset < ? AND offset >= ? AND offset + size > ?",
        (end, start - biggest, start),
    ).fetchone()
    return (row[0], row[1]) if row and row[0] is not None else None


def _finding_spans(conn) -> list[dict]:
    """Faixa de tempo de cada achado, pelas unidades que ele toca."""
    biggest = conn.execute("SELECT MAX(size) FROM units").fetchone()[0] or 0
    out = []
    rows = conn.execute("SELECT payload FROM findings ORDER BY idx LIMIT 500").fetchall()
    for row in rows:
        item = json.loads(row["payload"])
        for lo, size in item.get("ranges") or []:
            hit = _units_time(conn, lo, lo + size, biggest)
            if hit is None:
                # Campo fora de pacote (CRC, cabeçalho): vale o trecho do menor nó que o contém e tem pacotes.
                for node in node_at(conn, lo):
                    if node["parent_id"] is None or not node["ranges"]:
                        continue
                    start = min(r[0] for r in node["ranges"])
                    end = max(r[0] + r[1] for r in node["ranges"])
                    hit = _units_time(conn, start, end, biggest)
                    if hit is not None:
                        break
            if hit is not None:
                out.append({"code": item["code"], "severity": item["severity"], "start": hit[0], "end": hit[1], "offset": lo})
    return out


@router.get("/{evidence_id}/jobs/{job_id}")
def job_status(evidence_id: uuid.UUID, job_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    job = jobs.manager.get(job_id, str(user.id), str(evidence.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    return job.public()


@router.delete("/{evidence_id}/jobs/{job_id}")
def job_cancel(evidence_id: uuid.UUID, job_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    job = jobs.manager.get(job_id, str(user.id), str(evidence.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    jobs.manager.cancel(job)
    jobs.manager.wait(job, 2.0)
    return job.public()

@router.get("/{evidence_id}/annotations")
def annotations(evidence_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    rows = list_annotations(db, evidence.id)
    return {"annotations": [_ann(row) for row in rows]}


@router.post("/{evidence_id}/annotations")
def add_annotation(evidence_id: uuid.UUID, body: AnnotationBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _case_open(db, evidence)
    row = create_annotation(db, evidence, user.id, body.model_dump())
    return _ann(row)


@router.patch("/{evidence_id}/annotations/{thread_id}")
def patch_annotation(
    evidence_id: uuid.UUID,
    thread_id: uuid.UUID,
    body: AnnotationBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    _case_open(db, evidence)
    current = latest_thread(db, evidence.id, thread_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Marcação não encontrada")
    if body.revision is None:
        raise HTTPException(status_code=422, detail="revision obrigatória")
    try:
        row = revise_annotation(db, current, user.id, body.model_dump(), body.revision)
    except AnnotationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _ann(row)


@router.delete("/{evidence_id}/annotations/{thread_id}")
def delete_annotation(
    evidence_id: uuid.UUID,
    thread_id: uuid.UUID,
    revision: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    _case_open(db, evidence)
    current = latest_thread(db, evidence.id, thread_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Marcação não encontrada")
    try:
        row = revise_annotation(db, current, user.id, {"deleted": True}, revision)
    except AnnotationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _ann(row)


@router.post("/{evidence_id}/findings/{finding_key}/review")
def finding_review(
    evidence_id: uuid.UUID,
    finding_key: str,
    body: ReviewBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    _case_open(db, evidence)
    try:
        row = review_finding(db, evidence.id, user.id, finding_key, body.decision, body.justification)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": str(row.id), "decision": row.decision}


@router.post("/{evidence_id}/export", status_code=status.HTTP_201_CREATED)
def export_to_derivatives(
    evidence_id: uuid.UUID,
    body: ExportBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Salva um item do painel nos derivados do caso, com registro na custódia.

    O job é o da leitura do arquivo; cada derivado guarda a própria receita.
    """
    evidence = _evidence(db, evidence_id, user)
    _case_open(db, evidence)
    _ensure_intact(evidence)
    recipe = {"export_kind": body.kind}
    if body.kind in ("quadro", "bytes"):
        recipe.update(offset=body.offset, length=body.length)
    if body.kind == "campo":
        recipe["node_id"] = body.node_id
    if body.kind == "quadro" and body.template_id is not None:
        recipe["template"] = _export_template(db, body.template_id, user)
    if body.kind == "comparacao":
        if body.reference_id is None:
            raise HTTPException(status_code=422, detail="Escolha a evidência de referência")
        reference = _evidence(db, body.reference_id, user)
        if reference.case_id != evidence.case_id:
            raise HTTPException(status_code=422, detail="A referência precisa ser do mesmo caso")
        _ensure_intact(reference)
        recipe.update(reference_evidence_id=str(reference.id), reference_sha256=reference.sha256)

    try:
        rows, again = save_derivatives(db, evidence, recipe, user.id)
    except (ExportError, KsyError, FileChanged) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"derivatives": [_derivative(row) for row in rows], "already_saved": again}


def _export_template(db: Session, template_id: uuid.UUID, user: User) -> dict:
    row = template_or_404(db, template_id)
    if row is None or (row.status != "approved" and row.author_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Template não encontrado")
    if len(row.source) > MAX_TEMPLATE:
        raise HTTPException(status_code=422, detail="O template passa de 64 KB e não cabe no registro do quadro")
    # O texto vai junto: rascunho pode mudar depois, e o quadro precisa poder ser refeito.
    return {"id": str(row.id), "name": row.name, "version": row.version, "status": row.status, "sha256": row.sha256, "source": row.source}


def _derivative(row: Evidence) -> dict:
    return {"id": str(row.id), "original_filename": row.original_filename, "file_type": row.file_type, "file_size": row.file_size, "sha256": row.sha256}


@template_router.get("/templates")
def templates(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = visible_templates(db, user)
    authors = {
        row.id: row.username
        for row in db.query(User).filter(User.id.in_({r.author_id for r in rows})).all()
    } if rows else {}
    return {"templates": [_tpl(row, authors.get(row.author_id)) for row in rows]}


@template_router.get("/templates/models")
def ready_models(user: User = Depends(get_current_user)):
    """Modelos .ksy prontos. São ponto de partida, não a leitura automática do painel."""
    return {"models": list(template_models())}


@template_router.post("/templates")
def add_template(body: TemplateBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        row = create_template(db, user, body.name, body.source, body.license)
    except KsyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _tpl(row, user.username)


@template_router.post("/templates/{template_id}/validate")
def validate_template(template_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = template_or_404(db, template_id)
    if row is None or (row.author_id != user.id and user.role != "admin" and row.status != "approved"):
        raise HTTPException(status_code=404, detail="Template não encontrado")
    try:
        validate_ksy(row.source)
    except KsyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, "sha256": row.sha256, "status": row.status}


@template_router.post("/templates/{template_id}/submit")
def submit(template_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_template(db, template_id, user)
    try:
        return _tpl(submit_template(db, row, user), user.username)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@template_router.post("/templates/{template_id}/approve")
def approve(template_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = template_or_404(db, template_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Template não encontrado")
    try:
        return _tpl(approve_template(db, row, user))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@template_router.post("/templates/{template_id}/return")
def reject(template_id: uuid.UUID, body: ReturnBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = template_or_404(db, template_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Template não encontrado")
    try:
        return _tpl(return_template(db, row, user, body.reason))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@template_router.put("/templates/{template_id}")
def edit_template(template_id: uuid.UUID, body: TemplateBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_template(db, template_id, user)
    try:
        return _tpl(update_draft(db, row, user, body.name, body.source), user.username)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        # KsyError também é ValueError: texto inválido ou aprovado que não muda.
        raise HTTPException(status_code=409 if row.status == "approved" else 422, detail=str(exc)) from exc


@template_router.delete("/templates/{template_id}")
def delete_template(template_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = template_or_404(db, template_id)
    if row is None or (row.author_id != user.id and user.role != "admin" and row.status != "approved"):
        raise HTTPException(status_code=404, detail="Template não encontrado")
    try:
        return {"result": remove_template(db, row, user)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@template_router.post("/templates/{template_id}/versions")
def version(template_id: uuid.UUID, body: TemplateBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = template_or_404(db, template_id)
    if row is None or (row.author_id != user.id and user.role != "admin" and row.status != "approved"):
        raise HTTPException(status_code=404, detail="Template não encontrado")
    try:
        return _tpl(new_version(db, row, user, body.source, body.name), user.username)
    except (KsyError, PermissionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{evidence_id}/templates/{template_id}/apply")
def apply(evidence_id: uuid.UUID, template_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    row = template_or_404(db, template_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Template não encontrado")
    if row.status != "approved" and row.author_id != user.id and user.role != "admin":
        raise HTTPException(status_code=404, detail="Template não encontrado")
    try:
        applied = apply_template_isolated(evidence.file_path, row.source)
    except KsyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    banner = None if row.status == "approved" else "não aprovado"
    return {
        "banner": banner,
        "nodes": applied["nodes"],
        "findings": applied["findings"],
        "partial": applied["partial"],
        "stop_reason": applied["stop_reason"],
        "sha256": row.sha256,
        "version": row.version,
    }


def _owned_template(db, template_id, user) -> HexTemplate:
    row = template_or_404(db, template_id)
    if row is None or (row.author_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Template não encontrado")
    return row


def _ann(row) -> dict:
    return {
        "id": str(row.id),
        "thread_id": str(row.thread_id),
        "ranges": row.ranges,
        "title": row.title,
        "note": row.note,
        "color": row.color,
        "nature": row.nature,
        "revision": row.revision,
        "version": row.version,
        "deleted": row.deleted_at is not None,
    }


def _tpl(row: HexTemplate, author: str | None = None) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "version": row.version,
        "sha256": row.sha256,
        "status": row.status,
        "source": row.source,
        "license": row.license,
        "previous_id": str(row.previous_id) if row.previous_id else None,
        "author_id": str(row.author_id),
        "author": author,
        "reviewed_by": str(row.reviewed_by) if row.reviewed_by else None,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "review_note": row.review_note,
        "banner": None if row.status == "approved" else "não aprovado",
    }
