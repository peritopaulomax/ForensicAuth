"""
Overlay de regiões associadas a marcadores Adobe /TouchUp_TextEdit.

Categorias de realce:
  - bloco:    operadores do BT...ET imediatamente após (ou contendo) o marcador
  - segmento: demais texto/desenho até próximo marcador, Q ou EMC
  - fonte:    texto em recurso C<n>_<n> (padrão Acrobat) fora de segmento

Técnica: instrumentação RGB do índice do operador (pikepdf) + get_texttrace /
get_drawings (PyMuPDF). O PDF original nunca é alterado.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pikepdf
import pymupdf

LOG = logging.getLogger(__name__)

TEXT_OPS = {"Tj", "TJ", "'", '"'}
PAINT_OPS = {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"}
ACROBAT_FONT_RE = re.compile(r"^C\d+_\d+$")

# RGB 0–1 para preenchimento translúcido (mesmo estilo dos overlays por fonte)
_CAT_RGB = {
    "bloco": (0.90, 0.15, 0.12),      # vermelho
    "segmento": (1.0, 0.55, 0.05),    # laranja
    "fonte": (0.55, 0.25, 0.80),      # roxo — C<n>_<n> fora de segmento
}
_CAT_LABEL = {
    "bloco": "bloco (BT após marcador)",
    "segmento": "segmento (até próximo marcador/Q/EMC)",
    "fonte": "fonte Acrobat C<n>_<n> (sem marcador)",
}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_touchup(operands: Any, op: str) -> bool:
    if op not in ("MP", "DP", "BMC", "BDC") or not operands:
        return False
    return "touchup" in str(operands[0]).lower()


def _color_key(color: Any) -> Optional[int]:
    if not color or len(color) < 3:
        return None
    r, g, b = (round(v * 255) for v in color[:3])
    return (r << 16) | (g << 8) | b


class TouchUpScanner:
    """Varre content streams, registra marcadores e instrumenta operadores."""

    def __init__(self, pdf: pikepdf.Pdf) -> None:
        self.pdf = pdf
        self.records: List[Dict[str, Any]] = []
        self.markers: List[Dict[str, Any]] = []
        self.done_forms: Dict[Tuple[int, int], bool] = {}
        self.warnings: List[str] = []

    @staticmethod
    def encode_idx_color(idx: int) -> List[Any]:
        return [
            pikepdf.Object.parse(f"{v / 255:.6f}".encode())
            for v in ((idx >> 16) & 255, (idx >> 8) & 255, idx & 255)
        ]

    def _font_base(self, resources: Any, name: str) -> str:
        try:
            fonts = resources.get("/Font") if resources is not None else None
            if fonts is None:
                return ""
            f = fonts["/" + name] if not str(name).startswith("/") else fonts[name]
            return str(f.get("/BaseFont", "")).lstrip("/")
        except Exception:
            return ""

    def walk(
        self, ops: Any, resources: Any, label: str, page_no: int
    ) -> List[Tuple[Any, Any]]:
        new: List[Tuple[Any, Any]] = []
        font, size = "", 0.0
        gs_stack: List[Tuple[str, float]] = []
        in_bt = False
        cur_marker: Optional[int] = None
        q_depth = 0
        mc_depth = 0
        seg_q = seg_mc = 0
        last_bt_ops: List[int] = []
        cur_bt_ops: List[int] = []
        block_pending = False
        block_active = False

        for i, (operands, op_obj) in enumerate(ops):
            op = str(op_obj)
            if _is_touchup(operands, op):
                mid = len(self.markers) + 1
                if cur_marker:
                    self.markers[cur_marker - 1]["end_reason"] = (
                        f"próximo marcador (#{mid})"
                    )
                self.markers.append(
                    {
                        "id": mid,
                        "page": page_no,
                        "stream": label,
                        "op_index": i,
                        "tag": str(operands[0]),
                        "op": op,
                        "inside_bt": in_bt,
                        "prev_bt": list(last_bt_ops),
                        "end_reason": "fim do fluxo",
                    }
                )
                cur_marker = mid
                seg_q, seg_mc = q_depth, mc_depth
                block_pending = not in_bt
                block_active = in_bt
                new.append((operands, op_obj))
                continue

            if op == "q":
                gs_stack.append((font, size))
                q_depth += 1
            elif op == "Q" and gs_stack:
                font, size = gs_stack.pop()
                q_depth -= 1
                if (
                    cur_marker
                    and q_depth < seg_q
                    and not block_active
                    and not block_pending
                ):
                    self.markers[cur_marker - 1]["end_reason"] = f"Q no operador {i}"
                    cur_marker = None
                    block_pending = False
            elif op in ("BMC", "BDC"):
                mc_depth += 1
            elif op == "EMC":
                mc_depth -= 1
                if (
                    cur_marker
                    and mc_depth < seg_mc
                    and not block_active
                    and not block_pending
                ):
                    self.markers[cur_marker - 1]["end_reason"] = f"EMC no operador {i}"
                    cur_marker = None
                    block_pending = False
            elif op == "BT":
                in_bt = True
                cur_bt_ops = []
                if block_pending:
                    block_active, block_pending = True, False
            elif op == "ET":
                in_bt = False
                block_active = False
                if cur_bt_ops:
                    last_bt_ops = cur_bt_ops
            elif op == "Tf" and len(operands) >= 2:
                font = str(operands[0]).lstrip("/")
                try:
                    size = float(operands[1])
                except (TypeError, ValueError):
                    size = 0.0
            elif op == "Do" and operands:
                self._enter_form(resources, operands[0], label, page_no)

            if op in TEXT_OPS or op in PAINT_OPS:
                idx = len(self.records) + 1
                kind = "texto" if op in TEXT_OPS else "desenho"
                assoc = ""
                if cur_marker:
                    assoc = (
                        "bloco"
                        if (kind == "texto" and block_active)
                        else "segmento"
                    )
                self.records.append(
                    {
                        "idx": idx,
                        "page": page_no,
                        "stream": label,
                        "op_index": i,
                        "op": op,
                        "kind": kind,
                        "font": font if kind == "texto" else "",
                        "size": size if kind == "texto" else "",
                        "basefont": (
                            self._font_base(resources, font)
                            if kind == "texto" and font
                            else ""
                        ),
                        "marker": cur_marker or "",
                        "assoc": assoc,
                        "acrobat_font": bool(
                            kind == "texto" and ACROBAT_FONT_RE.match(font or "")
                        ),
                        "text": "",
                        "bbox": None,
                        "hits": 0,
                    }
                )
                if kind == "texto":
                    cur_bt_ops.append(idx)
                c = self.encode_idx_color(idx)
                new.append((c, pikepdf.Operator("rg")))
                new.append((c, pikepdf.Operator("RG")))
            new.append((operands, op_obj))
        return new

    def _enter_form(
        self, resources: Any, name: Any, parent_label: str, page_no: int
    ) -> None:
        try:
            xobjects = resources.get("/XObject") if resources is not None else None
            if xobjects is None:
                return
            xo = xobjects[name]
        except Exception:
            return
        if xo.get("/Subtype") != "/Form":
            return
        key = xo.objgen
        if key in self.done_forms:
            return
        self.done_forms[key] = True
        res = xo.get("/Resources", resources)
        label = f"{parent_label} > XObject {name} (obj {key[0]})"
        try:
            rewritten = self.walk(pikepdf.parse_content_stream(xo), res, label, page_no)
            xo.write(pikepdf.unparse_content_stream(rewritten))
        except Exception as exc:
            self.warnings.append(f"Form {label} ignorado: {exc}")


def run_touchup_overlay(
    input_pdf: str | Path,
    output_pdf: str | Path,
    legend_txt: str | Path,
    *,
    opacity: float = 0.42,
    csv_path: Optional[str | Path] = None,
    highlight_acrobat_fonts: bool = True,
) -> Dict[str, Any]:
    """
    Gera PDF anotado + legenda (+ CSV) para regiões TouchUp_TextEdit.

    Returns meta com markers_count, rectangles, mode=touchup, etc.
    """
    src = Path(input_pdf).expanduser().resolve()
    out_pdf = Path(output_pdf).expanduser().resolve()
    out_txt = Path(legend_txt).expanduser().resolve()
    op = max(0.05, min(1.0, float(opacity)))
    sha_before = _sha256_file(src)

    pdf = pikepdf.open(src)
    scanner = TouchUpScanner(pdf)
    try:
        for pno, page in enumerate(pdf.pages, 1):
            rec = page.obj.get("/Resources", pikepdf.Dictionary())
            try:
                ops = pikepdf.parse_content_stream(page)
            except Exception as exc:
                scanner.warnings.append(f"Página {pno} ignorada: {exc}")
                continue
            page.Contents = pdf.make_stream(
                pikepdf.unparse_content_stream(
                    scanner.walk(ops, rec, f"página {pno}", pno)
                )
            )
        tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        tmp_path = tmp.name
        tmp.close()
        pdf.save(tmp_path)
    finally:
        pdf.close()

    rec_by_idx = {r["idx"]: r for r in scanner.records}
    try:
        inst = pymupdf.open(tmp_path)
        try:
            for pno, page in enumerate(inst, 1):
                spans = page.get_texttrace()
                has_fill = {
                    _color_key(sp.get("color")) for sp in spans if sp.get("type") == 0
                }
                for span in spans:
                    k = _color_key(span.get("color"))
                    r = rec_by_idx.get(k) if k is not None else None
                    if not r or r["kind"] != "texto":
                        continue
                    if k in has_fill and span.get("type") != 0:
                        continue
                    chars = span.get("chars") or []
                    r["text"] += "".join(
                        chr(c[0])
                        if isinstance(c, (list, tuple)) and c[0] not in (0xFFFD, -1)
                        else "?"
                        for c in chars
                    )
                    bb = pymupdf.Rect(span["bbox"])
                    r["bbox"] = bb if r["bbox"] is None else (r["bbox"] | bb)
                    r["hits"] += 1
                    r["page"] = pno
                for drawing in page.get_drawings():
                    for col in (drawing.get("fill"), drawing.get("color")):
                        r = rec_by_idx.get(_color_key(col))
                        if r and r["kind"] == "desenho":
                            bb = pymupdf.Rect(drawing["rect"])
                            r["bbox"] = bb if r["bbox"] is None else (r["bbox"] | bb)
                            r["hits"] += 1
                            r["page"] = pno
                            break
        finally:
            inst.close()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    # Caixas translúcidas sobre cópia do original (mesmo padrão do overlay por recurso)
    by_page: Dict[int, List[Dict[str, Any]]] = {}
    for r in scanner.records:
        if r["bbox"] is None or r["bbox"].is_empty:
            continue
        if r["assoc"]:
            cat = r["assoc"]
        elif highlight_acrobat_fonts and r["acrobat_font"]:
            cat = "fonte"
        else:
            continue
        r["_cat"] = cat
        by_page.setdefault(int(r["page"]), []).append(r)

    doc = pymupdf.open(src)
    n_annots = 0
    try:
        for pno in sorted(by_page):
            page = doc[pno - 1]
            shape = page.new_shape()
            labels: List[Tuple[Any, str]] = []
            for r in by_page[pno]:
                cat = r["_cat"]
                rgb = _CAT_RGB[cat]
                rect = r["bbox"] * page.derotation_matrix if page.rotation else r["bbox"]
                rect = pymupdf.Rect(rect.x0 - 0.5, rect.y0 - 0.5, rect.x1 + 0.5, rect.y1 + 0.5)
                shape.draw_rect(rect)
                shape.finish(
                    color=rgb,
                    fill=rgb,
                    fill_opacity=op,
                    stroke_opacity=min(0.95, op + 0.35),
                    width=0.4,
                )
                n_annots += 1
                if r.get("marker"):
                    labels.append((rect, str(r["marker"])))
            shape.commit()
            for rect, num in labels:
                page.insert_text(
                    (rect.x0 + 0.5, rect.y0 + 4.5),
                    num,
                    fontsize=4,
                    color=(0, 0, 0),
                )
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out_pdf, garbage=0)
    finally:
        doc.close()

    # Legenda / relatório TXT
    lines = [
        "# Legenda: marcadores TouchUp_TextEdit → realce",
        "# Modo: touchup",
        "# Cores (caixa translúcida): bloco=vermelho | segmento=laranja | fonte Acrobat C<n>_<n>=roxo",
        f"# Opacidade do preenchimento: {op:.2f}",
        f"# Marcadores: {len(scanner.markers)}",
        f"# Retângulos desenhados: {n_annots}",
        "# No PDF, o número no canto do realce é o id do marcador TouchUp.",
        "",
        "# Categorias:",
    ]
    for cat, label in _CAT_LABEL.items():
        rgb = _CAT_RGB[cat]
        rgb255 = tuple(int(round(c * 255)) for c in rgb)
        lines.append(
            f"#   {cat}: {label} — RGB {rgb255[0]}, {rgb255[1]}, {rgb255[2]} "
            f"(#{rgb255[0]:02X}{rgb255[1]:02X}{rgb255[2]:02X})"
        )
    lines.append("")
    for m in scanner.markers:
        recs = [r for r in scanner.records if r["marker"] == m["id"]]
        bloco = "".join(r["text"] for r in recs if r["assoc"] == "bloco")
        seg_t = [r for r in recs if r["assoc"] == "segmento" and r["kind"] == "texto"]
        seg_d = [r for r in recs if r["marker"] == m["id"] and r["kind"] == "desenho"]
        lines.append(
            f"#{m['id']}  {m['stream']}, operador {m['op_index']} "
            f"({m['tag']} {m['op']})"
            + ("  [dentro de BT]" if m["inside_bt"] else "")
        )
        lines.append(f"   bloco: {bloco!r}")
        prev = "".join(
            rec_by_idx[j]["text"] for j in m["prev_bt"] if j in rec_by_idx
        )
        if prev:
            lines.append(f"   (texto imediatamente anterior): {prev!r}")
        lines.append(f"   segmento termina em: {m['end_reason']}")
        if seg_t:
            sample = " | ".join(repr(r["text"]) for r in seg_t[:8])
            if len(seg_t) > 8:
                sample += " ..."
            lines.append(f"   segmento: {len(seg_t)} operador(es) de texto: {sample}")
        if seg_d:
            lines.append(f"   desenho: {len(seg_d)} operador(es) de pintura no segmento")
        lines.append("")
    orphans = [
        r
        for r in scanner.records
        if r["acrobat_font"] and not r["assoc"]
    ]
    if orphans:
        lines.append(
            f"# Fontes C<n>_<n> fora de segmentos: {len(orphans)} operador(es)"
        )
        for r in orphans[:30]:
            lines.append(
                f"#   pág {r['page']} op {r['op_index']} {r['font']}: {r['text']!r}"
            )
        lines.append("")
    if scanner.warnings:
        lines.append("# Avisos")
        for w in scanner.warnings:
            lines.append(f"# - {w}")
        lines.append("")
    out_txt.parent.mkdir(parents=True, exist_ok=True)
    out_txt.write_text("\n".join(lines), encoding="utf-8")

    out_csv = Path(csv_path).expanduser().resolve() if csv_path else out_pdf.with_name(
        "font_overlay.csv"
    )
    csv_rows = 0
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(
            [
                "marcador",
                "associacao",
                "pagina",
                "fluxo",
                "indice_operador",
                "operador",
                "tipo",
                "fonte_recurso",
                "fonte_base",
                "tamanho",
                "fonte_padrao_acrobat",
                "texto",
                "x0",
                "y0",
                "x1",
                "y1",
            ]
        )
        for r in scanner.records:
            if not (r["assoc"] or (highlight_acrobat_fonts and r["acrobat_font"])):
                continue
            bb = r["bbox"]
            writer.writerow(
                [
                    r["marker"],
                    r["assoc"] or "(fora de segmento)",
                    r["page"],
                    r["stream"],
                    r["op_index"],
                    r["op"],
                    r["kind"],
                    r["font"],
                    r["basefont"],
                    r["size"],
                    "sim" if r["acrobat_font"] else "não",
                    r["text"],
                    *([f"{v:.2f}" for v in (bb.x0, bb.y0, bb.x1, bb.y1)] if bb else ["", "", "", ""]),
                ]
            )
            csv_rows += 1

    sha_after = _sha256_file(src)
    if sha_before != sha_after:
        raise RuntimeError("PDF original foi alterado — abortando.")

    return {
        "fonts_count": len(scanner.markers),
        "sizes_count": 0,
        "rectangles": n_annots,
        "fonts": [f"TouchUp #{m['id']}" for m in scanner.markers],
        "sizes": [],
        "mode": "touchup",
        "markers_count": len(scanner.markers),
        "csv_path": str(out_csv),
        "csv_rows": csv_rows,
        "warnings": list(scanner.warnings),
        "sha256_source": sha_before,
    }
