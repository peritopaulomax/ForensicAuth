"""Formatação de valores para a tela, em português do Brasil."""

from __future__ import annotations


def num(value: int | float) -> str:
    if isinstance(value, float) and not value.is_integer():
        text = f"{value:,.2f}".rstrip("0").rstrip(".")
    else:
        text = f"{int(value):,}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def dec(value: float, places: int = 2) -> str:
    text = f"{value:.{places}f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def clock(seconds: float) -> str:
    """0:03,00 para 3 segundos, com centésimos."""
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return f"{minutes}:{rest:05.2f}".replace(".", ",")


def hex_upper(value: int, width: int = 8) -> str:
    return f"{value:0{width}X}"
