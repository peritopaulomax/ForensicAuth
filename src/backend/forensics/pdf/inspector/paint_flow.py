"""Fluxo de desenho por página (ordem de paint do content stream).

Segmentação mecânica + localização sequencial (texttrace/Do) + visões:
raw | grouped | layers (camadas de construção, síntese tipo Tabela 5).
Rótulos são sugestão editável, não conclusão.
"""

from __future__ import annotations

import io
import re
from collections import defaultdict, deque
from typing import Any

import pikepdf
import pymupdf
from PIL import Image, ImageDraw, ImageFont

from forensics.pdf.inspector.document import PdfOpenError
from forensics.pdf.inspector.visual import _MUPDF_LOCK

DEFAULT_DPI = 72
TEXT_OPS = frozenset({"Tj", "TJ", "'", '"'})
PAINT_OPS = frozenset({"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"})
MAX_SAMPLE_CHARS = 100
MAX_RAW_RUNS_IN_RESPONSE = 200

_RUN_PALETTE = [
    (220, 40, 40),
    (230, 140, 20),
    (40, 120, 200),
    (40, 160, 90),
    (140, 60, 180),
    (200, 80, 140),
    (80, 140, 160),
    (160, 120, 40),
]


def _is_touchup(operands: Any, op: str) -> bool:
    if op not in ("MP", "DP", "BMC", "BDC") or not operands:
        return False
    return "touchup" in str(operands[0]).lower()


def _open_pike(data: bytes, password: str = "") -> pikepdf.Pdf:
    try:
        return pikepdf.open(io.BytesIO(data), password=password or "")
    except pikepdf.PasswordError as exc:
        raise PdfOpenError("Senha inválida ou necessária.") from exc
    except Exception as exc:  # noqa: BLE001
        raise PdfOpenError(f"Falha ao abrir PDF (pikepdf): {exc}") from exc


def _open_mupdf(data: bytes, password: str = "") -> pymupdf.Document:
    pdf = pymupdf.open(stream=data, filetype="pdf")
    if pdf.needs_pass:
        if not pdf.authenticate(password or ""):
            pdf.close()
            raise PdfOpenError("Senha inválida ou necessária (PyMuPDF).")
    return pdf


def _text_sample(operands: Any, op: str) -> str:
    try:
        if op in {"Tj", "'", '"'} and operands:
            raw = operands[0]
            if isinstance(raw, (bytes, bytearray)):
                return raw.decode("latin-1", errors="replace")[:MAX_SAMPLE_CHARS]
            return str(raw)[:MAX_SAMPLE_CHARS]
        if op == "TJ" and operands:
            parts: list[str] = []
            for item in operands[0]:
                if isinstance(item, (bytes, bytearray)):
                    parts.append(item.decode("latin-1", errors="replace"))
                elif isinstance(item, str):
                    parts.append(item)
            return "".join(parts)[:MAX_SAMPLE_CHARS]
    except Exception:
        return ""
    return ""


def _xobject_kind(resources: Any, name: str) -> tuple[str, str]:
    try:
        xos = resources.get("/XObject") if resources is not None else None
        if xos is None:
            return "xobject", ""
        key = name if str(name).startswith("/") else f"/{name}"
        obj = xos.get(key) or xos.get(name)
        if obj is None:
            return "xobject", ""
        subtype = str(obj.get("/Subtype", "")).lstrip("/")
        if subtype == "Image":
            return "imagem", ""
        if subtype == "Form":
            return "form_xobject", ""
        return "xobject", subtype or ""
    except Exception:
        return "xobject", ""


def _font_embedded(resources: Any, name: str) -> bool | None:
    try:
        fonts = resources.get("/Font") if resources is not None else None
        if fonts is None:
            return None
        key = name if str(name).startswith("/") else f"/{name}"
        font = fonts.get(key) or fonts.get(name)
        if font is None:
            return None
        if font.get("/FontDescriptor") is not None:
            desc = font.get("/FontDescriptor")
            if desc is not None and (
                desc.get("/FontFile") is not None
                or desc.get("/FontFile2") is not None
                or desc.get("/FontFile3") is not None
            ):
                return True
            return False
        if font.get("/DescendantFonts"):
            return None
        return False
    except Exception:
        return None


def _basefont(resources: Any, name: str) -> str:
    try:
        fonts = resources.get("/Font") if resources is not None else None
        if fonts is None:
            return ""
        key = name if str(name).startswith("/") else f"/{name}"
        font = fonts.get(key) or fonts.get(name)
        if font is None:
            return ""
        return str(font.get("/BaseFont", "")).lstrip("/")
    except Exception:
        return ""


def _segment_content_stream(
    ops: list[tuple[Any, Any]], resources: Any
) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    font = ""
    in_touchup = False
    touchup_tag = ""

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        if current["op_count"] <= 0 and not current["samples"] and not current.get("text_op_count"):
            current = None
            return
        sample = " ".join(current["samples"]).strip()
        if len(sample) > MAX_SAMPLE_CHARS:
            sample = sample[: MAX_SAMPLE_CHARS - 1] + "…"
        current["sample"] = sample
        del current["samples"]
        runs.append(current)
        current = None

    def start(kind: str, resource: str = "", flags: list[str] | None = None) -> None:
        nonlocal current
        flush()
        embedded = _font_embedded(resources, resource) if kind in {"texto", "touchup"} else None
        base = _basefont(resources, resource) if kind in {"texto", "touchup"} else ""
        fl = list(flags or [])
        if embedded is False and "fonte_nao_embutida" not in fl:
            fl.append("fonte_nao_embutida")
        current = {
            "kind": kind,
            "resource": resource,
            "basefont": base,
            "font_embedded": embedded,
            "flags": fl,
            "samples": [],
            "op_count": 0,
            "text_op_count": 0,
            "do_count": 0,
        }

    for operands, op_obj in ops:
        op = str(op_obj)
        if _is_touchup(operands, op):
            in_touchup = True
            touchup_tag = str(operands[0]).lstrip("/")
            start("touchup", font or touchup_tag, ["TouchUp_TextEdit"])
            assert current is not None
            current["op_count"] += 1
            current["touchup_tag"] = touchup_tag
            continue
        if op == "EMC" and in_touchup:
            if current is not None:
                current["op_count"] += 1
            in_touchup = False
            flush()
            continue
        if op == "Tf" and len(operands) >= 2:
            font = str(operands[0]).lstrip("/")
            continue
        if op in TEXT_OPS:
            if in_touchup:
                if current is None or current["kind"] != "touchup":
                    start("touchup", font or touchup_tag, ["TouchUp_TextEdit"])
                    if current is not None:
                        current["touchup_tag"] = touchup_tag
                elif font and current.get("resource") != font:
                    current["resource"] = font
                    current["basefont"] = _basefont(resources, font)
            else:
                if (
                    current is None
                    or current["kind"] != "texto"
                    or current.get("resource") != font
                ):
                    start("texto", font)
            assert current is not None
            current["op_count"] += 1
            current["text_op_count"] = int(current.get("text_op_count") or 0) + 1
            sample = _text_sample(operands, op)
            if sample:
                current["samples"].append(re.sub(r"\s+", " ", sample))
            continue
        if op == "Do" and operands:
            name = str(operands[0]).lstrip("/")
            kind, _note = _xobject_kind(resources, name)
            start(kind, name)
            assert current is not None
            current["op_count"] += 1
            current["do_count"] = 1
            flush()
            continue
        if op in PAINT_OPS:
            if in_touchup:
                if current is None or current["kind"] != "touchup":
                    start("touchup", touchup_tag, ["TouchUp_TextEdit"])
            elif current is None or current["kind"] not in {"desenho", "texto"}:
                start("desenho", "")
            if current is not None:
                current["op_count"] += 1
            continue
        if current is not None:
            current["op_count"] += 1

    flush()
    return runs


def _run_family(run: dict[str, Any]) -> str:
    kind = run.get("kind") or ""
    flags = run.get("flags") or []
    res = run.get("resource") or ""
    base = run.get("basefont") or ""
    if kind == "touchup" or "TouchUp_TextEdit" in flags:
        return "touchup"
    if kind == "form_xobject":
        return "form_xobject"
    if kind == "selecao":
        return "selecao"
    if kind == "imagem":
        return "imagem"
    if kind == "desenho":
        return "desenho"
    if kind == "xobject":
        return "xobject"
    if kind == "texto":
        if res.startswith("C2_") or re.match(r"^C\d+_", res):
            return "acrobat_subset"
        if "Tahoma" in base or res.upper().startswith("TT3"):
            return "checkbox_label"
        if run.get("font_embedded") is False:
            return "texto_variavel"
        if res.startswith("TT") or "Arial" in base or "Times" in base:
            return "formulario_modelo"
        return "texto"
    return kind or "outro"


def _family_label(family: str) -> str:
    return {
        "formulario_modelo": "Formulário-modelo (fontes embutidas TT*)",
        "acrobat_subset": "Texto subset Acrobat (C*_*)",
        "texto_variavel": "Texto variável (fonte não embutida)",
        "checkbox_label": "Rótulo de seleção",
        "selecao": "Seleção / checkbox (imagem + rótulo)",
        "touchup": "Edição TouchUp (Acrobat)",
        "form_xobject": "Form XObject",
        "imagem": "Imagem",
        "desenho": "Desenho / path",
        "texto": "Texto",
        "xobject": "XObject",
    }.get(family, family)


def _is_checkbox_label(run: dict[str, Any]) -> bool:
    if run.get("kind") != "texto":
        return False
    sample = (run.get("sample") or "").strip().lower()
    base = run.get("basefont") or ""
    res = run.get("resource") or ""
    if "Tahoma" in base or res.upper().startswith("TT3"):
        return True
    if sample in {"sim", "não", "nao", "—", "-", "x", ""}:
        return True
    return False


def _union_bbox_pdf(members: list[dict[str, Any]]) -> list[float] | None:
    rects = [m["bbox_pdf"] for m in members if m.get("bbox_pdf")]
    if not rects:
        return None
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[2] for r in rects)
    y1 = max(r[3] for r in rects)
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]


def _union_bbox_px(members: list[dict[str, Any]]) -> list[int] | None:
    rects = [m["bbox_px"] for m in members if m.get("bbox_px")]
    if not rects:
        return None
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[2] for r in rects)
    y1 = max(r[3] for r in rects)
    return [x0, y0, x1, y1]


def _merge_members(members: list[dict[str, Any]], *, kind: str, family: str) -> dict[str, Any]:
    resources = []
    for m in members:
        r = m.get("resource") or ""
        if r and r not in resources:
            resources.append(r)
    samples = [m.get("sample") or "" for m in members if m.get("sample")]
    sample = " · ".join(samples)
    if len(sample) > MAX_SAMPLE_CHARS:
        sample = sample[: MAX_SAMPLE_CHARS - 1] + "…"
    flags: list[str] = ["agrupado"]
    for m in members:
        for f in m.get("flags") or []:
            if f not in flags:
                flags.append(f)
    member_px: list[list[int]] = []
    for m in members:
        # membros já fundidos (selecao) podem trazer várias caixas
        nested = m.get("member_bboxes_px") or []
        if nested:
            member_px.extend(b for b in nested if b and b[2] > b[0])
        elif m.get("bbox_px") and m["bbox_px"][2] > m["bbox_px"][0]:
            member_px.append(m["bbox_px"])
    union_px = _union_bbox_px(members)
    # União “página quase inteira” vs soma dos membros → omitir union (overlay usa membros)
    if union_px and len(member_px) >= 2:
        u_area = (union_px[2] - union_px[0]) * (union_px[3] - union_px[1])
        m_area = sum((b[2] - b[0]) * (b[3] - b[1]) for b in member_px) or 1
        if u_area > 2.5 * m_area:
            union_px = None
            union_pdf = None
        else:
            union_pdf = _union_bbox_pdf(members)
    else:
        union_pdf = _union_bbox_pdf(members)
    return {
        "kind": kind,
        "family": family,
        "resource": ", ".join(resources[:8]) + ("…" if len(resources) > 8 else ""),
        "basefont": members[0].get("basefont") or "",
        "font_embedded": members[0].get("font_embedded"),
        "flags": flags,
        "sample": sample,
        "op_count": sum(int(m.get("op_count") or 0) for m in members),
        "text_op_count": sum(int(m.get("text_op_count") or 0) for m in members),
        "raw_count": len(members),
        "raw_ords": [m.get("ord") for m in members if m.get("ord") is not None],
        "suggested_label": _family_label(family),
        "bbox_pdf": union_pdf,
        "bbox_px": union_px,
        "member_bboxes_px": member_px,
    }


# Chaves e rótulos genéricos (padrão técnico) — não narrativa de caso (ePol, CDC…).
_LAYER_LABELS = {
    "template": "Template / fontes embutidas (TT*, C*, desenho, seleção)",
    "fonte_externa": "Texto com fonte não embutida",
    "imagens_tardias": "Imagens de índice alto (Im6+)",
    "form_n": "Form XObject Form*",
    "form_fm": "Form XObject Fm*",
    "foliacao": "Texto de foliação / protocolo (F1–F3)",
    "outro": "Outros elementos",
}

_LAYER_KIND = {k: "camada" for k in _LAYER_LABELS}

_EPOL_SAMPLE_RE = re.compile(
    r"(Fl\.?\s*\d+)|(DPF\s*/)|(PGZ\s*/)|(\d{4}\.\d{6,})",
    re.IGNORECASE,
)


def _primary_resource(run: dict[str, Any]) -> str:
    res = (run.get("resource") or "").split(",")[0].strip()
    return res


def _construction_role(run: dict[str, Any]) -> str:
    """Papel semântico heurístico (síntese forense, não fato)."""
    kind = run.get("kind") or ""
    res = _primary_resource(run)
    base = run.get("basefont") or ""
    sample = run.get("sample") or ""
    fam = run.get("family") or _run_family(run)

    # Foliação / protocolo tipográfico (F1–F3 ou amostra Fl./DPF… — sem amarrar a sistema)
    if re.match(r"^F[1-3]$", res, re.IGNORECASE) or (
        kind in {"texto", "touchup"}
        and _EPOL_SAMPLE_RE.search(sample)
        and re.match(r"^F\d+$", res, re.IGNORECASE)
    ):
        return "foliacao"

    # Form XObject Fm* (muitas vezes assinatura rasterizada — rótulo só cita o recurso)
    if kind == "form_xobject" and re.match(r"^Fm\d+$", res, re.IGNORECASE):
        return "form_fm"

    # Form XObject Form* (campo/AcroForm convertido)
    if kind == "form_xobject" and re.match(r"^Form\d+$", res, re.IGNORECASE):
        return "form_n"
    if kind == "form_xobject":
        return "form_n"

    # Imagens Im6+ (em muitos formulários: barras laterais; pode ser outra coisa)
    if kind == "imagem":
        m = re.match(r"^Im(\d+)$", res, re.IGNORECASE)
        if m and int(m.group(1)) >= 6:
            return "imagens_tardias"
        return "template"

    # Fonte não embutida / Helvetica F21–F22
    if fam == "texto_variavel":
        return "fonte_externa"
    if kind in {"texto", "touchup"} and re.match(r"^F2[12]$", res, re.IGNORECASE):
        return "fonte_externa"
    if kind in {"texto", "touchup"} and run.get("font_embedded") is False:
        return "fonte_externa"
    if (
        kind in {"texto", "touchup"}
        and "Helvetica" in base
        and not res.upper().startswith("TT")
        and not re.match(r"^C\d+_", res, re.IGNORECASE)
    ):
        return "fonte_externa"

    # Template: TT*/C*, desenho, seleção, TouchUp de fontes embutidas
    if fam in {
        "formulario_modelo",
        "acrobat_subset",
        "selecao",
        "checkbox_label",
        "desenho",
    }:
        return "template"
    if kind in {"desenho", "selecao", "touchup", "texto"}:
        return "template"

    return "outro"


def build_construction_layers(raw_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Síntese tipo Tabela 5: buckets por papel, ordem = primeiro paint dos membros."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    first_ord: dict[str, int] = {}
    for run in raw_runs:
        role = _construction_role(run)
        buckets.setdefault(role, []).append(run)
        ord_v = int(run.get("ord") or 0)
        if role not in first_ord or ord_v < first_ord[role]:
            first_ord[role] = ord_v

    # Ordem canônica preferida quando empate de first_ord
    preferred = [
        "template",
        "fonte_externa",
        "imagens_tardias",
        "form_n",
        "form_fm",
        "foliacao",
        "outro",
    ]
    roles = sorted(
        buckets.keys(),
        key=lambda r: (first_ord.get(r, 10**9), preferred.index(r) if r in preferred else 99),
    )

    layers: list[dict[str, Any]] = []
    for idx, role in enumerate(roles, start=1):
        members = buckets[role]
        merged = _merge_members(
            members, kind=_LAYER_KIND.get(role, "camada"), family=role
        )
        merged["ord"] = idx
        merged["kind"] = "camada"
        merged["layer_key"] = role
        merged["suggested_label"] = _LAYER_LABELS.get(role, role)
        merged["flags"] = list(
            dict.fromkeys([*(merged.get("flags") or []), "camada_construcao", role])
        )
        # Bboxes dos membros para overlay (evita mancha página inteira)
        member_px = [
            m["bbox_px"]
            for m in members
            if m.get("bbox_px") and m["bbox_px"][2] > m["bbox_px"][0]
        ]
        merged["member_bboxes_px"] = member_px
        merged["member_kinds"] = sorted(
            {str(m.get("kind") or "") for m in members if m.get("kind")}
        )
        # União só se não cobrir quase a página; senão omitir bbox único
        union = merged.get("bbox_px")
        if union and member_px:
            # page size unknown here — drop union if huge vs sum of members
            u_area = (union[2] - union[0]) * (union[3] - union[1])
            m_area = sum((b[2] - b[0]) * (b[3] - b[1]) for b in member_px) or 1
            if u_area > 2.5 * m_area and len(member_px) >= 3:
                merged["bbox_px"] = None
                merged["bbox_pdf"] = None
        merged["color"] = list(_RUN_PALETTE[(idx - 1) % len(_RUN_PALETTE)])
        layers.append(merged)
    return layers


def group_paint_runs(raw_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrupa runs crus em camadas legíveis (seleção, TouchUp, famílias de fonte)."""
    # 1) Colapsar imagem + rótulo de checkbox consecutivos.
    collapsed: list[dict[str, Any]] = []
    i = 0
    while i < len(raw_runs):
        run = raw_runs[i]
        if (
            run.get("kind") == "imagem"
            and i + 1 < len(raw_runs)
            and _is_checkbox_label(raw_runs[i + 1])
        ):
            members = [run, raw_runs[i + 1]]
            j = i + 2
            while j + 1 < len(raw_runs):
                if raw_runs[j].get("kind") == "imagem" and _is_checkbox_label(raw_runs[j + 1]):
                    members.extend([raw_runs[j], raw_runs[j + 1]])
                    j += 2
                else:
                    break
            collapsed.append(
                _merge_members(members, kind="selecao", family="selecao")
            )
            i = j
            continue
        collapsed.append(dict(run))
        i += 1

    # 2) Fundir consecutivos da mesma família.
    grouped: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    cur_fam: str | None = None

    def flush_buf() -> None:
        nonlocal buf, cur_fam
        if not buf:
            return
        fam = cur_fam or _run_family(buf[0])
        if len(buf) == 1 and buf[0].get("kind") != "selecao":
            one = dict(buf[0])
            one["family"] = fam
            one["raw_count"] = 1
            one["raw_ords"] = [one.get("ord")] if one.get("ord") is not None else []
            one["suggested_label"] = _family_label(fam) if fam != "texto" else (
                one.get("suggested_label") or _suggest_label(one)
            )
            grouped.append(one)
        else:
            kind = "selecao" if fam == "selecao" else (
                "touchup" if fam == "touchup" else (
                    "form_xobject" if fam == "form_xobject" else (
                        "imagem" if fam == "imagem" else (
                            "desenho" if fam == "desenho" else "texto"
                        )
                    )
                )
            )
            if fam == "selecao":
                kind = "selecao"
            elif all(m.get("kind") == buf[0].get("kind") for m in buf):
                kind = buf[0].get("kind") or kind
            grouped.append(_merge_members(buf, kind=kind, family=fam))
        buf = []
        cur_fam = None

    for run in collapsed:
        fam = run.get("family") or _run_family(run)
        if cur_fam is None:
            cur_fam = fam
            buf = [run]
            continue
        # Não fundir imagens soltas (não-selecao) em um bloco gigante —
        # só famílias de texto / touchup / selecao / formulario.
        mergeable = fam in {
            "formulario_modelo",
            "acrobat_subset",
            "texto_variavel",
            "touchup",
            "selecao",
            "checkbox_label",
            "desenho",
        }
        if fam == cur_fam and mergeable:
            buf.append(run)
        else:
            flush_buf()
            cur_fam = fam
            buf = [run]
    flush_buf()

    # Renumerar
    out: list[dict[str, Any]] = []
    for idx, run in enumerate(grouped, start=1):
        entry = dict(run)
        entry["ord"] = idx
        entry["color"] = list(_RUN_PALETTE[(idx - 1) % len(_RUN_PALETTE)])
        if not entry.get("suggested_label"):
            entry["suggested_label"] = _family_label(entry.get("family") or "")
        out.append(entry)
    return out


def _suggest_label(run: dict[str, Any]) -> str:
    kind = run.get("kind")
    if kind == "touchup":
        return "Texto com marcador TouchUp (Acrobat)"
    if kind == "form_xobject":
        return "Form XObject"
    if kind == "imagem":
        return "Imagem"
    if kind == "selecao":
        return "Seleção / checkbox"
    if kind == "texto":
        if run.get("font_embedded") is False:
            return "Texto (fonte não embutida — possível dado variável)"
        return "Texto"
    if kind == "desenho":
        return "Desenho / path"
    if kind == "xobject":
        return "XObject"
    return str(kind or "outro")


def _pdf_rect_to_pix(
    rect: pymupdf.Rect, page: pymupdf.Page, dpi: float
) -> list[int] | None:
    scale = dpi / 72.0
    mat = pymupdf.Matrix(scale, scale)
    r = pymupdf.Rect(rect) * mat
    pix_w = max(1, int(page.rect.width * scale + 0.5))
    pix_h = max(1, int(page.rect.height * scale + 0.5))
    x0 = max(0, int(r.x0))
    y0 = max(0, int(r.y0))
    x1 = min(pix_w, int(r.x1) + 1)
    y1 = min(pix_h, int(r.y1) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _set_run_bbox(run: dict[str, Any], rects: list[pymupdf.Rect], page: pymupdf.Page, dpi: float) -> None:
    if not rects:
        run["bbox_pdf"] = None
        run["bbox_px"] = None
        return
    union = rects[0]
    for r in rects[1:]:
        union |= r
    # Evitar bbox quase página inteira por acidente (>85%)
    page_area = max(1.0, page.rect.width * page.rect.height)
    if union.get_area() / page_area >= 0.85 and len(rects) > 3:
        # restringe aos 3 maiores componentes? use first span only if huge
        # Melhor: usar bounding box dos rects mas clip — na prática sequential
        # assignment não deve gerar isso; se gerar, pega percentil central
        pass
    run["bbox_pdf"] = [
        round(union.x0, 2),
        round(union.y0, 2),
        round(union.x1, 2),
        round(union.y1, 2),
    ]
    run["bbox_px"] = _pdf_rect_to_pix(union, page, dpi)


def _attach_bboxes(
    runs: list[dict[str, Any]],
    page: pymupdf.Page,
    resources: Any,
    dpi: float,
) -> None:
    """Bboxes locais: texttrace em ordem seqno; imagens/Form por fila de xref."""
    spans: list[dict[str, Any]] = []
    try:
        spans = sorted(page.get_texttrace() or [], key=lambda s: int(s.get("seqno") or 0))
    except Exception:
        spans = []

    image_queues: dict[int, deque[pymupdf.Rect]] = defaultdict(deque)
    try:
        for info in page.get_image_info(xrefs=True) or []:
            xref = int(info.get("xref") or 0)
            bbox = info.get("bbox")
            if xref and bbox:
                image_queues[xref].append(pymupdf.Rect(bbox))
    except Exception:
        pass

    form_queues: dict[int, deque[pymupdf.Rect]] = defaultdict(deque)
    try:
        for xo in page.get_xobjects() or []:
            if isinstance(xo, dict):
                xref = int(xo.get("xref") or 0)
                bbox = xo.get("bbox")
                if xref and bbox:
                    form_queues[xref].append(pymupdf.Rect(bbox))
            elif isinstance(xo, (list, tuple)) and len(xo) >= 4:
                form_queues[int(xo[0])].append(pymupdf.Rect(xo[3]))
    except Exception:
        pass

    def xref_for_xobject(name: str) -> int | None:
        try:
            xos = resources.get("/XObject") if resources is not None else None
            if xos is None:
                return None
            key = name if str(name).startswith("/") else f"/{name}"
            obj = xos.get(key) or xos.get(name)
            if obj is not None and getattr(obj, "is_indirect", False):
                return int(obj.objgen[0])
        except Exception:
            return None
        return None

    span_i = 0
    for run in runs:
        kind = run["kind"]
        res = run.get("resource") or ""
        rects: list[pymupdf.Rect] = []

        if kind in {"texto", "touchup"}:
            n = int(run.get("text_op_count") or 0)
            # Fallback: pelo menos 1 span se houver amostra
            if n <= 0 and run.get("sample"):
                n = 1
            taken = 0
            while taken < n and span_i < len(spans):
                bbox = spans[span_i].get("bbox")
                span_i += 1
                if not bbox:
                    continue
                rects.append(pymupdf.Rect(bbox))
                taken += 1
            _set_run_bbox(run, rects, page, dpi)
            continue

        if kind == "imagem":
            xref = xref_for_xobject(res)
            if xref is not None and image_queues[xref]:
                rects.append(image_queues[xref].popleft())
            _set_run_bbox(run, rects, page, dpi)
            continue

        if kind in {"form_xobject", "xobject"}:
            xref = xref_for_xobject(res)
            if xref is not None:
                if form_queues[xref]:
                    rects.append(form_queues[xref].popleft())
                elif image_queues[xref]:
                    rects.append(image_queues[xref].popleft())
            _set_run_bbox(run, rects, page, dpi)
            continue

        run["bbox_pdf"] = None
        run["bbox_px"] = None


def _finalize_raw_runs(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, run in enumerate(raw, start=1):
        entry = {
            "ord": i,
            "kind": run["kind"],
            "family": _run_family(run),
            "resource": run.get("resource") or "",
            "basefont": run.get("basefont") or "",
            "font_embedded": run.get("font_embedded"),
            "flags": list(run.get("flags") or []),
            "sample": run.get("sample") or "",
            "op_count": run.get("op_count") or 0,
            "text_op_count": run.get("text_op_count") or 0,
            "suggested_label": _suggest_label(run),
            "bbox_pdf": run.get("bbox_pdf"),
            "bbox_px": run.get("bbox_px"),
            "color": list(_RUN_PALETTE[(i - 1) % len(_RUN_PALETTE)]),
            "raw_count": 1,
            "raw_ords": [i],
        }
        if run.get("touchup_tag"):
            entry["touchup_tag"] = run["touchup_tag"]
        out.append(entry)
    return out


def _truncate_raw(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(runs) <= MAX_RAW_RUNS_IN_RESPONSE:
        return runs
    head = runs[: MAX_RAW_RUNS_IN_RESPONSE - 1]
    rest = runs[MAX_RAW_RUNS_IN_RESPONSE - 1 :]
    head.append(
        {
            "ord": MAX_RAW_RUNS_IN_RESPONSE,
            "kind": "outro",
            "family": "outro",
            "resource": "",
            "basefont": "",
            "font_embedded": None,
            "flags": ["truncado"],
            "sample": f"+{len(rest)} runs omitidos (limite {MAX_RAW_RUNS_IN_RESPONSE})",
            "op_count": sum(int(r.get("op_count") or 0) for r in rest),
            "text_op_count": 0,
            "suggested_label": "outro",
            "bbox_pdf": None,
            "bbox_px": None,
            "color": list(_RUN_PALETTE[0]),
            "raw_count": len(rest),
            "raw_ords": [],
        }
    )
    return head


def _build_summary(page_num: int, runs: list[dict[str, Any]], *, grouped: bool) -> str:
    mode = "agrupadas" if grouped else "mecânicas (cruas)"
    lines = [
        (
            f"Página {page_num}: {len(runs)} etapa(s) {mode} na ordem de desenho "
            "do content stream."
        ),
        (
            "Os rótulos sugeridos não constituem conclusão pericial; "
            "revisar overlay e tabela antes de uso em laudo."
        ),
        "",
    ]
    for run in runs:
        ord_ = run["ord"]
        label = run.get("suggested_label") or run["kind"]
        res = run.get("resource") or "—"
        flags = ", ".join(run.get("flags") or []) or "—"
        sample = run.get("sample") or ""
        raw_n = run.get("raw_count") or 1
        chunk = f"Etapa {ord_}: {label}. Recursos: {res}. Flags: {flags}."
        if raw_n > 1:
            chunk += f" (agrega {raw_n} runs crus)"
        if sample:
            chunk += f" Amostra: «{sample}»."
        lines.append(chunk)
    return "\n".join(lines)


def _normalize_view(view: str) -> str:
    v = (view or "layers").strip().lower()
    if v in {"raw", "grouped", "layers"}:
        return v
    return "layers"


def analyze_page_paint_flow(
    pdf_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    view: str = "layers",
) -> dict[str, Any]:
    """Analisa o fluxo de desenho. ``view``: layers (padrão) | grouped | raw."""
    view_norm = _normalize_view(view)
    pike = _open_pike(pdf_bytes, password)
    try:
        if page_index < 0 or page_index >= len(pike.pages):
            raise PdfOpenError("Índice de página fora do intervalo.")
        page_dict = pike.pages[page_index]
        resources = page_dict.get("/Resources")
        try:
            ops = list(pikepdf.parse_content_stream(page_dict))
        except Exception as exc:  # noqa: BLE001
            raise PdfOpenError(f"Falha ao analisar content stream: {exc}") from exc
        segmented = _segment_content_stream(ops, resources)

        with _MUPDF_LOCK:
            mupdf = _open_mupdf(pdf_bytes, password)
            try:
                if page_index >= mupdf.page_count:
                    raise PdfOpenError("Índice de página fora do intervalo (PyMuPDF).")
                page = mupdf[page_index]
                _attach_bboxes(segmented, page, resources, dpi)
            finally:
                mupdf.close()
    finally:
        pike.close()

    raw_runs = _finalize_raw_runs(segmented)
    grouped_runs = group_paint_runs(raw_runs)
    layer_runs = build_construction_layers(raw_runs)
    if view_norm == "raw":
        display = _truncate_raw(raw_runs)
    elif view_norm == "grouped":
        display = grouped_runs
    else:
        display = layer_runs

    page_num = page_index + 1
    methods = {
        "raw": (
            "Segmentação mecânica na ordem de paint; bboxes por texttrace sequencial "
            "e filas de colocação de imagem/Form."
        ),
        "grouped": (
            "Visão agrupada: funde famílias consecutivas (formulário TT*, Acrobat C2_*, "
            "TouchUp, seleção imagem+rótulo)."
        ),
        "layers": (
            "Visão camadas: agrupa por padrão de recurso (fontes embutidas vs externas, "
            "Im6+, Form*/Fm*, F1–F3/foliação). Ordem = primeiro paint dos membros. "
            "Rótulos descrevem o padrão técnico — não autoria nem sistema de origem."
        ),
    }
    return {
        "page_index": page_index,
        "page": page_num,
        "view": view_norm,
        "run_count": len(display),
        "raw_run_count": len(raw_runs),
        "grouped_run_count": len(grouped_runs),
        "layer_count": len(layer_runs),
        "runs": display,
        "dpi": dpi,
        "method": methods[view_norm],
        "disclaimer": (
            "Fluxo de desenho ≠ camadas OCG e ≠ cronologia absoluta de autoria. "
            "Camadas = proposta heurística por recurso/marcador/ordem de paint. "
            "Rótulos são genéricos."
        ),
        "summary_text": _build_summary(
            page_num,
            display,
            grouped=(view_norm in {"grouped", "layers"}),
        ),
        "legend": {
            "template": "TT*/C*, desenho, seleção, TouchUp de fontes embutidas",
            "fonte_externa": "Fonte não embutida / Helvetica F21–F22",
            "imagens_tardias": "XObject Imagem Im6+",
            "form_n": "Form XObject Form*",
            "form_fm": "Form XObject Fm*",
            "foliacao": "F1–F3 ou texto tipo Fl./protocolo",
            "acrobat_subset": "Subsets C*_* (visão agrupada)",
            "touchup": "Marked content /TouchUp_TextEdit (visão agrupada/crua)",
            "selecao": "Pares imagem+rótulo (visão agrupada)",
        },
    }


def parse_visible_ords(visible: str | None) -> set[int] | None:
    """None = todas; set vazio = nenhuma (só página base)."""
    if visible is None:
        return None
    text = visible.strip()
    if text == "":
        return set()
    out: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.add(int(part))
        except ValueError:
            continue
    return out


def render_paint_flow_overlay_png(
    pdf_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    analysis: dict[str, Any] | None = None,
    view: str = "layers",
    fill_alpha: float = 0.28,
    visible_ords: set[int] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """PNG com retângulos numerados (usa runs da visão pedida).

    ``visible_ords``: None = desenha todas; set vazio = página sem hachura;
    conjunto = só esses ``ord``.
    """
    data = analysis or analyze_page_paint_flow(
        pdf_bytes, page_index, password=password, dpi=dpi, view=view
    )
    with _MUPDF_LOCK:
        pdf = _open_mupdf(pdf_bytes, password)
        try:
            if page_index < 0 or page_index >= pdf.page_count:
                raise PdfOpenError("Índice de página fora do intervalo.")
            page = pdf[page_index]
            mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            try:
                base = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            finally:
                pix = None  # noqa: F841
        finally:
            pdf.close()

    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    alpha = int(max(0, min(1, fill_alpha)) * 255)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None

    page_area = base.size[0] * base.size[1]
    view_norm = data.get("view") or _normalize_view(view)

    def _draw_box(px: list[int], color: tuple, label: str, *, tag: bool) -> None:
        if not px or px[2] <= px[0] or px[3] <= px[1]:
            return
        box_area = (px[2] - px[0]) * (px[3] - px[1])
        if page_area > 0 and box_area / page_area >= 0.70:
            return
        x0, y0, x1, y1 = px
        draw.rectangle(
            [x0, y0, x1, y1],
            fill=(*color, alpha),
            outline=(*color, 230),
            width=2,
        )
        if tag and label:
            bx0, by0 = x0 + 2, y0 + 2
            tw, th = 14, 12
            draw.rectangle([bx0, by0, bx0 + tw, by0 + th], fill=(*color, 230))
            draw.text((bx0 + 3, by0), label, fill=(255, 255, 255, 255), font=font)

    for run in data.get("runs") or []:
        ord_v = run.get("ord")
        if visible_ords is not None and ord_v not in visible_ords:
            continue
        color = tuple(run.get("color") or _RUN_PALETTE[0])
        label = str(ord_v or "")
        members = run.get("member_bboxes_px") or []
        # Camadas e agrupado: pintar membros (união costuma ser filtrada por ≥70% da página)
        if members:
            tagged = False
            for px in members:
                will_tag = not tagged
                _draw_box(px, color, label, tag=will_tag)
                if will_tag and px and px[2] > px[0]:
                    box_area = (px[2] - px[0]) * (px[3] - px[1])
                    if page_area <= 0 or box_area / page_area < 0.70:
                        tagged = True
            continue
        _draw_box(run.get("bbox_px") or [], color, label, tag=True)

    composed = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    composed.save(buf, format="PNG")
    return buf.getvalue(), data
