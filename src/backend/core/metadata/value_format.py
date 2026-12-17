"""Formatação estável de valores de metadados para apresentação.

Evita o repr de dicionário Python (`{'a': 1}`) e lista chaves em ordem
alfabética (JSON pretty), para a UI/relatório TXT ficarem legíveis.
"""

from __future__ import annotations

import json
from typing import Any


def format_metadata_value(value: Any, max_len: int = 4096) -> str:
    """Converte valor de tag para string de apresentação (ordem estável)."""
    if value is None:
        return ""

    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8", errors="replace")
        except Exception:
            text = repr(value[:200])
    elif isinstance(value, (dict, list, tuple)):
        text = _structured_text(value)
    else:
        # Alguns backends devolvem MappingProxy / objetos dict-like
        if _looks_like_mapping(value):
            try:
                text = _structured_text(dict(value))
            except Exception:
                text = str(value)
        else:
            text = str(value)

    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def _looks_like_mapping(value: Any) -> bool:
    return hasattr(value, "items") and hasattr(value, "keys") and not isinstance(
        value, (str, bytes)
    )


def _structured_text(value: Any) -> str:
    """JSON indentado com chaves ordenadas; fallback multilinha key: value."""
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        )
    except Exception:
        if isinstance(value, dict):
            lines = [f"{k}: {format_metadata_value(v, max_len=1024)}" for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))]
            return "\n".join(lines)
        if isinstance(value, (list, tuple)):
            return "\n".join(f"- {format_metadata_value(v, max_len=1024)}" for v in value)
        return str(value)
