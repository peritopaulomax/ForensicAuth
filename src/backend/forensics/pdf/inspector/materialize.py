"""Materializa exports do Inspetor PDF no result_dir do job (antes de promover a derivado)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from forensics.pdf.inspector import forensics as fx
from forensics.pdf.inspector.document import PdfOpenError

STATIC_KINDS = frozenset({"report", "bootstrap"})
OBJECT_KINDS = frozenset(
    {
        "object_text",
        "object_stored",
        "stream_raw",
        "stream_decoded",
        "inline_stored",
        "inline_png",
    }
)
REVISION_PAGE_KINDS = frozenset(
    {"revision_page_diff", "revision_page_trio", "revision_page_overlay"}
)
PAINT_FLOW_KINDS = frozenset({"paint_flow_json", "paint_flow_png"})
HIDDEN_KINDS = frozenset(
    {"hidden_json", "hidden_overlay_png", "hidden_reconstruct_png"}
)
ALL_KINDS = (
    STATIC_KINDS
    | OBJECT_KINDS
    | frozenset({"revision"})
    | REVISION_PAGE_KINDS
    | PAINT_FLOW_KINDS
    | HIDDEN_KINDS
)

# Artefatos canônicos do job (não promover o arquivo original — cópia em exports/).
JOB_STATIC_SOURCES = {
    "report": "inspector_report.json",
    "bootstrap": "inspector_bootstrap.json",
}


def export_filename(
    kind: str,
    *,
    num: int | None = None,
    gen: int = 0,
    section: int | None = None,
    revision: int | None = None,
    inline_index: int | None = None,
    revision_before: int | None = None,
    revision_after: int | None = None,
    page_index: int | None = None,
) -> str:
    if kind in JOB_STATIC_SOURCES:
        return f"exports/{JOB_STATIC_SOURCES[kind]}"
    if kind == "revision":
        if revision is None:
            raise PdfOpenError("revision é obrigatório para export_kind=revision")
        return f"exports/revisao-{revision}.pdf"
    if kind in REVISION_PAGE_KINDS:
        if revision_before is None or revision_after is None or page_index is None:
            raise PdfOpenError(
                "revision_before, revision_after e page_index são obrigatórios"
            )
        page = page_index + 1
        if kind == "revision_page_diff":
            suffix = "diff"
        elif kind == "revision_page_overlay":
            suffix = "overlay"
        else:
            suffix = "trio"
        return f"exports/revisao-{revision_before}-{revision_after}-p{page}-{suffix}.png"
    if kind in PAINT_FLOW_KINDS:
        if page_index is None:
            raise PdfOpenError("page_index é obrigatório para export_kind=paint_flow_*")
        page = page_index + 1
        if kind == "paint_flow_json":
            return f"exports/paint-flow-p{page}.json"
        return f"exports/paint-flow-p{page}.png"
    if kind in HIDDEN_KINDS:
        if page_index is None:
            raise PdfOpenError("page_index é obrigatório para export_kind=hidden_*")
        page = page_index + 1
        if kind == "hidden_json":
            return f"exports/oculto-p{page}.json"
        if kind == "hidden_overlay_png":
            return f"exports/oculto-p{page}-overlay.png"
        return f"exports/oculto-p{page}-reconstrucao.png"
    if kind in {"inline_stored", "inline_png"}:
        if inline_index is None:
            raise PdfOpenError(f"inline_index é obrigatório para export_kind={kind}")
        if kind == "inline_png":
            return f"exports/inline-{inline_index}.png"
        return f"exports/inline-{inline_index}-derivado.bin"
    if num is None:
        raise PdfOpenError(f"num é obrigatório para export_kind={kind}")
    suffix = f"-xref-{section}" if section is not None else ""
    if kind == "object_text":
        return f"exports/objeto-{num}-{gen}.txt"
    if kind == "object_stored":
        return f"exports/objeto-{num}-{gen}{suffix}-gravado.bin"
    if kind == "stream_raw":
        return f"exports/objeto-{num}-{gen}{suffix}-stream-gravado.bin"
    if kind == "stream_decoded":
        return f"exports/objeto-{num}-{gen}-stream-decodificado.bin"
    raise PdfOpenError(f"export_kind desconhecido: {kind}")


def produce_bytes(
    doc: Any,
    kind: str,
    *,
    num: int | None = None,
    gen: int = 0,
    section: int | None = None,
    revision: int | None = None,
    inline_index: int | None = None,
    revision_before: int | None = None,
    revision_after: int | None = None,
    page_index: int | None = None,
    password: str = "",
) -> bytes:
    if kind == "object_text":
        return doc.object_text(num, gen).encode("utf-8")
    if kind == "object_stored":
        payload = doc.stored_bytes(num, gen, section)
        if payload is None:
            raise PdfOpenError("A xref gravada não tem um deslocamento para este objeto.")
        return payload
    if kind == "stream_raw":
        return doc.raw_stream_bytes(num, gen, section)
    if kind == "stream_decoded":
        return doc.decoded_stream_bytes(num, gen)
    if kind == "inline_stored":
        return doc.inline_stored(inline_index)
    if kind == "inline_png":
        try:
            return doc.inline_png(inline_index)
        except Exception as exc:  # noqa: BLE001
            raise PdfOpenError(
                f"Não foi possível renderizar a imagem inline {inline_index} como PNG: {exc}"
            ) from exc
    if kind == "revision":
        if revision is None:
            raise PdfOpenError("revision é obrigatório")
        return fx.revision(doc, revision)
    if kind in REVISION_PAGE_KINDS:
        from forensics.pdf.inspector.revision_visual import (
            map_changed_objects_to_pages,
            render_revision_diff_png,
            render_revision_object_overlay_png,
            render_revision_trio_png,
        )

        if revision_before is None or revision_after is None or page_index is None:
            raise PdfOpenError(
                "revision_before, revision_after e page_index são obrigatórios"
            )
        before = fx.revision(doc, revision_before)
        after = fx.revision(doc, revision_after)
        if kind == "revision_page_diff":
            return render_revision_diff_png(
                before, after, page_index, password=password or ""
            )
        if kind == "revision_page_overlay":
            object_diff = fx.compare_revisions(doc, revision_before, revision_after)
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
            return png
        return render_revision_trio_png(
            before, after, page_index, password=password or ""
        )
    if kind in PAINT_FLOW_KINDS:
        from forensics.pdf.inspector.paint_flow import (
            analyze_page_paint_flow,
            render_paint_flow_overlay_png,
        )

        if page_index is None:
            raise PdfOpenError("page_index é obrigatório")
        data = getattr(doc, "data", None)
        if not isinstance(data, (bytes, bytearray)):
            raise PdfOpenError("Documento sem bytes para paint_flow")
        pwd = password or getattr(doc, "password", "") or ""
        if kind == "paint_flow_json":
            analysis = analyze_page_paint_flow(data, page_index, password=pwd)
            return json.dumps(analysis, ensure_ascii=False, indent=2).encode(
                "utf-8", "backslashreplace"
            )
        png, _analysis = render_paint_flow_overlay_png(
            data, page_index, password=pwd
        )
        return png
    if kind in HIDDEN_KINDS:
        from forensics.pdf.inspector.hidden import (
            analyze_page_hidden,
            render_hidden_overlay_png,
            render_hidden_reconstruct_png,
        )

        if page_index is None:
            raise PdfOpenError("page_index é obrigatório")
        data = getattr(doc, "data", None)
        if not isinstance(data, (bytes, bytearray)):
            raise PdfOpenError("Documento sem bytes para hidden")
        pwd = password or getattr(doc, "password", "") or ""
        if kind == "hidden_json":
            analysis = analyze_page_hidden(data, page_index, password=pwd)
            return json.dumps(analysis, ensure_ascii=False, indent=2).encode(
                "utf-8", "backslashreplace"
            )
        if kind == "hidden_overlay_png":
            png, _analysis = render_hidden_overlay_png(
                data, page_index, password=pwd
            )
            return png
        png, _analysis = render_hidden_reconstruct_png(
            data, page_index, password=pwd
        )
        return png
    if kind == "report":
        return json.dumps(fx.report(doc), ensure_ascii=False, indent=2).encode(
            "utf-8", "backslashreplace"
        )
    raise PdfOpenError(f"export_kind não produz bytes via Document: {kind}")


def materialize_to_job(
    result_dir: Path,
    *,
    kind: str,
    doc: Any | None = None,
    num: int | None = None,
    gen: int = 0,
    section: int | None = None,
    revision: int | None = None,
    inline_index: int | None = None,
    revision_before: int | None = None,
    revision_after: int | None = None,
    page_index: int | None = None,
    password: str = "",
) -> dict[str, Any]:
    """Grava o artefato em ``result_dir/exports/`` (cópia) e retorna filename + hashes.

    Bootstrap/report canônicos do job permanecem intactos; a promoção remove só a cópia.
    """
    if kind not in ALL_KINDS:
        raise PdfOpenError(f"export_kind desconhecido: {kind}")

    filename = export_filename(
        kind,
        num=num,
        gen=gen,
        section=section,
        revision=revision,
        inline_index=inline_index,
        revision_before=revision_before,
        revision_after=revision_after,
        page_index=page_index,
    )
    dest = result_dir / filename
    dest.parent.mkdir(parents=True, exist_ok=True)

    if kind in JOB_STATIC_SOURCES:
        source_name = JOB_STATIC_SOURCES[kind]
        source = result_dir / source_name
        if kind == "bootstrap":
            if not source.is_file():
                raise PdfOpenError("inspector_bootstrap.json não encontrado no job")
            data = source.read_bytes()
        elif source.is_file() and doc is None:
            data = source.read_bytes()
        else:
            if doc is None:
                raise PdfOpenError("Documento necessário para regenerar o relatório")
            data = produce_bytes(doc, "report")
        dest.write_bytes(data)
    else:
        if doc is None:
            raise PdfOpenError("Documento necessário para materializar este export")
        data = produce_bytes(
            doc,
            kind,
            num=num,
            gen=gen,
            section=section,
            revision=revision,
            inline_index=inline_index,
            revision_before=revision_before,
            revision_after=revision_after,
            page_index=page_index,
            password=password,
        )
        dest.write_bytes(data)

    digests = {
        "sha256": hashlib.sha256(data).hexdigest(),
        "sha512": hashlib.sha512(data).hexdigest(),
        "bytes": len(data),
    }
    return {"artifact_filename": filename, **digests}
