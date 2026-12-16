"""
Overlay de texto colorido pela chave do *recurso* de fonte no content stream.

Modos de chave:
  - resource: "<escopo>:<nome>" (ex.: p1:C2_8, p1/Form9:Helv)
  - object:   número do objeto do dicionário de fonte
  - class:    rótulo por regex sobre o nome do recurso

Técnica: instrumentação RGB do índice do operador (pikepdf) + get_texttrace()
(PyMuPDF) para recuperar caixas/texto. O PDF original nunca é alterado.
"""

from __future__ import annotations

import collections
import colorsys
import csv
import hashlib
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import pikepdf
import pymupdf

LOG = logging.getLogger(__name__)

TEXT_OPS = {"Tj", "TJ", "'", '"'}
SUBSET_RE = re.compile(r"^([A-Za-z0-9]{6})\+(.+)$")
DEFAULT_RESOURCE_CLASSES: List[Tuple[str, str]] = [
    (r"^C\d+_\d+$", "Fonte inserida por edição no Acrobat (C<n>_<n>)"),
]

# Okabe–Ito + extras (alinhado ao overlay por família/subset).
_PALETTE: List[Tuple[int, int, int]] = [
    (230, 159, 0),
    (86, 180, 233),
    (0, 158, 115),
    (240, 228, 66),
    (0, 114, 178),
    (213, 94, 0),
    (204, 121, 167),
    (153, 112, 61),
    (128, 62, 117),
    (0, 137, 108),
    (255, 105, 180),
    (60, 180, 75),
    (145, 30, 180),
    (0, 128, 128),
    (210, 105, 30),
    (239, 52, 52),
    (52, 107, 239),
    (161, 239, 52),
    (239, 52, 216),
    (52, 239, 208),
]

KeyMode = str  # resource | object | class


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def color_for_key_index(n: int) -> Tuple[int, int, int]:
    """Cor estável sem repetição (paleta + ângulo áureo)."""
    if n < len(_PALETTE):
        return _PALETTE[n]
    h = (0.11 + (n - len(_PALETTE)) * 0.618033988749895) % 1.0
    s, v = (0.75, 0.85) if n % 2 else (0.55, 0.70)
    return tuple(round(x * 255) for x in colorsys.hsv_to_rgb(h, s, v))  # type: ignore[return-value]


def _hex(rgb: Tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


class ContentSweep:
    """Percorre content streams, registra operadores de texto e instrumenta cores."""

    def __init__(self) -> None:
        self.ops: List[Dict[str, Any]] = []
        self.fonts: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.forms_seen: Set[Tuple[int, int]] = set()
        self.warnings: List[str] = []

    @staticmethod
    def encode_idx_color(idx: int) -> List[Any]:
        return [
            pikepdf.Object.parse(f"{v / 255:.6f}".encode())
            for v in ((idx >> 16) & 255, (idx >> 8) & 255, idx & 255)
        ]

    def _font_info(self, scope: str, name: str, resources: Any) -> None:
        key = (scope, name)
        if key in self.fonts:
            return
        info: Dict[str, Any] = {
            "escopo": scope,
            "recurso": name,
            "basefont": "",
            "subtype": "",
            "objeto": "",
            "embutida": "não",
            "tag": "",
            "familia": "",
        }
        try:
            fonts = resources.get("/Font") if resources is not None else None
            if fonts is None:
                raise KeyError("Font")
            f = fonts["/" + name]
            info["basefont"] = str(f.get("/BaseFont", "")).lstrip("/")
            info["subtype"] = str(f.get("/Subtype", "")).lstrip("/")
            if getattr(f, "is_indirect", False):
                info["objeto"] = f"obj {f.objgen[0]} {f.objgen[1]}"
            fd = f.get("/FontDescriptor")
            if fd is None and "/DescendantFonts" in f:
                fd = f.DescendantFonts[0].get("/FontDescriptor")
            if fd is not None and any(
                k in fd for k in ("/FontFile", "/FontFile2", "/FontFile3")
            ):
                info["embutida"] = "sim"
            if info["subtype"] == "Type3":
                info["embutida"] = "sim (Type3)"
                self.warnings.append(
                    f"Fonte Type3 em {scope}:{name} — cor instrumentada pode ser anulada."
                )
            m = SUBSET_RE.match(info["basefont"])
            if m:
                info["tag"], info["familia"] = m.group(1), m.group(2)
            else:
                info["familia"] = info["basefont"]
            if not info["basefont"]:
                info["basefont"] = "?"
                self.warnings.append(f"Recurso {scope}:{name} sem /BaseFont.")
        except Exception as exc:
            info["basefont"] = "?"
            info["erro"] = str(exc)
            self.warnings.append(f"Recurso {scope}:{name} ausente ou ilegível: {exc}")
        self.fonts[key] = info

    def walk(
        self, ops: Sequence[Tuple[Any, Any]], resources: Any, scope: str, page_no: int
    ) -> List[Tuple[Any, Any]]:
        out: List[Tuple[Any, Any]] = []
        font = ""
        stack: List[Tuple[str, int]] = []
        tr_mode = 0
        for i, (operands, op_obj) in enumerate(ops):
            op = str(op_obj)
            if op == "q":
                stack.append((font, tr_mode))
            elif op == "Q" and stack:
                font, tr_mode = stack.pop()
            elif op == "Tf" and len(operands) >= 2:
                font = str(operands[0]).lstrip("/")
                self._font_info(scope, font, resources)
            elif op == "Tr" and operands:
                try:
                    tr_mode = int(operands[0])
                except (TypeError, ValueError):
                    tr_mode = 0
            elif op == "Do" and operands:
                self._enter_form(resources, operands[0], scope, page_no)
            if op in TEXT_OPS:
                idx = len(self.ops) + 1
                self.ops.append(
                    {
                        "idx": idx,
                        "pagina": page_no,
                        "escopo": scope,
                        "indice_op": i,
                        "op": op,
                        "recurso": font,
                        "tr": tr_mode,
                        "texto": "",
                        "caixas": [],
                    }
                )
                c = self.encode_idx_color(idx)
                out.append((c, pikepdf.Operator("rg")))
                out.append((c, pikepdf.Operator("RG")))
            out.append((operands, op_obj))
        return out

    def _enter_form(self, resources: Any, name: Any, parent_scope: str, page_no: int) -> None:
        try:
            xobjects = resources.get("/XObject") if resources is not None else None
            if xobjects is None:
                return
            xo = xobjects[name]
        except Exception:
            return
        if xo.get("/Subtype") != "/Form":
            return
        objgen = xo.objgen
        if objgen in self.forms_seen:
            return
        self.forms_seen.add(objgen)
        scope = f"{parent_scope}/{str(name).lstrip('/')}"
        rec = xo.get("/Resources", resources)
        try:
            rewritten = self.walk(pikepdf.parse_content_stream(xo), rec, scope, page_no)
            xo.write(pikepdf.unparse_content_stream(rewritten))
        except Exception as exc:
            self.warnings.append(f"Form {scope} ignorado: {exc}")


def _color_key(color: Any) -> Optional[int]:
    if not color or len(color) < 3:
        return None
    r, g, b = (round(v * 255) for v in color[:3])
    return (r << 16) | (g << 8) | b


def locate_ops(
    src: Path, pages: Optional[Set[int]] = None
) -> Tuple[ContentSweep, Dict[int, Dict[str, Any]]]:
    """Cópia instrumentada + ligação get_texttrace → ops (caixas/texto)."""
    sweep = ContentSweep()
    pdf = pikepdf.open(src)
    try:
        for pno, page in enumerate(pdf.pages, 1):
            if pages and pno not in pages:
                continue
            rec = page.obj.get("/Resources", pikepdf.Dictionary())
            try:
                ops = pikepdf.parse_content_stream(page)
            except Exception as exc:
                sweep.warnings.append(f"Página {pno} ignorada: {exc}")
                continue
            page.Contents = pdf.make_stream(
                pikepdf.unparse_content_stream(sweep.walk(ops, rec, f"p{pno}", pno))
            )
        tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        tmp_path = tmp.name
        tmp.close()
        pdf.save(tmp_path)
    finally:
        pdf.close()

    by_idx = {o["idx"]: o for o in sweep.ops}
    try:
        doc = pymupdf.open(tmp_path)
        try:
            for pno, page in enumerate(doc, 1):
                if pages and pno not in pages:
                    continue
                spans = page.get_texttrace()
                filled = {_color_key(s.get("color")) for s in spans if s.get("type") == 0}
                for s in spans:
                    k = _color_key(s.get("color"))
                    op = by_idx.get(k) if k is not None else None
                    if op is None:
                        continue
                    # Tr 2: preencher+contornar → manter só type 0
                    if k in filled and s.get("type") != 0:
                        continue
                    chars = s.get("chars") or []
                    op["texto"] += "".join(
                        chr(c[0]) if isinstance(c, (list, tuple)) and c[0] >= 0 else "?"
                        for c in chars
                    )
                    op["caixas"].append(pymupdf.Rect(s["bbox"]))
        finally:
            doc.close()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
    return sweep, by_idx


def key_for_op(
    op: Dict[str, Any],
    sweep: ContentSweep,
    mode: KeyMode,
    classes: Sequence[Tuple[str, str]],
) -> str:
    info = sweep.fonts.get((op["escopo"], op["recurso"]), {})
    if mode == "resource":
        return f"{op['escopo']}:{op['recurso']}"
    if mode == "object":
        return info.get("objeto") or f"{op['escopo']}:{op['recurso']} (direto)"
    # class
    for rx, label in classes:
        if re.search(rx, op.get("recurso") or ""):
            return label
    return "Demais recursos"


def _normalize_classes(
    raw: Optional[Iterable[Any]],
) -> List[Tuple[str, str]]:
    if not raw:
        return list(DEFAULT_RESOURCE_CLASSES)
    out: List[Tuple[str, str]] = []
    for item in raw:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            out.append((str(item[0]), str(item[1])))
    return out or list(DEFAULT_RESOURCE_CLASSES)


def run_resource_overlay(
    input_pdf: str | Path,
    output_pdf: str | Path,
    legend_txt: str | Path,
    *,
    opacity: float = 0.42,
    key_mode: KeyMode = "resource",
    resource_classes: Optional[Iterable[Any]] = None,
    pages: Optional[Set[int]] = None,
    csv_path: Optional[str | Path] = None,
    include_invisible: bool = False,
    write_page_pngs: bool = False,
    png_prefix: Optional[str | Path] = None,
    dpi: int = 150,
) -> Dict[str, Any]:
    """
    Gera overlay PDF + legenda (+ CSV opcional) por recurso/objeto/classe.

    Returns meta dict com fonts_count, rectangles, keys, warnings, mode, etc.
    """
    src = Path(input_pdf).expanduser().resolve()
    out_pdf = Path(output_pdf).expanduser().resolve()
    out_txt = Path(legend_txt).expanduser().resolve()
    op = max(0.05, min(1.0, float(opacity)))
    mode = (key_mode or "resource").lower()
    if mode in ("recurso",):
        mode = "resource"
    elif mode in ("objeto",):
        mode = "object"
    elif mode in ("classe",):
        mode = "class"
    if mode not in ("resource", "object", "class"):
        raise ValueError("key_mode deve ser resource|object|class")

    sha_before = _sha256_file(src)
    classes = _normalize_classes(resource_classes)
    sweep, _ = locate_ops(src, pages)

    keys: "collections.OrderedDict[str, Dict[str, Any]]" = collections.OrderedDict()
    for text_op in sweep.ops:
        if text_op.get("tr") == 3 and not include_invisible:
            # mantém no CSV depois; não entra no overlay
            continue
        if not text_op["caixas"] or not str(text_op.get("texto") or "").strip():
            continue
        k = key_for_op(text_op, sweep, mode, classes)
        if k not in keys:
            keys[k] = {
                "num": len(keys) + 1,
                "cor": color_for_key_index(len(keys)),
                "ops": 0,
                "retangulos": 0,
                "recursos": set(),
                "amostra": [],
            }
        entry = keys[k]
        entry["ops"] += 1
        entry["retangulos"] += len(text_op["caixas"])
        entry["recursos"].add((text_op["escopo"], text_op["recurso"]))
        if len(entry["amostra"]) < 4:
            entry["amostra"].append(str(text_op["texto"]).strip()[:40])
        text_op["chave"] = k

    # desenho sobre cópia do original
    doc = pymupdf.open(src)
    total = 0
    try:
        page_nos = sorted({op["pagina"] for op in sweep.ops if op.get("chave")})
        for pno in page_nos:
            page = doc[pno - 1]
            shape = page.new_shape()
            labels: List[Tuple[Any, int]] = []
            for text_op in sweep.ops:
                if text_op["pagina"] != pno or not text_op.get("chave"):
                    continue
                entry = keys[text_op["chave"]]
                rgb = tuple(x / 255 for x in entry["cor"])
                for box in text_op["caixas"]:
                    rr = box * page.derotation_matrix if page.rotation else box
                    shape.draw_rect(rr)
                    shape.finish(
                        color=rgb,
                        fill=rgb,
                        fill_opacity=op,
                        stroke_opacity=0.9,
                        width=0.4,
                    )
                    total += 1
                r0 = text_op["caixas"][0]
                r0 = r0 * page.derotation_matrix if page.rotation else r0
                labels.append((r0, entry["num"]))
            shape.commit()
            for rect, num in labels:
                page.insert_text(
                    (rect.x0 + 0.5, rect.y0 + 4.5),
                    str(num),
                    fontsize=4,
                    color=(0, 0, 0),
                )
            if write_page_pngs and png_prefix is not None:
                prefix = Path(png_prefix)
                prefix.parent.mkdir(parents=True, exist_ok=True)
                page.get_pixmap(dpi=dpi).save(f"{prefix}_p{pno}.png")
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        doc.save(out_pdf, garbage=0)
    finally:
        doc.close()

    # legenda
    reuse: Dict[str, Set[str]] = collections.defaultdict(set)
    for (esc, rec), inf in sweep.fonts.items():
        bf = inf.get("basefont") or ""
        if bf and bf != "?":
            reuse[bf].add(f"{esc}:{rec}")

    lines = [
        "# Legenda: recurso de fonte do PDF → cor do realce",
        f"# Modo: {mode}",
        f"# Opacidade do preenchimento: {op:.2f}",
        f"# Retângulos desenhados: {total}",
        f"# Chaves distintas: {len(keys)}",
        "# No PDF, cada realce mostra o número (1, 2, 3…) igual ao da lista abaixo.",
        "",
    ]
    for k, entry in keys.items():
        rgb = entry["cor"]
        lines.append(f"{entry['num']}. {k}")
        lines.append(f"   RGB: {rgb[0]}, {rgb[1]}, {rgb[2]}")
        lines.append(f"   HEX: {_hex(rgb)}")
        lines.append(
            f"   Operadores de texto: {entry['ops']} | retângulos: {entry['retangulos']}"
        )
        for esc, rec in sorted(entry["recursos"]):
            inf = sweep.fonts.get((esc, rec), {})
            tag = inf.get("tag") or ""
            subset_txt = f"sim, tag {tag}" if tag else "não identificado"
            lines.append(
                f"   Recurso {esc}:{rec} -> BaseFont {inf.get('basefont') or '?'}"
                f" | {inf.get('subtype', '')}"
                f" | {inf.get('objeto') or 'objeto direto'}"
                f" | embutida: {inf.get('embutida')}"
                f" | subset: {subset_txt}"
            )
            others = reuse.get(inf.get("basefont") or "", set()) - {f"{esc}:{rec}"}
            if others:
                lines.append(
                    "   ATENÇÃO: mesmo BaseFont também usado por "
                    + ", ".join(sorted(others))
                )
        if entry["amostra"]:
            lines.append(f"   Amostra: {' | '.join(entry['amostra'])}")
        lines.append("")
    if sweep.warnings:
        lines.append("# Avisos")
        for w in sweep.warnings:
            lines.append(f"# - {w}")
        lines.append("")
    out_txt.parent.mkdir(parents=True, exist_ok=True)
    out_txt.write_text("\n".join(lines), encoding="utf-8")

    # CSV (todos os ops com chave ou com caixas; inclui invisíveis se quiser)
    out_csv: Optional[Path] = Path(csv_path).expanduser().resolve() if csv_path else None
    if out_csv is None and csv_path is not False:
        out_csv = out_pdf.with_suffix(".csv")
        # default: write beside PDF as font_overlay.csv if name matches
        if out_pdf.name == "font_overlay.pdf":
            out_csv = out_pdf.with_name("font_overlay.csv")

    csv_rows = 0
    if out_csv is not None:
        out_csv.parent.mkdir(parents=True, exist_ok=True)
        with out_csv.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh, delimiter=";")
            writer.writerow(
                [
                    "num",
                    "chave",
                    "pagina",
                    "escopo",
                    "recurso",
                    "basefont",
                    "subtype",
                    "objeto",
                    "indice_op",
                    "operador",
                    "Tr",
                    "texto",
                    "x0",
                    "y0",
                    "x1",
                    "y1",
                ]
            )
            for text_op in sweep.ops:
                # CSV inclui ops com chave de overlay; invisíveis entram se include_invisible
                # ou se tiverem caixas mas sem chave (Tr3 filtrado) — ainda assim listamos
                chave = text_op.get("chave")
                if not chave:
                    if text_op.get("tr") == 3:
                        chave = key_for_op(text_op, sweep, mode, classes)
                    else:
                        continue
                if text_op.get("tr") == 3 and not include_invisible and not text_op.get("chave"):
                    # ainda exporta invisível no CSV com chave calculada
                    pass
                if not text_op["caixas"]:
                    writer.writerow(
                        [
                            keys[chave]["num"] if chave in keys else "",
                            chave,
                            text_op["pagina"],
                            text_op["escopo"],
                            text_op["recurso"],
                            sweep.fonts.get((text_op["escopo"], text_op["recurso"]), {}).get(
                                "basefont"
                            ),
                            sweep.fonts.get((text_op["escopo"], text_op["recurso"]), {}).get(
                                "subtype"
                            ),
                            sweep.fonts.get((text_op["escopo"], text_op["recurso"]), {}).get(
                                "objeto"
                            ),
                            text_op["indice_op"],
                            text_op["op"],
                            text_op["tr"],
                            text_op["texto"],
                            "",
                            "",
                            "",
                            "",
                        ]
                    )
                    csv_rows += 1
                    continue
                union = text_op["caixas"][0]
                for r in text_op["caixas"][1:]:
                    union |= r
                num = keys[chave]["num"] if chave in keys else ""
                inf = sweep.fonts.get((text_op["escopo"], text_op["recurso"]), {})
                writer.writerow(
                    [
                        num,
                        chave,
                        text_op["pagina"],
                        text_op["escopo"],
                        text_op["recurso"],
                        inf.get("basefont"),
                        inf.get("subtype"),
                        inf.get("objeto"),
                        text_op["indice_op"],
                        text_op["op"],
                        text_op["tr"],
                        text_op["texto"],
                        f"{union.x0:.2f}",
                        f"{union.y0:.2f}",
                        f"{union.x1:.2f}",
                        f"{union.y1:.2f}",
                    ]
                )
                csv_rows += 1

    sha_after = _sha256_file(src)
    if sha_before != sha_after:
        raise RuntimeError("PDF original foi alterado — abortando.")

    fonts_order = list(keys.keys())
    return {
        "fonts_count": len(fonts_order),
        "sizes_count": 0,
        "rectangles": total,
        "fonts": fonts_order,
        "sizes": [],
        "mode": mode,
        "csv_path": str(out_csv) if out_csv else None,
        "csv_rows": csv_rows,
        "warnings": list(sweep.warnings),
        "ops_without_box": sum(1 for o in sweep.ops if not o["caixas"]),
        "sha256_source": sha_before,
    }
