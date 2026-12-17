"""Comparação visual de páginas entre duas revisões incrementais do mesmo PDF."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pikepdf
import pymupdf
from PIL import Image, ImageDraw

from forensics.pdf.inspector.document import PdfOpenError
from forensics.pdf.inspector.visual import _MUPDF_LOCK

# Raster leve o bastante para UI; limiar filtra anti-aliasing residual.
DEFAULT_DPI = 72
DEFAULT_THRESHOLD = 0.002  # 0,2% dos pixels RGB distintos
MAX_PAGES = 80

# Evita subir a árvore /Pages e contaminar todas as páginas.
_SKIP_DICT_KEYS = frozenset(
    {
        "/Parent",
        "/P",
        "/Prev",
        "/Next",
        "/First",
        "/Last",
        "/Dests",
        "/Outlines",
        "/OpenAction",
        "/AA",
        "/Names",
    }
)


def _open_pdf(data: bytes, password: str = "") -> pymupdf.Document:
    pdf = pymupdf.open(stream=data, filetype="pdf")
    if pdf.needs_pass:
        if not pdf.authenticate(password or ""):
            pdf.close()
            raise PdfOpenError("Senha inválida ou necessária para abrir a revisão no PyMuPDF.")
    return pdf


def _pixmap(page: pymupdf.Page, dpi: float) -> pymupdf.Pixmap:
    mat = pymupdf.Matrix(dpi / 72.0, dpi / 72.0)
    return page.get_pixmap(matrix=mat, alpha=False)


def _align_arrays(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Recorta ao menor tamanho comum (páginas com MediaBox diferente)."""
    h = min(a.shape[0], b.shape[0])
    w = min(a.shape[1], b.shape[1])
    return a[:h, :w], b[:h, :w]


def _diff_mask_bool(pix_a: pymupdf.Pixmap, pix_b: pymupdf.Pixmap) -> np.ndarray:
    """Máscara booleana (H×W) dos pixels RGB distintos."""
    a = np.frombuffer(pix_a.samples, dtype=np.uint8).reshape(pix_a.height, pix_a.width, pix_a.n)
    b = np.frombuffer(pix_b.samples, dtype=np.uint8).reshape(pix_b.height, pix_b.width, pix_b.n)
    if a.shape != b.shape:
        a, b = _align_arrays(a, b)
        if a.size == 0:
            return np.zeros((0, 0), dtype=bool)
    return np.any(a != b, axis=2)


def _diff_ratio(pix_a: pymupdf.Pixmap, pix_b: pymupdf.Pixmap) -> float:
    changed = _diff_mask_bool(pix_a, pix_b)
    return float(changed.mean()) if changed.size else 0.0


def _diff_mask_png(pix_a: pymupdf.Pixmap, pix_b: pymupdf.Pixmap) -> bytes:
    a = np.frombuffer(pix_a.samples, dtype=np.uint8).reshape(pix_a.height, pix_a.width, pix_a.n)
    b = np.frombuffer(pix_b.samples, dtype=np.uint8).reshape(pix_b.height, pix_b.width, pix_b.n)
    a, b = _align_arrays(a, b)
    # Base: média; diferenças em vermelho.
    gray = ((a.astype(np.uint16) + b.astype(np.uint16)) // 2).astype(np.uint8)
    out = gray.copy()
    mask = np.any(a != b, axis=2)
    out[mask] = (220, 40, 40)
    buf = io.BytesIO()
    Image.fromarray(out, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


# Área mínima (px) e cobertura máxima da página para aceitar um blob do Δ pixel.
_BLOB_MIN_AREA = 16
_BLOB_MAX_PAGE_FRAC = 0.85
_COARSE_TYPED_PAGE_FRAC = 0.40
_BLOB_MAX_COUNT = 48


def connected_component_bboxes(
    mask: np.ndarray,
    *,
    min_area: int = _BLOB_MIN_AREA,
    pad: int = 3,
    max_blobs: int = _BLOB_MAX_COUNT,
    max_page_frac: float = _BLOB_MAX_PAGE_FRAC,
) -> list[list[int]]:
    """Bboxes [x0,y0,x1,y1] de componentes conexos da máscara Δ pixel.

    Descarta componentes quase do tamanho da página (ruído global / MediaBox).
    """
    if mask.size == 0 or not mask.any():
        return []
    import cv2

    h, w = int(mask.shape[0]), int(mask.shape[1])
    page_area = max(1, h * w)
    binary = (mask.astype(np.uint8) * 255)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    _n_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        binary, connectivity=8
    )
    boxes: list[list[int]] = []
    # Ordenar por área desc. (stats[0] = fundo)
    order = sorted(
        range(1, stats.shape[0]),
        key=lambda i: int(stats[i, cv2.CC_STAT_AREA]),
        reverse=True,
    )
    for i in order:
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        x = int(stats[i, cv2.CC_STAT_LEFT])
        y = int(stats[i, cv2.CC_STAT_TOP])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        if (bw * bh) / page_area >= max_page_frac:
            continue
        x0 = max(0, x - pad)
        y0 = max(0, y - pad)
        x1 = min(w, x + bw + pad)
        y1 = min(h, y + bh + pad)
        if x1 <= x0 or y1 <= y0:
            continue
        boxes.append([x0, y0, x1, y1])
        if len(boxes) >= max_blobs:
            break
    return boxes


def _bbox_page_frac(bbox_px: list[int] | tuple[int, ...] | None, page_w: int, page_h: int) -> float:
    if not bbox_px or page_w <= 0 or page_h <= 0:
        return 0.0
    x0, y0, x1, y1 = bbox_px
    return max(0, x1 - x0) * max(0, y1 - y0) / float(page_w * page_h)


def _is_coarse_typed_box(box: dict[str, Any], page_w: int, page_h: int) -> bool:
    """Contents/Page (ou união grosseira) que cobre boa parte da página."""
    kind = box.get("kind")
    if kind not in {"contents", "page", "stream"}:
        return False
    if box.get("needs_pixel_localize"):
        return True
    return _bbox_page_frac(box.get("bbox_px"), page_w, page_h) >= _COARSE_TYPED_PAGE_FRAC


def pixel_diff_component_bboxes(
    before_bytes: bytes,
    after_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> list[list[int]]:
    """Componentes conexos do Δ pixel entre as duas revisões na mesma página."""
    with _MUPDF_LOCK:
        before = _open_pdf(before_bytes, password)
        after = _open_pdf(after_bytes, password)
        try:
            if (
                page_index < 0
                or page_index >= before.page_count
                or page_index >= after.page_count
            ):
                return []
            pix_a = _pixmap(before[page_index], dpi)
            pix_b = _pixmap(after[page_index], dpi)
            try:
                mask = _diff_mask_bool(pix_a, pix_b)
            finally:
                pix_a = None  # noqa: F841
                pix_b = None  # noqa: F841
        finally:
            before.close()
            after.close()
    return connected_component_bboxes(mask)


def merge_typed_and_pixel_overlay_boxes(
    typed_boxes: list[dict[str, Any]],
    before_bytes: bytes,
    after_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    page_w: int | None = None,
    page_h: int | None = None,
) -> list[dict[str, Any]]:
    """Mantém bboxes tipados locais; troca Contents/Page grosseiros por blobs do Δ pixel.

    Cada entrada ganha ``source``: ``typed`` | ``pixel_visual``.
    """
    # Dimensão da página (revisão depois, se existir).
    if page_w is None or page_h is None:
        with _MUPDF_LOCK:
            after = _open_pdf(after_bytes, password)
            try:
                if page_index < after.page_count:
                    pix = _pixmap(after[page_index], dpi)
                    try:
                        page_w, page_h = pix.width, pix.height
                    finally:
                        pix = None  # noqa: F841
                else:
                    before = _open_pdf(before_bytes, password)
                    try:
                        pix = _pixmap(before[page_index], dpi)
                        try:
                            page_w, page_h = pix.width, pix.height
                        finally:
                            pix = None  # noqa: F841
                    finally:
                        before.close()
            finally:
                after.close()
    assert page_w is not None and page_h is not None

    out: list[dict[str, Any]] = []
    needs_pixel = False
    for box in typed_boxes:
        entry = dict(box)
        entry.setdefault("source", "typed")
        if _is_coarse_typed_box(entry, page_w, page_h):
            needs_pixel = True
            entry["bbox_px"] = None
            entry["bbox_pdf"] = None
            entry["needs_pixel_localize"] = True
            entry["note"] = (
                (entry.get("note") or "")
                + ("; " if entry.get("note") else "")
                + "Geometria tipada grosseira; localização via Δ pixel"
            ).strip("; ")
        out.append(entry)

    if not needs_pixel:
        # Contents/Page/stream sem bbox, ou nenhum tipado local — tentar Δ pixel.
        if any(
            b.get("kind") in {"contents", "page", "stream"} and not b.get("bbox_px")
            for b in out
        ):
            needs_pixel = True
        elif out and not any(b.get("bbox_px") for b in out):
            needs_pixel = True

    if not needs_pixel:
        return out

    blobs = pixel_diff_component_bboxes(
        before_bytes, after_bytes, page_index, password=password, dpi=dpi
    )
    for i, bbox in enumerate(blobs):
        out.append(
            {
                "object": None,
                "kind": "pixel_region",
                "source": "pixel_visual",
                "bbox_pdf": None,
                "bbox_px": bbox,
                "note": (
                    f"Região visual Δ pixel #{i + 1} "
                    "(não é precisão de operador do content stream)"
                ),
            }
        )
    return out


def summarize_visual_revision_diff(
    before_bytes: bytes,
    after_bytes: bytes,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    threshold: float = DEFAULT_THRESHOLD,
    max_pages: int = MAX_PAGES,
) -> dict[str, Any]:
    """Lista apenas páginas com diferença raster (ou presentes só em um lado)."""
    with _MUPDF_LOCK:
        before = _open_pdf(before_bytes, password)
        after = _open_pdf(after_bytes, password)
        try:
            n_before = before.page_count
            n_after = after.page_count
            n = max(n_before, n_after)
            if n > max_pages:
                raise PdfOpenError(
                    f"Demasiadas páginas para comparação visual ({n} > {max_pages})."
                )
            changed: list[dict[str, Any]] = []
            for index in range(n):
                if index >= n_before:
                    changed.append(
                        {
                            "index": index,
                            "page": index + 1,
                            "status": "only_after",
                            "diff_ratio": 1.0,
                        }
                    )
                    continue
                if index >= n_after:
                    changed.append(
                        {
                            "index": index,
                            "page": index + 1,
                            "status": "only_before",
                            "diff_ratio": 1.0,
                        }
                    )
                    continue
                pix_a = _pixmap(before[index], dpi)
                pix_b = _pixmap(after[index], dpi)
                try:
                    ratio = _diff_ratio(pix_a, pix_b)
                finally:
                    pix_a = None  # noqa: F841
                    pix_b = None  # noqa: F841
                if ratio >= threshold:
                    changed.append(
                        {
                            "index": index,
                            "page": index + 1,
                            "status": "changed",
                            "diff_ratio": round(ratio, 6),
                        }
                    )
            return {
                "pages_before": n_before,
                "pages_after": n_after,
                "changed_count": len(changed),
                "changed_pages": changed,
                "dpi": dpi,
                "threshold": threshold,
                "method": (
                    "Rasterização PyMuPDF lado a lado; só páginas com diferença de pixels "
                    f"≥ {threshold:.4%} (ou presentes em apenas uma revisão)."
                ),
            }
        finally:
            before.close()
            after.close()


def render_revision_page_png(
    data: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> bytes:
    with _MUPDF_LOCK:
        pdf = _open_pdf(data, password)
        try:
            if page_index < 0 or page_index >= pdf.page_count:
                raise PdfOpenError("Índice de página fora do intervalo desta revisão.")
            pix = _pixmap(pdf[page_index], dpi)
            try:
                return pix.tobytes("png")
            finally:
                pix = None  # noqa: F841
        finally:
            pdf.close()


def render_revision_diff_png(
    before_bytes: bytes,
    after_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> bytes:
    with _MUPDF_LOCK:
        before = _open_pdf(before_bytes, password)
        after = _open_pdf(after_bytes, password)
        try:
            if page_index < 0 or page_index >= before.page_count or page_index >= after.page_count:
                raise PdfOpenError("Máscara de diferença exige a página nos dois lados.")
            pix_a = _pixmap(before[page_index], dpi)
            pix_b = _pixmap(after[page_index], dpi)
            try:
                return _diff_mask_png(pix_a, pix_b)
            finally:
                pix_a = None  # noqa: F841
                pix_b = None  # noqa: F841
        finally:
            before.close()
            after.close()


def _png_to_rgb(png: bytes) -> Image.Image:
    return Image.open(io.BytesIO(png)).convert("RGB")


def _pad_to_height(img: Image.Image, height: int) -> Image.Image:
    if img.height == height:
        return img
    canvas = Image.new("RGB", (img.width, height), (255, 255, 255))
    canvas.paste(img, (0, 0))
    return canvas


def compose_revision_trio_png(
    before_png: bytes,
    after_png: bytes,
    diff_png: bytes,
    *,
    gap: int = 8,
) -> bytes:
    """Monta Rₐ | Rᵦ | diff horizontalmente (mesma altura, fundo branco)."""
    left = _png_to_rgb(before_png)
    mid = _png_to_rgb(after_png)
    right = _png_to_rgb(diff_png)
    height = max(left.height, mid.height, right.height)
    left, mid, right = (
        _pad_to_height(left, height),
        _pad_to_height(mid, height),
        _pad_to_height(right, height),
    )
    width = left.width + mid.width + right.width + 2 * gap
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    x = 0
    for part in (left, mid, right):
        canvas.paste(part, (x, 0))
        x += part.width + gap
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def render_revision_trio_png(
    before_bytes: bytes,
    after_bytes: bytes,
    page_index: int,
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> bytes:
    before_png = render_revision_page_png(
        before_bytes, page_index, password=password, dpi=dpi
    )
    after_png = render_revision_page_png(
        after_bytes, page_index, password=password, dpi=dpi
    )
    diff_png = render_revision_diff_png(
        before_bytes, after_bytes, page_index, password=password, dpi=dpi
    )
    return compose_revision_trio_png(before_png, after_png, diff_png)


def _parse_obj_key(key: str) -> tuple[int, int] | None:
    parts = key.strip().split()
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def _pdf_rect_to_pix(
    rect: pymupdf.Rect, page: pymupdf.Page, dpi: float
) -> tuple[int, int, int, int]:
    """Converte retângulo no espaço da página PyMuPDF para pixels do pixmap."""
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
        return (0, 0, 0, 0)
    return (x0, y0, x1, y1)


def _classify_pike_obj(obj: Any) -> str:
    if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
        return "other"
    subtype = str(obj.get("/Subtype", ""))
    typ = str(obj.get("/Type", ""))
    if typ == "/Annot" or subtype in {
        "/Link",
        "/Text",
        "/FreeText",
        "/Square",
        "/Circle",
        "/Highlight",
        "/Underline",
        "/StrikeOut",
        "/Stamp",
        "/Ink",
        "/Popup",
        "/Widget",
        "/Redact",
    }:
        return "annot"
    if subtype == "/Image":
        return "image"
    if subtype == "/Form":
        return "form"
    if typ == "/Page":
        return "page"
    if isinstance(obj, pikepdf.Stream) and (
        typ == "/Contents" or (typ == "" and "/Length" in obj and "/Subtype" not in obj)
    ):
        # Stream de conteúdo tipicamente sem /Subtype
        return "contents"
    if isinstance(obj, pikepdf.Stream):
        return "stream"
    return "other"


def resolve_object_bboxes_on_page(
    pdf_bytes: bytes,
    page_index: int,
    object_keys: list[str] | set[str],
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> list[dict[str, Any]]:
    """Resolve bboxes em user space + pixels para objetos alterados na página.

    Adquire ``_MUPDF_LOCK`` internamente. Não chamar de outro trecho que já
    segure o mesmo Lock (não é reentrante).
    """
    results: list[dict[str, Any]] = []
    pike = _open_pike(pdf_bytes, password)
    try:
        if page_index < 0 or page_index >= len(pike.pages):
            return results
        page_dict = pike.pages[page_index]
        contents_keys: set[str] = set()
        contents = page_dict.get("/Contents")
        if contents is not None:
            streams = contents if isinstance(contents, pikepdf.Array) else [contents]
            for s in streams:
                ks = _key_str(s)
                if ks:
                    contents_keys.add(ks)

        with _MUPDF_LOCK:
            mupdf = _open_pdf(pdf_bytes, password)
            try:
                if page_index >= mupdf.page_count:
                    return results
                page = mupdf[page_index]
                try:
                    image_info = page.get_image_info(xrefs=True)
                except Exception:
                    image_info = []
                try:
                    xobjects = page.get_xobjects()
                except Exception:
                    xobjects = []

                for key in object_keys:
                    parsed = _parse_obj_key(key)
                    if not parsed:
                        continue
                    num, gen = parsed
                    try:
                        obj = pike.get_object((num, gen))
                    except Exception:
                        results.append(
                            {
                                "object": key,
                                "kind": "missing",
                                "bbox_pdf": None,
                                "bbox_px": None,
                                "note": "Objeto ausente nesta revisão",
                            }
                        )
                        continue
                    kind = _classify_pike_obj(obj)
                    rects: list[pymupdf.Rect] = []
                    note = ""

                    if kind == "annot":
                        try:
                            raw = obj.get("/Rect")
                            if raw is not None and len(raw) >= 4:
                                rects.append(
                                    pymupdf.Rect(
                                        float(raw[0]),
                                        float(raw[1]),
                                        float(raw[2]),
                                        float(raw[3]),
                                    )
                                )
                        except Exception:
                            note = "Annot sem /Rect legível"
                        if not rects:
                            for xref, _at, _ in page.annot_xrefs() or []:
                                if xref == num:
                                    annot = page.load_annot(xref)
                                    if annot:
                                        rects.append(pymupdf.Rect(annot.rect))
                                    break

                    elif kind == "image":
                        for info in image_info:
                            if int(info.get("xref") or 0) == num:
                                bbox = info.get("bbox")
                                if bbox:
                                    rects.append(pymupdf.Rect(bbox))
                        if not rects:
                            note = "Imagem sem bbox de colocação na página"

                    elif kind == "form":
                        for xo in xobjects:
                            if isinstance(xo, dict):
                                if int(xo.get("xref") or 0) == num and xo.get("bbox"):
                                    rects.append(pymupdf.Rect(xo["bbox"]))
                            elif isinstance(xo, (list, tuple)) and len(xo) >= 4:
                                if int(xo[0]) == num:
                                    rects.append(pymupdf.Rect(xo[3]))
                        if not rects:
                            note = "Form XObject sem bbox de colocação"

                    elif kind == "page":
                        # Página inteira não é localização útil — Δ pixel no overlay.
                        results.append(
                            {
                                "object": key,
                                "kind": kind,
                                "source": "typed",
                                "bbox_pdf": None,
                                "bbox_px": None,
                                "needs_pixel_localize": True,
                                "note": "Objeto /Page: localização via Δ pixel (não MediaBox)",
                            }
                        )
                        continue

                    elif kind in {"contents", "stream"} and key in contents_keys:
                        # Stream de conteúdo = objeto inteiro; não fingir união local.
                        results.append(
                            {
                                "object": key,
                                "kind": kind,
                                "source": "typed",
                                "bbox_pdf": None,
                                "bbox_px": None,
                                "needs_pixel_localize": True,
                                "note": "Contents sem geometria tipada local; usar Δ pixel",
                            }
                        )
                        continue

                    else:
                        note = f"Sem geometria tipada ({kind})"

                    if not rects:
                        results.append(
                            {
                                "object": key,
                                "kind": kind,
                                "source": "typed",
                                "bbox_pdf": None,
                                "bbox_px": None,
                                "note": note or "Sem bbox",
                            }
                        )
                        continue

                    union = rects[0]
                    for r in rects[1:]:
                        union |= r
                    px = _pdf_rect_to_pix(union, page, dpi)
                    results.append(
                        {
                            "object": key,
                            "kind": kind,
                            "source": "typed",
                            "bbox_pdf": [
                                round(union.x0, 2),
                                round(union.y0, 2),
                                round(union.x1, 2),
                                round(union.y1, 2),
                            ],
                            "bbox_px": list(px) if px != (0, 0, 0, 0) else None,
                            "note": note,
                        }
                    )
            finally:
                mupdf.close()
    finally:
        pike.close()
    return results


_OVERLAY_COLORS = {
    # tipado (annot/imagem/form)
    "typed": {"fill": (220, 40, 40), "outline": (180, 20, 20)},
    # região do Δ pixel (Contents/Page localizados visualmente)
    "pixel_visual": {"fill": (230, 150, 20), "outline": (180, 110, 10)},
}


def _paint_overlay_boxes(
    base: Image.Image,
    boxes: list[dict[str, Any]],
    *,
    fill_alpha: float = 0.35,
) -> bytes:
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    alpha = int(max(0, min(1, fill_alpha)) * 255)
    for box in boxes:
        px = box.get("bbox_px")
        if not px or px[2] <= px[0] or px[3] <= px[1]:
            continue
        source = box.get("source") or "typed"
        colors = _OVERLAY_COLORS.get(source, _OVERLAY_COLORS["typed"])
        fr, fg, fb = colors["fill"]
        or_, og, ob = colors["outline"]
        x0, y0, x1, y1 = px
        draw.rectangle(
            [x0, y0, x1, y1],
            fill=(fr, fg, fb, alpha),
            outline=(or_, og, ob, 220),
            width=2,
        )
    composed = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    composed.save(buf, format="PNG")
    return buf.getvalue()


def render_object_overlay_png(
    pdf_bytes: bytes,
    page_index: int,
    object_keys: list[str] | set[str],
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    fill_alpha: float = 0.35,
    boxes: list[dict[str, Any]] | None = None,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Raster da página com retângulos semi-transparentes nos bboxes dos objetos."""
    if boxes is None:
        boxes = resolve_object_bboxes_on_page(
            pdf_bytes, page_index, object_keys, password=password, dpi=dpi
        )
    with _MUPDF_LOCK:
        pdf = _open_pdf(pdf_bytes, password)
        try:
            if page_index < 0 or page_index >= pdf.page_count:
                raise PdfOpenError("Índice de página fora do intervalo desta revisão.")
            page = pdf[page_index]
            pix = _pixmap(page, dpi)
            try:
                base = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            finally:
                pix = None  # noqa: F841
        finally:
            pdf.close()

    return _paint_overlay_boxes(base, boxes, fill_alpha=fill_alpha), boxes


def render_revision_object_overlay_png(
    before_bytes: bytes,
    after_bytes: bytes,
    page_index: int,
    object_keys: list[str] | set[str],
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
) -> tuple[bytes, list[dict[str, Any]]]:
    """Overlay na revisão *depois* (ou before se só existir lá), tipado + blobs Δ pixel."""
    with _MUPDF_LOCK:
        after = _open_pdf(after_bytes, password)
        try:
            n_after = after.page_count
        finally:
            after.close()
        before = _open_pdf(before_bytes, password)
        try:
            n_before = before.page_count
        finally:
            before.close()

    if page_index < n_after:
        target = after_bytes
    elif page_index < n_before:
        target = before_bytes
    else:
        raise PdfOpenError("Página inexistente nas duas revisões.")

    typed = resolve_object_bboxes_on_page(
        target, page_index, object_keys, password=password, dpi=dpi
    )
    if page_index < n_before and page_index < n_after:
        boxes = merge_typed_and_pixel_overlay_boxes(
            typed,
            before_bytes,
            after_bytes,
            page_index,
            password=password,
            dpi=dpi,
        )
    else:
        boxes = [{**b, "source": b.get("source") or "typed"} for b in typed]

    return render_object_overlay_png(
        target,
        page_index,
        object_keys,
        password=password,
        dpi=dpi,
        boxes=boxes,
    )


def _key_str(obj: Any) -> str | None:
    if isinstance(obj, pikepdf.Object) and obj.is_indirect:
        num, gen = obj.objgen
        return f"{num} {gen}"
    return None


def _walk_page_refs(obj: Any, out: set[str], seen: set[tuple[int, int]], depth: int = 0) -> None:
    """Fecha referências a partir da página (Contents, Resources, Annots, …)."""
    if depth > 40 or obj is None:
        return
    # Page wrapper → dicionário subjacente.
    if type(obj).__name__ == "Page" or isinstance(obj, pikepdf.Page):
        try:
            obj = obj.obj  # type: ignore[attr-defined]
        except Exception:
            pass
    if isinstance(obj, pikepdf.Object) and obj.is_indirect:
        key = obj.objgen
        if key in seen:
            return
        seen.add(key)
        out.add(f"{key[0]} {key[1]}")
    if isinstance(obj, pikepdf.Array):
        for item in obj:
            _walk_page_refs(item, out, seen, depth + 1)
        return
    if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
        for name, value in obj.items():
            if str(name) in _SKIP_DICT_KEYS:
                continue
            _walk_page_refs(value, out, seen, depth + 1)


def _page_object_keys(pdf: pikepdf.Pdf, page_index: int) -> set[str]:
    page = pdf.pages[page_index]
    out: set[str] = set()
    seen: set[tuple[int, int]] = set()
    _walk_page_refs(page, out, seen)
    return out


def _open_pike(data: bytes, password: str = "") -> pikepdf.Pdf:
    try:
        return pikepdf.open(
            io.BytesIO(data),
            password=password or "",
            attempt_recovery=False,
            inherit_page_attributes=False,
        )
    except Exception as exc:  # noqa: BLE001
        raise PdfOpenError(f"Falha ao abrir revisão com pikepdf: {exc}") from exc


def map_changed_objects_to_pages(
    before_bytes: bytes,
    after_bytes: bytes,
    changed_object_keys: set[str],
    *,
    password: str = "",
    max_pages: int = MAX_PAGES,
) -> dict[str, Any]:
    """Associa chaves ``\"N G\"`` alteradas às páginas que as referenciam."""
    before = _open_pike(before_bytes, password)
    after = _open_pike(after_bytes, password)
    try:
        n_before = len(before.pages)
        n_after = len(after.pages)
        n = max(n_before, n_after)
        if n > max_pages:
            raise PdfOpenError(
                f"Demasiadas páginas para mapeamento objeto→página ({n} > {max_pages})."
            )
        page_hits: dict[int, set[str]] = {}
        for index in range(n):
            keys: set[str] = set()
            if index < n_before:
                keys |= _page_object_keys(before, index)
            if index < n_after:
                keys |= _page_object_keys(after, index)
            hit = keys & changed_object_keys
            if hit:
                page_hits[index] = hit
        mapped = set().union(*page_hits.values()) if page_hits else set()
        unmapped = sorted(
            changed_object_keys - mapped,
            key=lambda s: tuple(map(int, s.split())),
        )
        return {
            "pages_before": n_before,
            "pages_after": n_after,
            "page_hits": {str(i): sorted(v) for i, v in sorted(page_hits.items())},
            "unmapped_objects": unmapped,
        }
    finally:
        before.close()
        after.close()


def summarize_object_driven_revision_diff(
    before_bytes: bytes,
    after_bytes: bytes,
    object_diff: dict[str, Any],
    *,
    password: str = "",
    dpi: float = DEFAULT_DPI,
    threshold: float = DEFAULT_THRESHOLD,
    max_pages: int = MAX_PAGES,
) -> dict[str, Any]:
    """Páginas inferidas pelos objetos alterados; raster só para essas páginas.

    Objetos sem vínculo a página ficam em ``unmapped_objects`` (ex.: /Info).
    Páginas com mudança estrutural mas Δ pixel baixo ainda entram (status
    ``object_changed``) — a imagem de diferença pode ser quase vazia.
    """
    changes = object_diff.get("Alterações por objeto") or {}
    if not isinstance(changes, dict):
        raise PdfOpenError("Diff de objetos inválido")
    changed_keys = set(changes.keys())
    mapping = map_changed_objects_to_pages(
        before_bytes,
        after_bytes,
        changed_keys,
        password=password,
        max_pages=max_pages,
    )
    page_hits: dict[str, list[str]] = mapping["page_hits"]
    changed_pages: list[dict[str, Any]] = []
    pending_bbox: list[tuple[int, list[str], str, float, str]] = []

    with _MUPDF_LOCK:
        before_pdf = _open_pdf(before_bytes, password)
        after_pdf = _open_pdf(after_bytes, password)
        try:
            for index_str, objs in sorted(page_hits.items(), key=lambda x: int(x[0])):
                index = int(index_str)
                n_b = before_pdf.page_count
                n_a = after_pdf.page_count
                if index >= n_b:
                    changed_pages.append(
                        {
                            "index": index,
                            "page": index + 1,
                            "status": "only_after",
                            "diff_ratio": 1.0,
                            "changed_objects": objs,
                        }
                    )
                    continue
                if index >= n_a:
                    changed_pages.append(
                        {
                            "index": index,
                            "page": index + 1,
                            "status": "only_before",
                            "diff_ratio": 1.0,
                            "changed_objects": objs,
                        }
                    )
                    continue
                pix_a = _pixmap(before_pdf[index], dpi)
                pix_b = _pixmap(after_pdf[index], dpi)
                try:
                    ratio = _diff_ratio(pix_a, pix_b)
                finally:
                    pix_a = None  # noqa: F841
                    pix_b = None  # noqa: F841
                status = "changed" if ratio >= threshold else "object_changed"
                pending_bbox.append((index, objs, status, round(ratio, 6), "after"))
        finally:
            before_pdf.close()
            after_pdf.close()

    # Bboxes fora do lock anterior (resolve / pixel blobs também usam o Lock).
    n_b = mapping["pages_before"]
    n_a = mapping["pages_after"]
    for index, objs, status, ratio, _side in pending_bbox:
        target_bytes = after_bytes if index < n_a else before_bytes
        try:
            typed = resolve_object_bboxes_on_page(
                target_bytes, index, objs, password=password, dpi=dpi
            )
            if index < n_b and index < n_a:
                boxes = merge_typed_and_pixel_overlay_boxes(
                    typed,
                    before_bytes,
                    after_bytes,
                    index,
                    password=password,
                    dpi=dpi,
                )
            else:
                boxes = [{**b, "source": b.get("source") or "typed"} for b in typed]
        except Exception:
            boxes = []
        typed_n = sum(
            1 for b in boxes if b.get("source") == "typed" and b.get("bbox_px")
        )
        pixel_n = sum(
            1 for b in boxes if b.get("source") == "pixel_visual" and b.get("bbox_px")
        )
        changed_pages.append(
            {
                "index": index,
                "page": index + 1,
                "status": status,
                "diff_ratio": ratio,
                "changed_objects": objs,
                "object_bboxes": boxes,
                "bbox_count": typed_n + pixel_n,
                "typed_bbox_count": typed_n,
                "pixel_bbox_count": pixel_n,
            }
        )
    changed_pages.sort(key=lambda row: row["index"])

    return {
        "mode": "object",
        "pages_before": mapping["pages_before"],
        "pages_after": mapping["pages_after"],
        "changed_count": len(changed_pages),
        "changed_pages": changed_pages,
        "unmapped_objects": mapping["unmapped_objects"],
        "changed_object_count": len(changed_keys),
        "dpi": dpi,
        "threshold": threshold,
        "method": (
            "Páginas inferidas pelos objetos alterados (N G). "
            "Overlay: vermelho = bbox tipado (annot/imagem/form); "
            "âmbar = região do Δ pixel quando Contents/Page não têm geometria local "
            "(não é diff de operadores). "
            "side=diff continua sendo máscara pixel da página. "
            "Objetos sem /Page → unmapped_objects."
        ),
        "overlay_legend": {
            "typed": "BBox tipado (annot / imagem / form)",
            "pixel_visual": "Região visual do Δ pixel (Contents/Page)",
        },
    }
