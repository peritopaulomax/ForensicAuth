"""API on-demand do Inspetor PDF (evidência do caso, somente leitura)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.dependencies import get_current_user
from forensics.pdf.inspector import forensics as fx
from forensics.pdf.inspector.document import PdfOpenError
from forensics.pdf.inspector.materialize import ALL_KINDS, materialize_to_job
from forensics.pdf.inspector.session import get_document
from forensics.pdf.run_pdf_inspector import build_bootstrap
from models.user import User
from services.case_access import CaseAccessError, get_accessible_evidence, get_accessible_job
from services.job_service import build_job_result_dir

router = APIRouter()


class MaterializeRequest(BaseModel):
    job_id: uuid.UUID
    export_kind: str = Field(..., description="object_text|object_stored|stream_raw|…")
    password: str = ""
    num: Optional[int] = None
    gen: int = 0
    section: Optional[int] = None
    revision: Optional[int] = None
    inline_index: Optional[int] = None
    revision_before: Optional[int] = None
    revision_after: Optional[int] = None
    page_index: Optional[int] = None


def _evidence_or_404(db: Session, evidence_id: uuid.UUID, user: User):
    try:
        return get_accessible_evidence(db, evidence_id, user)
    except CaseAccessError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


def _doc(evidence, password: str = ""):
    try:
        return get_document(str(evidence.id), evidence.file_path, password or "")
    except PdfOpenError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Falha ao abrir o PDF: {exc}",
        ) from exc


def _json(payload: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content=json.loads(json.dumps(payload, ensure_ascii=False, default=str)),
        status_code=status_code,
    )


def _hashed_bytes(document, data: bytes, filename: str, media_type: str) -> Response:
    digests = fx.hashes(data)
    document.exports.append(
        {"Artefato": filename, "Bytes": len(data), **digests}
    )
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        **{f"X-{k}": v for k, v in digests.items()},
    }
    return Response(content=data, media_type=media_type, headers=headers)


@router.get("/{evidence_id}/bootstrap")
def get_bootstrap(
    evidence_id: uuid.UUID,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        payload = build_bootstrap(doc)
        payload["warnings"] = list(doc.warnings)
    return _json(payload)


@router.get("/{evidence_id}/xref")
def get_xref(
    evidence_id: uuid.UUID,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json({"rows": doc.xref()})


@router.get("/{evidence_id}/search")
def search_doc(
    evidence_id: uuid.UUID,
    q: str = Query(""),
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json({"hits": doc.search(q)})


@router.get("/{evidence_id}/page/{index}")
def page_detail(
    evidence_id: uuid.UUID,
    index: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json(doc.page_detail(index))


@router.get("/{evidence_id}/page/{index}/paint-flow")
def page_paint_flow(
    evidence_id: uuid.UUID,
    index: int,
    password: str = Query(""),
    view: str = Query("layers", pattern="^(layers|grouped|raw)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Fluxo de desenho da página (camadas por padrão; grouped|raw alternativos)."""
    from forensics.pdf.inspector.paint_flow import analyze_page_paint_flow

    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    try:
        with doc.pdf.lock():
            data = doc.data
            pwd = doc.password or password or ""
        out = analyze_page_paint_flow(data, index, password=pwd, view=view)
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _json(out)


@router.get("/{evidence_id}/page/{index}/paint-flow.png")
def page_paint_flow_png(
    evidence_id: uuid.UUID,
    index: int,
    password: str = Query(""),
    view: str = Query("layers", pattern="^(layers|grouped|raw)$"),
    visible: str | None = Query(
        None,
        description="Ords a desenhar, separados por vírgula. Omitir=todas; vazio=só página.",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PNG overlay numerado do fluxo de desenho da página."""
    from forensics.pdf.inspector.paint_flow import (
        parse_visible_ords,
        render_paint_flow_overlay_png,
    )

    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    try:
        with doc.pdf.lock():
            data = doc.data
            pwd = doc.password or password or ""
        png, _analysis = render_paint_flow_overlay_png(
            data,
            index,
            password=pwd,
            view=view,
            visible_ords=parse_visible_ords(visible),
        )
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{evidence_id}/page/{index}/hidden")
def page_hidden(
    evidence_id: uuid.UUID,
    index: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Conteúdo oculto / pouco aparente da página."""
    from forensics.pdf.inspector.hidden import analyze_page_hidden

    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    try:
        with doc.pdf.lock():
            data = doc.data
            pwd = doc.password or password or ""
        out = analyze_page_hidden(data, index, password=pwd)
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _json(out)


@router.get("/{evidence_id}/page/{index}/hidden.png")
def page_hidden_png(
    evidence_id: uuid.UUID,
    index: int,
    password: str = Query(""),
    mode: str = Query("overlay", pattern="^(overlay|reconstruct)$"),
    visible: str | None = Query(
        None,
        description="Ords a desenhar, separados por vírgula. Omitir=todas; vazio=só página.",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PNG: overlay de caixas ou reconstrução forçada do conteúdo oculto."""
    from forensics.pdf.inspector.hidden import (
        parse_visible_ords,
        render_hidden_overlay_png,
        render_hidden_reconstruct_png,
    )

    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    try:
        with doc.pdf.lock():
            data = doc.data
            pwd = doc.password or password or ""
        ords = parse_visible_ords(visible)
        if mode == "reconstruct":
            png, _analysis = render_hidden_reconstruct_png(
                data, index, password=pwd, visible_ords=ords
            )
        else:
            png, _analysis = render_hidden_overlay_png(
                data, index, password=pwd, visible_ords=ords
            )
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{evidence_id}/object/{num}/{gen}")
def object_view(
    evidence_id: uuid.UUID,
    num: int,
    gen: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json(doc.object_view(num, gen))


@router.get("/{evidence_id}/object/{num}/{gen}/{kind}")
def object_export(
    evidence_id: uuid.UUID,
    num: int,
    gen: int,
    kind: str,
    section: Optional[int] = Query(None),
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    suffix = f"-xref-{section}" if section is not None else ""
    with doc.pdf.lock():
        try:
            if kind == "image":
                data, content_type = doc.image_bytes(num, gen)
                return Response(content=data, media_type=content_type)
            if kind == "stored":
                payload = doc.stored_bytes(num, gen, section)
                if payload is None:
                    raise PdfOpenError("A xref gravada não tem um deslocamento para este objeto.")
                return _hashed_bytes(
                    doc, payload, f"objeto-{num}-{gen}{suffix}-gravado.bin", "application/octet-stream"
                )
            if kind == "raw":
                return _hashed_bytes(
                    doc,
                    doc.raw_stream_bytes(num, gen, section),
                    f"objeto-{num}-{gen}{suffix}-stream-gravado.bin",
                    "application/octet-stream",
                )
            if kind == "decoded":
                return _hashed_bytes(
                    doc,
                    doc.decoded_stream_bytes(num, gen),
                    f"objeto-{num}-{gen}-stream-decodificado.bin",
                    "application/octet-stream",
                )
            if kind in {"stream", "dump"}:
                text = doc.object_text(num, gen).encode("utf-8")
                return _hashed_bytes(doc, text, f"objeto-{num}-{gen}.txt", "text/plain; charset=utf-8")
        except PdfOpenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise HTTPException(status_code=404, detail="Exportação não encontrada")


@router.get("/{evidence_id}/hex")
def hex_page(
    evidence_id: uuid.UUID,
    offset: int = Query(0),
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        try:
            return _json(fx.hex_page(doc, offset))
        except PdfOpenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{evidence_id}/analysis/{key}")
def analysis(
    evidence_id: uuid.UUID,
    key: str,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if key not in fx.ANALYSES:
        raise HTTPException(status_code=404, detail="Análise desconhecida")
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        title, fn = fx.ANALYSES[key]
        return _json({"title": title, "key": key, "result": fn(doc)})


@router.get("/{evidence_id}/report")
def report(
    evidence_id: uuid.UUID,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        payload = json.dumps(fx.report(doc), ensure_ascii=False, indent=2).encode(
            "utf-8", "backslashreplace"
        )
        return _hashed_bytes(doc, payload, "relatorio.json", "application/json")


@router.get("/{evidence_id}/revision/{rev}")
def revision(
    evidence_id: uuid.UUID,
    rev: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        try:
            return _hashed_bytes(
                doc, fx.revision(doc, rev), f"revisao-{rev}.pdf", "application/pdf"
            )
        except PdfOpenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{evidence_id}/diff/{a}/{b}")
def diff_revisions(
    evidence_id: uuid.UUID,
    a: int,
    b: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Diff lógico de objetos (painel técnico). Preferir /visual para páginas."""
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json(fx.compare_revisions(doc, a, b))


@router.get("/{evidence_id}/diff/{a}/{b}/visual")
def diff_revisions_visual(
    evidence_id: uuid.UUID,
    a: int,
    b: int,
    mode: str = Query("pixel", pattern="^(pixel|object)$"),
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Páginas alteradas: ``pixel`` (raster) ou ``object`` (objetos→páginas→raster)."""
    from forensics.pdf.inspector.revision_visual import (
        summarize_object_driven_revision_diff,
        summarize_visual_revision_diff,
    )

    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        try:
            before = fx.revision(doc, a)
            after = fx.revision(doc, b)
            object_diff = fx.compare_revisions(doc, a, b)
        except PdfOpenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        if mode == "object":
            summary = summarize_object_driven_revision_diff(
                before, after, object_diff, password=password or ""
            )
        else:
            summary = summarize_visual_revision_diff(
                before, after, password=password or ""
            )
            summary["mode"] = "pixel"
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    summary["revision_before"] = a
    summary["revision_after"] = b
    summary["object_diff"] = object_diff
    return _json(summary)


@router.get("/{evidence_id}/diff/{a}/{b}/page/{page_index}")
def diff_revision_page_image(
    evidence_id: uuid.UUID,
    a: int,
    b: int,
    page_index: int,
    side: str = Query("before", pattern="^(before|after|diff|overlay)$"),
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PNG: before / after / máscara pixel (diff) / overlay por bbox de objetos."""
    from forensics.pdf.inspector.revision_visual import (
        map_changed_objects_to_pages,
        render_revision_diff_png,
        render_revision_object_overlay_png,
        render_revision_page_png,
    )

    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        try:
            before = fx.revision(doc, a)
            after = fx.revision(doc, b)
            object_diff = (
                fx.compare_revisions(doc, a, b) if side == "overlay" else None
            )
        except PdfOpenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        if side == "before":
            png = render_revision_page_png(before, page_index, password=password or "")
        elif side == "after":
            png = render_revision_page_png(after, page_index, password=password or "")
        elif side == "overlay":
            changes = (object_diff or {}).get("Alterações por objeto") or {}
            mapping = map_changed_objects_to_pages(
                before,
                after,
                set(changes.keys()),
                password=password or "",
            )
            objs = mapping["page_hits"].get(str(page_index)) or list(changes.keys())
            png, _boxes = render_revision_object_overlay_png(
                before, after, page_index, objs, password=password or ""
            )
        else:
            png = render_revision_diff_png(
                before, after, page_index, password=password or ""
            )
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{evidence_id}/entry/{section}/{slot}")
def entry_view(
    evidence_id: uuid.UUID,
    section: int,
    slot: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        try:
            return _json(fx.entry_view(doc, section, slot))
        except PdfOpenError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{evidence_id}/images.zip")
def images_zip(
    evidence_id: uuid.UUID,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _hashed_bytes(doc, doc.images_zip(), "imagens.zip", "application/zip")


@router.get("/{evidence_id}/inline/{index}")
def inline_view(
    evidence_id: uuid.UUID,
    index: int,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json(doc.inline_view(index))


@router.get("/{evidence_id}/inline/{index}/{kind}")
def inline_export(
    evidence_id: uuid.UUID,
    index: int,
    kind: str,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        if kind == "image":
            return Response(content=doc.inline_png(index), media_type="image/png")
        if kind == "stored":
            return _hashed_bytes(
                doc,
                doc.inline_stored(index),
                f"inline-{index}-derivado.bin",
                "application/octet-stream",
            )
    raise HTTPException(status_code=404, detail="Exportação inline não encontrada")


@router.get("/{evidence_id}/warnings")
def warnings(
    evidence_id: uuid.UUID,
    password: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    evidence = _evidence_or_404(db, evidence_id, current_user)
    doc = _doc(evidence, password)
    with doc.pdf.lock():
        return _json({"warnings": list(doc.warnings)})


@router.post("/{evidence_id}/materialize")
def materialize(
    evidence_id: uuid.UUID,
    body: MaterializeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Grava export no result_dir do job para promoção via /evidences/derivatives."""
    if body.export_kind not in ALL_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"export_kind inválido. Use um de: {', '.join(sorted(ALL_KINDS))}",
        )

    evidence = _evidence_or_404(db, evidence_id, current_user)
    try:
        job = get_accessible_job(db, body.job_id, current_user)
    except CaseAccessError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if job.evidence_id != evidence.id:
        raise HTTPException(status_code=400, detail="job_id não pertence a esta evidência")
    if job.technique != "pdf_inspector":
        raise HTTPException(status_code=400, detail="Job não é pdf_inspector")
    if job.status != "completed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job ainda não completado")

    settings = get_settings()
    result_dir = build_job_result_dir(
        settings.RESULTS_DIR, evidence.case_id, evidence.id, job.id
    )
    results_root = Path(settings.RESULTS_DIR).resolve()
    if not result_dir.resolve().is_relative_to(results_root):
        raise HTTPException(status_code=403, detail="Acesso negado")
    result_dir.mkdir(parents=True, exist_ok=True)

    if body.export_kind == "bootstrap":
        needs_doc = False
    elif body.export_kind == "report":
        needs_doc = not (result_dir / "inspector_report.json").is_file()
    else:
        needs_doc = True

    doc = _doc(evidence, body.password) if needs_doc else None
    common = dict(
        kind=body.export_kind,
        num=body.num,
        gen=body.gen,
        section=body.section,
        revision=body.revision,
        inline_index=body.inline_index,
        revision_before=body.revision_before,
        revision_after=body.revision_after,
        page_index=body.page_index,
        password=body.password or "",
    )
    try:
        if doc is not None:
            with doc.pdf.lock():
                out = materialize_to_job(result_dir, doc=doc, **common)
        else:
            out = materialize_to_job(result_dir, doc=None, **common)
    except PdfOpenError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=500, detail=f"Falha ao materializar: {exc}"
        ) from exc

    return _json(out)
