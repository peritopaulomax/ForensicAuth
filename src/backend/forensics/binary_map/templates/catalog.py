"""Modelos .ksy que acompanham o sistema, para baixar ou usar como base."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

MODELS_DIR = Path(__file__).with_name("modelos")


@lru_cache(maxsize=1)
def models() -> tuple[dict, ...]:
    out = []
    for path in sorted(MODELS_DIR.glob("*.ksy")):
        source = path.read_text(encoding="utf-8")
        meta = yaml.safe_load(source)["meta"]
        out.append({"id": path.stem, "title": meta["title"], "source": source})
    return tuple(out)
