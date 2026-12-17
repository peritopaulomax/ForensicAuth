"""Miniatura de imagem. O PNG é só para ver; o stream gravado não é alterado."""

from __future__ import annotations

import io

from PIL import Image
from pikepdf import PdfImage

_PNG_MODES = {"1", "L", "P", "RGB", "RGBA", "LA"}


def render_png(obj) -> tuple[bytes, list[str]]:
    notes: list[str] = []
    if "/SMask" in obj or "/Mask" in obj:
        notes.append(
            "A miniatura compõe a máscara na transparência. "
            "O stream gravado é a imagem sem essa composição."
        )
    try:
        pil = PdfImage(obj).as_pil_image()
    except Exception as exc:
        raise RuntimeError(str(exc)) from exc
    if pil.mode == "CMYK":
        notes.append("A miniatura converte CMYK para RGB só na tela. Os bytes gravados continuam CMYK.")
        pil = pil.convert("RGB")
    elif pil.mode not in _PNG_MODES:
        notes.append(f"A miniatura converte o modo {pil.mode} para RGB só na tela.")
        pil = pil.convert("RGB")
    elif pil.mode == "1":
        notes.append("A imagem tem 1 bit por amostra. A miniatura expande isso para ser exibida.")
    output = io.BytesIO()
    pil.save(output, format="PNG")
    pil.close()
    return output.getvalue(), notes
