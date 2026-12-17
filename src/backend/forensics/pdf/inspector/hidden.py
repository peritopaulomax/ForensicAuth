"""Conteúdo oculto por página (texto/imagem que existe e não aparece no raster).

Detecção heurística + overlay de posição + reconstrução visível.
Não é prova de adulteração. OCR invisível (Tr 3) é uso legítimo comum.
"""

from __future__ import annotations

import hashlib
import io
import re
from functools import lru_cache
from threading import Lock
from typing import Any

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from forensics.pdf.inspector.document import PdfOpenError
from forensics.pdf.inspector.visual import (
    _MAX_COMPARISONS,
    _MUPDF_LOCK,
    _covers,
    _find_cover,
)

DEFAULT_DPI = 72
MAX_ITEMS = 250
MAX_SAMPLE_CHARS = 160
_NEAR_BG_DELTA = 18  # distância RGB média texto vs pixel do raster
_TINY_PT = 2.0

_PALETTE = [
    (200, 40, 160),
    (180, 80, 40),
    (40, 100, 180),
    (40, 150, 90),
    (140, 50, 180),
    (180, 50, 80),
    (80, 130, 150),
    (150, 110, 40),
]

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
)

_PAINTED_XREF_CACHE: dict[tuple[str, str], set[int]] = {}
_PAINTED_CACHE_LOCK = Lock()
_PAINTED_CACHE_MAX = 8
_DO_NAME = re.compile(rb"/([^\s<>\[\]()/]+)\s+Do")


def _open_mupdf(data: bytes, password: str = "") -> pymupdf.Document:
    pdf = pymupdf.open(stream=data, filetype="pdf")
    if pdf.needs_pass:
        if not pdf.authenticate(password or ""):
            pdf.close()
            raise PdfOpenError("Senha inválida ou necessária (PyMuPDF).")
    return pdf


def _char_code(item: Any) -> int | None:
    try:
        code = int(item[0])
    except Exception:
        return None
    if code <= 0:
        return None
    return code


def _span_text(span: dict[str, Any]) -> str:
    chars: list[str] = []
    for item in span.get("chars") or []:
        code = _char_code(item)
        if code is None:
            continue
        chars.append(chr(code))
    # Mantém espaços internos; só apara bordas da amostra de tabela.
    text = "".join(chars).strip()
    if len(text) > MAX_SAMPLE_CHARS:
        return text[: MAX_SAMPLE_CHARS - 1] + "…"
    return text


def _span_glyphs(
    span: dict[str, Any], page: pymupdf.Page, dpi: float
) -> list[dict[str, Any]]:
    glyphs: list[dict[str, Any]] = []
    for item in span.get("chars") or []:
        code = _char_code(item)
        if code is None:
            continue
        glyph: dict[str, Any] = {"ch": chr(code)}
        origin = item[2] if isinstance(item, (list, tuple)) and len(item) > 2 else None
        if origin is not None and len(origin) >= 2:
            try:
                glyph["origin_pdf"] = [round(float(origin[0]), 2), round(float(origin[1]), 2)]
            except Exception:
                pass
        bbox = item[3] if isinstance(item, (list, tuple)) and len(item) > 3 else None
        if bbox is not None:
            try:
                rect = pymupdf.Rect(bbox)
            except Exception:
                rect = pymupdf.Rect()
            if not rect.is_empty:
                glyph["bbox_pdf"] = _box_pdf(rect)
                glyph["bbox_px"] = _pdf_rect_to_pix(rect, page, dpi)
        glyphs.append(glyph)
    return glyphs


@lru_cache(maxsize=64)
def _font(size_px: int) -> ImageFont.ImageFont:
    size_px = max(1, int(size_px))
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size=size_px)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size_px)
    except TypeError:
        return ImageFont.load_default()


def _item_font_px(item: dict[str, Any], scale: float) -> int:
    size = item.get("size")
    if size:
        try:
            return max(1, int(round(float(size) * scale)))
        except Exception:
            pass
    bbox = item.get("bbox_pdf") or []
    if len(bbox) >= 4:
        return max(1, int(round(abs(float(bbox[3]) - float(bbox[1])) * scale)))
    return max(1, int(round(10 * scale)))


def _box_pdf(rect: pymupdf.Rect) -> list[float]:
    return [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)]


def _pdf_rect_to_pix(
    rect: pymupdf.Rect, page: pymupdf.Page, dpi: float
) -> list[int] | None:
    scale = dpi / 72.0
    r = pymupdf.Rect(rect) * pymupdf.Matrix(scale, scale)
    pix_w = max(1, int(page.rect.width * scale + 0.5))
    pix_h = max(1, int(page.rect.height * scale + 0.5))
    x0 = max(0, int(r.x0))
    y0 = max(0, int(r.y0))
    x1 = min(pix_w, int(r.x1) + 1)
    y1 = min(pix_h, int(r.y1) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _color_rgb(span: dict[str, Any]) -> tuple[int, int, int] | None:
    color = span.get("color")
    if not color or len(color) < 3:
        return None
    try:
        return tuple(max(0, min(255, int(round(float(c) * 255)))) for c in color[:3])  # type: ignore[return-value]
    except Exception:
        return None


def _pix_xy(x: float, y: float, pix: pymupdf.Pixmap, page: pymupdf.Page) -> tuple[int, int]:
    cx = int(x * (pix.width / max(page.rect.width, 1)))
    cy = int(y * (pix.height / max(page.rect.height, 1)))
    return max(0, min(pix.width - 1, cx)), max(0, min(pix.height - 1, cy))


def _sample_bg(pix: pymupdf.Pixmap, bbox: pymupdf.Rect, page: pymupdf.Page) -> tuple[int, int, int] | None:
    """Amostra o fundo *fora* da caixa (o centro seria o próprio glifo)."""
    if pix.n < 3 or pix.width < 1 or pix.height < 1:
        return None
    pad = 3.0
    candidates = [
        (bbox.x0 - pad, (bbox.y0 + bbox.y1) / 2.0),
        (bbox.x1 + pad, (bbox.y0 + bbox.y1) / 2.0),
        ((bbox.x0 + bbox.x1) / 2.0, bbox.y0 - pad),
        ((bbox.x0 + bbox.x1) / 2.0, bbox.y1 + pad),
    ]
    acc = [0, 0, 0]
    n = 0
    for x, y in candidates:
        cx, cy = _pix_xy(x, y, pix, page)
        try:
            sample = pix.pixel(cx, cy)
        except Exception:
            continue
        if not sample or len(sample) < 3:
            continue
        acc[0] += int(sample[0])
        acc[1] += int(sample[1])
        acc[2] += int(sample[2])
        n += 1
    if not n:
        return None
    return acc[0] // n, acc[1] // n, acc[2] // n


def _near_background(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> bool:
    return (
        abs(fg[0] - bg[0]) + abs(fg[1] - bg[1]) + abs(fg[2] - bg[2])
    ) / 3.0 <= _NEAR_BG_DELTA


def _mechanism_label(keys: list[str]) -> str:
    labels = {
        "invisivel_tr3": "Texto sem pintura (Tr 3)",
        "transparente": "Texto com opacidade 0",
        "quase_transparente": "Texto quase transparente",
        "fora_da_pagina": "Fora da área visível",
        "encoberto": "Possivelmente encoberto",
        "cor_fundo": "Cor próxima do fundo",
        "tamanho_infimo": "Tamanho muito reduzido",
        "imagem_fora": "Imagem fora da área visível",
        "imagem_nao_pintada": "Imagem no recurso, sem colocação em nenhuma página",
    }
    return "; ".join(labels.get(k, k) for k in keys)


def _pdf_cache_key(pdf_bytes: bytes, password: str) -> tuple[str, str]:
    return hashlib.sha256(pdf_bytes).hexdigest(), password or ""


def _decode_pdf_name(raw: bytes) -> str:
    text = raw.decode("latin1")
    out: list[str] = []
    i = 0
    while i < len(text):
        if text[i] == "#" and i + 2 < len(text):
            try:
                out.append(chr(int(text[i + 1 : i + 3], 16)))
                i += 3
                continue
            except ValueError:
                pass
        out.append(text[i])
        i += 1
    return "".join(out)


def _resolve_xobject(pdf: pymupdf.Document, owner_xref: int, name: str) -> int | None:
    current = owner_xref
    seen: set[int] = set()
    while current and current not in seen:
        seen.add(current)
        try:
            kind, value = pdf.xref_get_key(current, f"Resources/XObject/{name}")
        except Exception:
            kind, value = "null", "null"
        if kind == "xref":
            try:
                return int(str(value).split()[0])
            except Exception:
                return None
        try:
            pkind, pvalue = pdf.xref_get_key(current, "Parent")
        except Exception:
            break
        if pkind != "xref":
            break
        try:
            current = int(str(pvalue).split()[0])
        except Exception:
            break
    return None


def _collect_painted_xrefs(
    pdf: pymupdf.Document,
    owner_xref: int,
    stream: bytes | None,
    painted: set[int],
    seen_forms: set[int],
) -> None:
    if not stream:
        return
    for raw in _DO_NAME.findall(stream):
        xref = _resolve_xobject(pdf, owner_xref, _decode_pdf_name(raw))
        if not xref:
            continue
        try:
            subtype = pdf.xref_get_key(xref, "Subtype")[1]
        except Exception:
            continue
        if subtype == "/Image":
            painted.add(xref)
        elif subtype == "/Form" and xref not in seen_forms:
            seen_forms.add(xref)
            try:
                nested = pdf.xref_stream(xref)
            except Exception:
                nested = None
            _collect_painted_xrefs(pdf, xref, nested, painted, seen_forms)


def _scan_painted_image_xrefs(pdf: pymupdf.Document) -> set[int]:
    painted: set[int] = set()
    seen_forms: set[int] = set()
    for index in range(pdf.page_count):
        page = pdf[index]
        try:
            stream = page.read_contents()
        except Exception:
            stream = None
        _collect_painted_xrefs(pdf, page.xref, stream, painted, seen_forms)
    return painted


def _painted_image_xrefs(
    pdf: pymupdf.Document, pdf_bytes: bytes, password: str
) -> set[int]:
    """Xrefs de imagem pintados em qualquer página. Cache por documento."""
    key = _pdf_cache_key(pdf_bytes, password)
    with _PAINTED_CACHE_LOCK:
        cached = _PAINTED_XREF_CACHE.get(key)
        if cached is not None:
            return cached
    try:
        painted = _scan_painted_image_xrefs(pdf)
    except Exception:
        painted = set()
        for index in range(pdf.page_count):
            try:
                infos = pdf[index].get_image_info(xrefs=True) or []
            except Exception:
                continue
            for info in infos:
                xref = int(info.get("xref") or 0)
                if xref:
                    painted.add(xref)
    with _PAINTED_CACHE_LOCK:
        if key not in _PAINTED_XREF_CACHE and len(_PAINTED_XREF_CACHE) >= _PAINTED_CACHE_MAX:
            _PAINTED_XREF_CACHE.pop(next(iter(_PAINTED_XREF_CACHE)))
        _PAINTED_XREF_CACHE[key] = painted
    return painted


def analyze_page_hidden(
    pdf_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> dict[str, Any]:
    """Lista elementos ocultos da página com caixas e amostras."""
    with _MUPDF_LOCK:
        pdf = _open_mupdf(pdf_bytes, password)
        try:
            if page_index < 0 or page_index >= pdf.page_count:
                raise PdfOpenError("Índice de página fora do intervalo.")
            page = pdf[page_index]
            visible = page.rect * page.derotation_matrix
            mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            items: list[dict[str, Any]] = []

            spans = page.get_texttrace() or []
            covers: list[Any] = []
            try:
                covers.extend(_covers(page))
            except Exception:
                covers = []
            remaining = _MAX_COMPARISONS

            for span in spans:
                if len(items) >= MAX_ITEMS:
                    break
                bounds = pymupdf.Rect(span.get("bbox") or (0, 0, 0, 0))
                mechanisms: list[str] = []
                opacity = float(span.get("opacity") if span.get("opacity") is not None else 1)
                rtype = int(span.get("type") or 0)
                size = float(span.get("size") or 0)
                if rtype == 3:
                    mechanisms.append("invisivel_tr3")
                if opacity <= 0:
                    mechanisms.append("transparente")
                elif opacity < 0.15:
                    mechanisms.append("quase_transparente")
                if not bounds.is_empty and not visible.intersects(bounds):
                    mechanisms.append("fora_da_pagina")
                if size and size < _TINY_PT and rtype != 3:
                    mechanisms.append("tamanho_infimo")
                fg = _color_rgb(span)
                if (
                    fg
                    and rtype != 3
                    and opacity >= 0.15
                    and visible.intersects(bounds)
                    and not bounds.is_empty
                ):
                    bg = _sample_bg(pix, bounds, page)
                    if bg and _near_background(fg, bg):
                        mechanisms.append("cor_fundo")
                cover_info = None
                if (
                    not mechanisms
                    and remaining >= 0
                    and rtype != 3
                    and opacity >= 0.15
                ):
                    cover_info, remaining = _find_cover(span, bounds, covers, remaining)
                    if cover_info:
                        mechanisms.append("encoberto")
                if not mechanisms:
                    continue
                sample = _span_text(span)
                hint = ""
                if "invisivel_tr3" in mechanisms:
                    hint = "Tr 3 é comum em camada OCR/acessibilidade; não implica ocultação maliciosa."
                items.append(
                    {
                        "kind": "texto",
                        "mechanisms": mechanisms,
                        "mechanism_label": _mechanism_label(mechanisms),
                        "sample": sample,
                        "font": span.get("font") or "",
                        "size": round(size, 2) if size else None,
                        "opacity": round(opacity, 4),
                        "seqno": span.get("seqno"),
                        "layer": span.get("layer") or "",
                        "bbox_pdf": None if bounds.is_empty else _box_pdf(bounds),
                        "bbox_px": _pdf_rect_to_pix(bounds, page, dpi),
                        "glyphs": _span_glyphs(span, page, dpi),
                        "hint": hint,
                        "cover": cover_info.get("Cobertura") if cover_info else None,
                    }
                )

            painted_xrefs: set[int] = set()
            try:
                for info in page.get_image_info(xrefs=True) or []:
                    xref = int(info.get("xref") or 0)
                    bbox = info.get("bbox")
                    if not xref or not bbox:
                        continue
                    painted_xrefs.add(xref)
                    rect = pymupdf.Rect(bbox)
                    mechanisms = []
                    if not rect.is_empty and not visible.intersects(rect):
                        mechanisms.append("imagem_fora")
                    if not mechanisms:
                        continue
                    if len(items) >= MAX_ITEMS:
                        break
                    items.append(
                        {
                            "kind": "imagem",
                            "mechanisms": mechanisms,
                            "mechanism_label": _mechanism_label(mechanisms),
                            "sample": f"xref {xref}",
                            "xref": xref,
                            "bbox_pdf": _box_pdf(rect),
                            "bbox_px": _pdf_rect_to_pix(rect, page, dpi),
                            "hint": "",
                        }
                    )
            except Exception:
                pass

            try:
                unused: list[int] = []
                for img in page.get_images(full=True) or []:
                    xref = int(img[0])
                    if xref and xref not in painted_xrefs:
                        unused.append(xref)
                painted_anywhere = (
                    _painted_image_xrefs(pdf, pdf_bytes, password) if unused else set()
                )
                for xref in unused:
                    if len(items) >= MAX_ITEMS:
                        break
                    # Recurso compartilhado e pintado noutra página não é conteúdo oculto desta.
                    if xref in painted_anywhere:
                        continue
                    items.append(
                        {
                            "kind": "imagem",
                            "mechanisms": ["imagem_nao_pintada"],
                            "mechanism_label": _mechanism_label(["imagem_nao_pintada"]),
                            "sample": f"xref {xref} (recurso sem colocação)",
                            "xref": xref,
                            "bbox_pdf": None,
                            "bbox_px": None,
                            "hint": (
                                "Presente nos recursos e sem colocação no raster de nenhuma página."
                            ),
                        }
                    )
            except Exception:
                pass

            off_layers: list[dict[str, Any]] = []
            try:
                for xref, layer in (pdf.get_ocgs() or {}).items():
                    if not layer.get("on"):
                        off_layers.append(
                            {
                                "xref": int(xref),
                                "name": str(layer.get("name") or "")[:160],
                            }
                        )
            except Exception:
                off_layers = []

            pix = None  # noqa: F841
        finally:
            pdf.close()

    for idx, item in enumerate(items, start=1):
        item["ord"] = idx
        item["color"] = list(_PALETTE[(idx - 1) % len(_PALETTE)])

    page_num = page_index + 1
    return {
        "page_index": page_index,
        "page": page_num,
        "item_count": len(items),
        "items": items,
        "off_layers": off_layers,
        "dpi": dpi,
        "truncated": len(items) >= MAX_ITEMS,
        "method": (
            "Rastreio de texto (modo de pintura, opacidade, caixa vs área visível, "
            "cor vs fundo do raster, cobertura) e imagens (fora da página ou recurso "
            "sem colocação em nenhuma página). Recurso compartilhado pintado noutra "
            "página não entra como oculto desta página."
        ),
        "disclaimer": (
            "Indício de conteúdo não aparente no raster. Não é prova de adulteração. "
            "Tr 3 (OCR) e transparência podem ser legítimos. A reconstrução é uma vista "
            "forçada, distinta da aparência original da página."
        ),
        "summary_text": _summary(page_num, items, off_layers),
    }


def _summary(
    page_num: int, items: list[dict[str, Any]], off_layers: list[dict[str, Any]]
) -> str:
    lines = [f"Página {page_num}: {len(items)} elemento(s) oculto(s) ou pouco aparente(s)."]
    if off_layers:
        names = ", ".join(L.get("name") or str(L.get("xref")) for L in off_layers[:8])
        lines.append(f"Camadas OCG desligadas (documento): {names}")
    for it in items:
        sample = it.get("sample") or ""
        chunk = f"#{it['ord']} {it.get('kind')} · {it.get('mechanism_label')}"
        if sample:
            chunk += f" · «{sample}»"
        lines.append(chunk)
    return "\n".join(lines)


def parse_visible_ords(visible: str | None) -> set[int] | None:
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


def _render_page_base(
    pdf_bytes: bytes, page_index: int, password: str, dpi: float
) -> Image.Image:
    with _MUPDF_LOCK:
        pdf = _open_mupdf(pdf_bytes, password)
        try:
            if page_index < 0 or page_index >= pdf.page_count:
                raise PdfOpenError("Índice de página fora do intervalo.")
            page = pdf[page_index]
            mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            try:
                return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            finally:
                pix = None  # noqa: F841
        finally:
            pdf.close()


def render_hidden_overlay_png(
    pdf_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    analysis: dict[str, Any] | None = None,
    visible_ords: set[int] | None = None,
    fill_alpha: float = 0.32,
) -> tuple[bytes, dict[str, Any]]:
    data = analysis or analyze_page_hidden(
        pdf_bytes, page_index, password=password, dpi=dpi
    )
    base = _render_page_base(pdf_bytes, page_index, password, dpi)
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    alpha = int(max(0, min(1, fill_alpha)) * 255)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    page_area = base.size[0] * base.size[1]
    for item in data.get("items") or []:
        ord_v = item.get("ord")
        if visible_ords is not None and ord_v not in visible_ords:
            continue
        px = item.get("bbox_px")
        if not px or px[2] <= px[0] or px[3] <= px[1]:
            continue
        box_area = (px[2] - px[0]) * (px[3] - px[1])
        if page_area > 0 and box_area / page_area >= 0.85:
            continue
        color = tuple(item.get("color") or _PALETTE[0])
        x0, y0, x1, y1 = px
        draw.rectangle(
            [x0, y0, x1, y1],
            fill=(*color, alpha),
            outline=(*color, 230),
            width=2,
        )
        label = str(ord_v or "")
        draw.rectangle([x0 + 2, y0 + 2, x0 + 16, y0 + 14], fill=(*color, 230))
        draw.text((x0 + 5, y0 + 2), label, fill=(255, 255, 255, 255), font=font)
    composed = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    composed.save(buf, format="PNG")
    return buf.getvalue(), data


def _draw_hidden_text(
    draw: ImageDraw.ImageDraw,
    item: dict[str, Any],
    *,
    scale: float,
    color: tuple[int, int, int] | list[int],
) -> None:
    """Pinta cada glifo na origem/caixa original, preservando espaços."""
    fill = (int(color[0]), int(color[1]), int(color[2]), 255)
    font = _font(_item_font_px(item, scale))
    glyphs = item.get("glyphs") or []
    painted = False
    for glyph in glyphs:
        ch = str(glyph.get("ch") or "")
        if not ch or ch.isspace():
            continue
        origin = glyph.get("origin_pdf")
        if origin and len(origin) >= 2:
            draw.text(
                (float(origin[0]) * scale, float(origin[1]) * scale),
                ch,
                fill=fill,
                font=font,
                anchor="ls",
            )
            painted = True
            continue
        box = glyph.get("bbox_pdf")
        if box and len(box) >= 4:
            draw.text(
                (float(box[0]) * scale, float(box[3]) * scale),
                ch,
                fill=fill,
                font=font,
                anchor="ls",
            )
            painted = True
    if painted:
        return
    sample = item.get("sample") or ""
    bbox = item.get("bbox_pdf")
    if sample and bbox and len(bbox) >= 4:
        # Sem glifos: baseline aproximada no fundo da caixa original.
        draw.text(
            (float(bbox[0]) * scale, float(bbox[3]) * scale),
            sample,
            fill=fill,
            font=font,
            anchor="ls",
        )


def render_hidden_reconstruct_png(
    pdf_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    analysis: dict[str, Any] | None = None,
    visible_ords: set[int] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Raster da página + texto/imagem ocultos forçados a aparecer."""
    data = analysis or analyze_page_hidden(
        pdf_bytes, page_index, password=password, dpi=dpi
    )
    base = _render_page_base(pdf_bytes, page_index, password, dpi).convert("RGBA")
    draw = ImageDraw.Draw(base, "RGBA")
    banner_font = _font(11)
    scale = dpi / 72.0

    extracted: dict[int, Image.Image] = {}
    with _MUPDF_LOCK:
        pdf = _open_mupdf(pdf_bytes, password)
        try:
            for item in data.get("items") or []:
                if item.get("kind") != "imagem" or not item.get("xref"):
                    continue
                xref = int(item["xref"])
                if xref in extracted:
                    continue
                try:
                    info = pdf.extract_image(xref)
                    blob = info.get("image")
                    if blob:
                        extracted[xref] = Image.open(io.BytesIO(blob)).convert("RGBA")
                except Exception:
                    continue
        finally:
            pdf.close()

    for item in data.get("items") or []:
        ord_v = item.get("ord")
        if visible_ords is not None and ord_v not in visible_ords:
            continue
        color = tuple(item.get("color") or _PALETTE[0])
        bbox = item.get("bbox_pdf")
        if item.get("kind") == "imagem" and item.get("xref") and bbox:
            pic = extracted.get(int(item["xref"]))
            if pic:
                x0 = int(bbox[0] * scale)
                y0 = int(bbox[1] * scale)
                x1 = int(bbox[2] * scale)
                y1 = int(bbox[3] * scale)
                w, h = max(1, x1 - x0), max(1, y1 - y0)
                try:
                    pasted = pic.resize((w, h))
                    base.paste(pasted, (x0, y0), pasted)
                except Exception:
                    pass
        if item.get("kind") == "texto" and bbox:
            x0 = bbox[0] * scale
            y0 = bbox[1] * scale
            draw.rectangle(
                [x0, y0, bbox[2] * scale, bbox[3] * scale],
                outline=(*color, 180),
                width=1,
            )
            _draw_hidden_text(draw, item, scale=scale, color=color)

    # faixa de aviso
    draw.rectangle([0, 0, base.size[0], 16], fill=(120, 20, 80, 200))
    draw.text(
        (4, 3),
        "RECONSTRUCAO — conteudo oculto forcado (nao e a aparencia original)",
        fill=(255, 255, 255, 255),
        font=banner_font,
    )
    out = base.convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue(), data
