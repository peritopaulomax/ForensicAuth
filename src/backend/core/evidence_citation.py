"""Citação de exame da evidência (Q1, R1) para eixos, legendas e títulos."""

from __future__ import annotations

from typing import Any, Sequence

MEDIA_SUFFIXES = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".bmp",
        ".tif",
        ".tiff",
        ".webp",
        ".heic",
        ".pdf",
        ".wav",
        ".mp3",
        ".m4a",
        ".flac",
        ".aac",
        ".ogg",
        ".wma",
        ".mp4",
        ".mov",
        ".m4v",
        ".mkv",
        ".avi",
        ".3gp",
        ".webm",
    }
)


def looks_like_media_filename(value: str | None) -> bool:
    name = str(value or "").strip().lower()
    if not name:
        return False
    return any(name.endswith(suffix) for suffix in MEDIA_SUFFIXES)


def uses_exam_axis_labels(labels: Sequence[str]) -> bool:
    cleaned = [str(item).strip() for item in labels]
    return bool(cleaned) and all(item and not looks_like_media_filename(item) for item in cleaned)


def axis_labels_and_legend(
    full_labels: Sequence[str],
    prefix: str,
    filenames: Sequence[str] | None = None,
) -> tuple[list[str], list[dict[str, str]]]:
    """Eixo curto: rótulo de exame quando existir; senão Q1/R1/PDF 1 mapeado ao arquivo."""
    labels = [str(item) for item in full_labels]
    files = [str(item) for item in (filenames if filenames is not None else labels)]
    if uses_exam_axis_labels(labels):
        short = [item.strip() for item in labels]
    else:
        short = [f"{prefix}{idx}" for idx in range(1, len(labels) + 1)]
    legend: list[dict[str, str]] = []
    for idx, ref in enumerate(short):
        filename = files[idx] if idx < len(files) and str(files[idx]).strip() else labels[idx]
        legend.append({"ref": ref, "filename": filename})
    return short, legend


def questioned_lr_legend(citation: str | None) -> str:
    cite = str(citation or "").strip()
    if cite:
        return f"LR de {cite}"
    return "LR da evidência"


def title_with_citation(title: str, citation: str | None) -> str:
    cite = str(citation or "").strip()
    if cite:
        return f"{title} — {cite}"
    return title


def citation_from_parameters(parameters: dict[str, Any] | None) -> str:
    data = parameters or {}
    cite = data.get("evidence_citation")
    if isinstance(cite, str) and cite.strip():
        return cite.strip()
    return ""
