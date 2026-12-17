"""Triagem estática em memória. Não aplica redações nem reproduz o texto encontrado."""

from __future__ import annotations

import math
import threading

import pymupdf


# O servidor atende em várias threads; PyMuPDF não admite uso concorrente.
_MUPDF_LOCK = threading.Lock()
_MAX_PAGES = 200
_MAX_FINDINGS = 500
_MAX_COMPARISONS = 100_000  # por página, inclusive glifos de trechos longos


def _box(coords):
    if not all(math.isfinite(value) for value in coords):
        raise ValueError("Coordenadas não finitas")
    return [round(value, 2) for value in coords]


def _compare_size(page, other, differences):
    # MediaBox bruta, sem aplicar CropBox, rotação ou fator /UserUnit.
    x0, y0, x1, y1 = map(float, other.mediabox)
    first = _box((abs(x1 - x0), abs(y1 - y0)))
    second = _box((page.mediabox.width, page.mediabox.height))
    if any(abs(a - b) > 0.01 for a, b in zip(first, second)):
        differences.append({"Página": page.number + 1, "pikepdf": first, "PyMuPDF": second})


def _covers(page):
    # A caixa de um caminho arbitrário pode ser muito maior que a área pintada.
    for path in page.get_cdrawings():
        items = path["items"]
        if (path.get("fill_opacity") or 0) >= 0.99 and len(items) == 1 and items[0][0] == "re":
            yield path["seqno"], pymupdf.Rect(path["rect"]), "Retângulo opaco"
    for seq, (kind, bounds) in enumerate(page.get_bboxlog()):
        if kind == "fill-image":
            yield seq, pymupdf.Rect(bounds), "Imagem (opacidade desconhecida)"


def _find_cover(span, bounds, covers, remaining):
    for seq, cover, kind in covers:
        remaining -= 1
        if remaining < 0:
            return None, remaining
        if seq <= span["seqno"] or not cover.intersects(bounds):
            continue
        # Um único trecho pode conter uma linha inteira e só parte estar coberta.
        for code, _, _, coords in span["chars"]:
            remaining -= 1
            if remaining < 0:
                return None, remaining
            if code in (9, 32, 160):
                continue
            glyph = pymupdf.Rect(coords)
            if not glyph.is_empty and (cover & glyph).get_area() >= 0.8 * glyph.get_area():
                return {
                    "Tipo": "Texto possivelmente encoberto (redação aparente)",
                    "Cobertura": kind, "Ordem da cobertura": seq, "Caixa da cobertura": _box(cover),
                }, remaining
    return None, remaining


def _inspect_page(page, findings, warnings):
    number = page.number + 1
    try:
        annotations = page.annot_xrefs()
    except Exception:
        warnings.append(f"Página {number}: não foi possível ler as anotações.")
        annotations = []
    for xref, kind, _ in annotations:
        if len(findings) >= _MAX_FINDINGS:
            return
        if kind == pymupdf.PDF_ANNOT_REDACT:
            findings.append({
                "Página": number, "Tipo": "Anotação de redação /Redact", "Objeto": xref,
                "Aviso": "A marcação não comprova que o conteúdo foi removido.",
            })

    spans = page.get_texttrace()
    if not spans:
        return
    # As caixas do rastreamento são relativas à área visível sem rotação.
    visible = page.rect * page.derotation_matrix
    covers = []
    try:
        covers.extend(_covers(page))
    except Exception:
        warnings.append(f"Página {number}: verificação de coberturas incompleta.")
    remaining = _MAX_COMPARISONS
    for span in spans:
        if len(findings) >= _MAX_FINDINGS:
            return
        bounds = pymupdf.Rect(span["bbox"])
        info = {"Página": number, "Ordem do texto": span["seqno"], "Caixa": _box(bounds)}
        reasons = []
        if span["type"] == 3:
            reasons.append("Texto invisível (sem pintura)")
        if span["opacity"] < 1:
            reasons.append("Texto transparente ou semitransparente")
            info["Opacidade"] = round(span["opacity"], 4)
        if not bounds.is_empty and not visible.intersects(bounds):
            reasons.append("Texto fora da página visível")
        if reasons:
            findings.append({**info, "Tipo": "; ".join(reasons)})
            if span["type"] == 3 or span["opacity"] == 0 or not visible.intersects(bounds):
                continue
        if remaining < 0 or len(findings) >= _MAX_FINDINGS:
            continue
        cover, remaining = _find_cover(span, bounds, covers, remaining)
        if cover:
            findings.append({**info, **cover})
    if remaining < 0:
        warnings.append(f"Página {number}: limite de comparações de cobertura atingido.")


def _inspect_open(document, pdf, report):
    comparison = report["Comparação dos motores"]
    warnings = report["Avisos"]
    comparison["PyMuPDF"] = {
        "Páginas": pdf.page_count,
        "Posições na xref sem a posição zero": pdf.xref_length() - 1,
        "Recuperação": pdf.is_repaired,
    }
    first = comparison["pikepdf"]
    comparison["Contagem de páginas coincide"] = first["Páginas"] == pdf.page_count
    if first["Recuperação"] is not None:
        comparison["Recuperação coincide"] = first["Recuperação"] == pdf.is_repaired
    differences = comparison["Diferenças de dimensões da MediaBox"] = []
    comparison["Dimensões comparadas"] = 0
    try:
        for xref, layer in pdf.get_ocgs().items():
            if not layer["on"]:
                report["Camadas desligadas"].append({"Objeto": xref, "Nome": layer["name"][:160]})
                if len(report["Camadas desligadas"]) >= _MAX_FINDINGS:
                    warnings.append("Limite de camadas desligadas atingido.")
                    break
    except Exception:
        warnings.append("Não foi possível verificar todas as camadas opcionais.")

    if pdf.page_count > _MAX_PAGES:
        warnings.append(f"Inspeção limitada às primeiras {_MAX_PAGES} páginas do PyMuPDF.")
    for index in range(min(pdf.page_count, _MAX_PAGES)):
        try:
            page = pdf[index]
        except Exception:
            warnings.append(f"Página {index + 1}: falha ao carregar a página no PyMuPDF.")
            continue
        try:
            if index < first["Páginas"]:
                _compare_size(page, document.pdf.pages[index], differences)
                comparison["Dimensões comparadas"] += 1
        except Exception:
            warnings.append(f"Página {index + 1}: falha na comparação das dimensões.")
        try:
            _inspect_page(page, report["Indícios"], warnings)
            report["Páginas inspecionadas"] += 1
        except Exception:
            warnings.append(f"Página {index + 1}: inspeção visual incompleta.")
        if len(report["Indícios"]) >= _MAX_FINDINGS:
            warnings.append(f"Inspeção interrompida no limite de {_MAX_FINDINGS} indícios.")
            break


def inspect_visual(document) -> dict:
    """Compara o índice do inspetor com uma leitura independente dos bytes originais."""
    report = {
        "Comparação dos motores": {
            "pikepdf": {
                "Páginas": len(document.pdf.pages),
                "Objetos indexados": len(document.by_id),
                "Recuperação": getattr(document, "recovered", None),
            },
            "Nota": "A xref pode incluir posições livres. Seu tamanho não equivale ao total de objetos.",
        },
        "Páginas inspecionadas": 0,
        "Indícios": [],
        "Camadas desligadas": [],
        "Avisos": [],
        "Heurísticas": [
            "Indícios não comprovam adulteração. Texto OCR invisível e transparência podem ser legítimos.",
            "Caixas em pontos a partir do canto superior esquerdo, sem rotação. Ordem começa em zero.",
            "Cobertura: retângulo com opacidade ≥ 99% ou imagem posterior sobre ≥ 80% da caixa de um glifo.",
            "Máscaras, recortes e formas complexas podem gerar falsos positivos ou omissões.",
            "Camadas conforme a configuração inicial do PyMuPDF. Conteúdo desligado pode não ser rastreado.",
        ],
    }
    with _MUPDF_LOCK:
        try:
            with pymupdf.open(stream=document.data, filetype="pdf") as pdf:
                if pdf.needs_pass and not pdf.authenticate(getattr(document, "password", "")):
                    report["Avisos"].append("O PyMuPDF não conseguiu autenticar o documento.")
                    return report
                _inspect_open(document, pdf, report)
        except Exception:
            # Não propagar mensagens dos motores ou dados de autenticação à interface.
            report["Avisos"].append("O PyMuPDF não concluiu a leitura independente do documento.")
    return report
