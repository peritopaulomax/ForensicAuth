"""API somente leitura do painel hexadecimal, com ACL do caso."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.dependencies import get_current_user
from forensics.binary_map.compare import compare_aligned, compare_bytes
from forensics.binary_map.engine import build_and_store
from forensics.binary_map.identify import identify
from forensics.binary_map.index_store import children, index_path, meta, node_at, open_index
from forensics.binary_map.patterns import constant_runs, identical_blocks, periodicity
from forensics.binary_map.search import (
    SearchError,
    parse_hex_pattern,
    parse_structural,
    search_bytes,
    search_number,
    search_regex,
    search_text,
)
from forensics.binary_map.source import ByteSource
from forensics.binary_map.stats import byte_classes, entropy_blocks, histogram
from forensics.binary_map.templates.isolated import apply_template_isolated
from forensics.binary_map.templates.ksy import KsyError, validate_ksy
from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.proof import proof_text, write_png
from forensics.binary_map.values import inspect_at, scan_dates
from models.case import Case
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
from services.hex_template_service import (
    approve_template,
    create_template,
    new_version,
    return_template,
    submit_template,
    template_or_404,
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


class CompareBody(BaseModel):
    reference_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    mode: str = "aligned"


class PatternBody(BaseModel):
    kind: str = "identical"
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


def _ensure_intact(evidence, index_meta: dict | None = None) -> None:
    path = Path(evidence.file_path)
    if not path.is_file():
        raise HTTPException(status_code=409, detail="O arquivo mudou desde a verificação. Execute a verificação forense")
    if path.stat().st_size != int(evidence.file_size):
        raise HTTPException(status_code=409, detail="O arquivo mudou desde a verificação. Execute a verificação forense")
    if index_meta and index_meta.get("mtime") is not None:
        if abs(path.stat().st_mtime - float(index_meta["mtime"])) > 1e-3:
            raise HTTPException(status_code=409, detail="O arquivo mudou desde a verificação. Execute a verificação forense")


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
    return {
        "evidence_id": str(evidence.id),
        "filename": evidence.original_filename,
        "file_size": evidence.file_size,
        "sha256": evidence.sha256,
        "format": detected["format"],
        "index_ready": index is not None,
        "readonly": True,
    }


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
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    payload = build_and_store(evidence.file_path, get_settings().RESULTS_DIR, str(evidence.id), evidence.original_filename)
    return {"index_ready": True, "format": payload["format"], "coverage": payload["coverage_summary"]}


@router.get("/{evidence_id}/nodes")
def nodes(
    evidence_id: uuid.UUID,
    parent: int | None = None,
    cursor: int = 0,
    limit: int = 500,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    conn, _info = _require_index(evidence)
    try:
        return {"nodes": children(conn, parent, cursor, limit)}
    finally:
        conn.close()


@router.get("/{evidence_id}/nodes/at")
def nodes_at(evidence_id: uuid.UUID, offset: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    if offset < 0 or offset >= evidence.file_size:
        raise HTTPException(status_code=416, detail="Posição fora do arquivo")
    conn, _info = _require_index(evidence)
    try:
        return {"path": node_at(conn, offset)}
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
        import json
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
    if length > 4096:
        raise HTTPException(status_code=422, detail="Trecho maior que o permitido")
    conn, _info = _require_index(evidence)
    try:
        path = node_at(conn, offset)
        return {"offset": offset, "length": length, "fields": path[:20]}
    finally:
        conn.close()


@router.get("/{evidence_id}/stats")
def stats(
    evidence_id: uuid.UUID,
    offset: int = 0,
    length: int | None = None,
    block: int = 4096,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    span = evidence.file_size - offset if length is None else length
    if span > 64 * 1024 * 1024 and length is not None:
        raise HTTPException(status_code=422, detail="Seleção maior que 64 MB exige job")
    # estatística do arquivo inteiro pode ser pedida; para 5 GB o job é o caminho.
    # Aqui limitamos a 64 MB sob demanda, como a spec.
    span = min(span, 64 * 1024 * 1024)
    with ByteSource(evidence.file_path) as src:
        hist = histogram(src, offset, span)
        ent = entropy_blocks(src, offset, min(span, 1024 * 1024), block)
    hist["classes"] = byte_classes(hist["counts"])
    return {"histogram": hist, "entropy": ent, "partial": span < (evidence.file_size - offset)}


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
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    length = body.length if body.length is not None else evidence.file_size - body.offset
    try:
        with ByteSource(evidence.file_path) as src:
            if body.mode == "hex":
                return search_bytes(src, parse_hex_pattern(body.pattern), body.offset, length)
            if body.mode == "text":
                return search_text(src, body.pattern, body.encoding, body.offset, length, body.ignore_case)
            if body.mode == "regex":
                return search_regex(src, body.pattern, body.offset, length)
            if body.mode == "number":
                raw = body.value
                if raw is None:
                    text = body.pattern.strip().lower()
                    try:
                        raw = int(text, 16) if text.startswith("0x") else int(text, 10)
                    except ValueError as exc:
                        raise SearchError("número inválido") from exc
                return search_number(src, raw, body.width, body.endian, body.offset, length)
            if body.mode == "structural":
                return _structural(evidence, body.pattern)
    except SearchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    raise HTTPException(status_code=422, detail="modo de busca desconhecido")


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
    with ByteSource(evidence.file_path) as src:
        if body.kind == "constant":
            return {"runs": constant_runs(src)}
        if body.kind == "periodicity":
            return periodicity(src, 0, min(src.size, 1024 * 1024))
        return {"blocks": identical_blocks(src, block=body.block)}


@router.post("/{evidence_id}/compare")
def compare(evidence_id: uuid.UUID, body: CompareBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _ensure_intact(evidence)
    if len(body.reference_ids) > 10:
        raise HTTPException(status_code=422, detail="A comparação aceita no máximo 10 padrões")
    results = []
    with ByteSource(evidence.file_path) as questioned:
        for ref_id in body.reference_ids:
            ref = _evidence(db, ref_id, user)
            _ensure_intact(ref)
            with ByteSource(ref.file_path) as reference:
                if body.mode == "bytes":
                    results.append({"reference_id": str(ref_id), "result": compare_bytes(questioned, reference)})
                else:
                    results.append({"reference_id": str(ref_id), "result": compare_aligned(questioned, reference)})
    return {"comparisons": results}


@router.get("/{evidence_id}/time")
def time_map(
    evidence_id: uuid.UUID,
    seconds: float | None = None,
    offset: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    evidence = _evidence(db, evidence_id, user)
    conn, _info = _require_index(evidence)
    try:
        rows = conn.execute("SELECT offset, seconds, precision FROM times ORDER BY seconds").fetchall()
        marks = [dict(row) for row in rows]
        if not marks:
            return {"marks": [], "precision": "este formato não tem mapa de tempo neste leitor"}
        if seconds is not None:
            chosen = min(marks, key=lambda item: abs(item["seconds"] - seconds))
            return {"match": chosen, "precision": chosen["precision"]}
        if offset is not None:
            chosen = min(marks, key=lambda item: abs(item["offset"] - offset))
            return {"match": chosen, "precision": chosen["precision"]}
        return {"marks": marks[:500]}
    finally:
        conn.close()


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


@router.post("/{evidence_id}/materialize")
def materialize(evidence_id: uuid.UUID, offset: int = 0, length: int = 256, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    evidence = _evidence(db, evidence_id, user)
    _case_open(db, evidence)
    length = min(length, 4096)
    with ByteSource(evidence.file_path) as src:
        data = src.read(offset, length)
    text = proof_text(
        filename=evidence.original_filename,
        sha256=evidence.sha256,
        offset=offset,
        data=data,
        reader_version=READER_BUNDLE_VERSION,
        truncated=offset > 0 or offset + len(data) < evidence.file_size,
    )
    out_dir = Path(get_settings().RESULTS_DIR) / "hex-proof" / str(evidence.id)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"quadro-{offset}-{len(data)}.txt"
    png = out_dir / f"quadro-{offset}-{len(data)}.png"
    out.write_text(text, encoding="utf-8")
    write_png(png, text)
    return {
        "path": str(out),
        "png": str(png),
        "text": text,
        "sha256": evidence.sha256,
        "offset": offset,
        "length": len(data),
        "reader_version": READER_BUNDLE_VERSION,
        "template": "nenhum",
        "template_version": "nenhum",
    }


@template_router.get("/templates")
def templates(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = visible_templates(db, user)
    return {"templates": [_tpl(row) for row in rows]}


@template_router.post("/templates")
def add_template(body: TemplateBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        row = create_template(db, user, body.name, body.source, body.license)
    except KsyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _tpl(row)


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
        return _tpl(submit_template(db, row, user))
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


@template_router.post("/templates/{template_id}/versions")
def version(template_id: uuid.UUID, body: TemplateBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = _owned_template(db, template_id, user)
    try:
        return _tpl(new_version(db, row, user, body.source))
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


def _tpl(row: HexTemplate) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "version": row.version,
        "sha256": row.sha256,
        "status": row.status,
        "author_id": str(row.author_id),
        "reviewed_by": str(row.reviewed_by) if row.reviewed_by else None,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "review_note": row.review_note,
        "banner": None if row.status == "approved" else "não aprovado",
    }
