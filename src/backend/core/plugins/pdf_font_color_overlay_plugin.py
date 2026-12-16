"""PDF overlay — por fonte (familia/subset/recurso/…), tamanho ou TouchUp."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Tuple

from core.forensic_plugin import ForensicPlugin
from core.job_staging import job_artifact_dir

_VALID_KEY_MODES = frozenset(
    {"family", "subset", "resource", "object", "class", "familia", "recurso", "objeto", "classe"}
)
_VALID_MODES = frozenset({"font", "size", "touchup", "touchup_textedit", "marcador"})
_CSV_MODES = frozenset({"resource", "object", "class", "touchup"})


class PDFFontColorOverlayPlugin(ForensicPlugin):
    @property
    def name(self) -> str:
        return "pdf_font_color_overlay"

    @property
    def supported_types(self) -> list[str]:
        return ["pdf"]

    def validate_parameters(self, parameters: Dict[str, Any]) -> Tuple[bool, str]:
        op = float(parameters.get("opacity", 0.42))
        if not 0.05 <= op <= 1.0:
            return False, "opacity deve estar entre 0.05 e 1.0"
        mode = str(parameters.get("mode", "font")).lower()
        if mode not in _VALID_MODES:
            return False, "mode deve ser 'font', 'size' ou 'touchup'"
        key_mode = parameters.get("key_mode")
        if key_mode is not None and str(key_mode).lower().strip() not in _VALID_KEY_MODES:
            return False, (
                "key_mode deve ser family|subset|resource|object|class"
            )
        classes = parameters.get("resource_classes")
        if classes is not None and not isinstance(classes, (list, tuple)):
            return False, "resource_classes deve ser lista de [regex, rótulo]"
        return True, ""

    def analyze(self, evidence_path: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        # Import lazy: evita KeyError no Celery se o worker tiver módulo antigo em cache
        # no momento do discover_and_register.
        from forensics.pdf.pdf_font_color_overlay import (
            resolve_key_mode,
            run_font_color_overlay,
        )

        opacity = float(parameters.get("opacity", 0.42))
        by_subset = parameters.get("by_subset", False)
        if isinstance(by_subset, str):
            by_subset = by_subset.lower() not in ("0", "false", "no")
        mode = str(parameters.get("mode", "font")).lower()
        key_mode = parameters.get("key_mode")
        if key_mode is not None:
            key_mode = str(key_mode).lower().strip()
        resource_classes = parameters.get("resource_classes")
        include_invisible = parameters.get("include_invisible", False)
        if isinstance(include_invisible, str):
            include_invisible = include_invisible.lower() not in ("0", "false", "no")

        try:
            effective = resolve_key_mode(
                mode=mode, by_subset=bool(by_subset), key_mode=key_mode
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc), "adapter": self.name}

        tmpdir = job_artifact_dir(parameters, fallback_subdir="pdf_fontmap_tmp")
        out_pdf = tmpdir / "font_overlay.pdf"
        out_txt = tmpdir / "font_legend.txt"
        out_csv = tmpdir / "font_overlay.csv"
        try:
            meta = run_font_color_overlay(
                evidence_path,
                out_pdf,
                out_txt,
                opacity=opacity,
                by_subset=bool(by_subset),
                mode=mode,
                key_mode=key_mode,
                resource_classes=resource_classes,
                csv_path=out_csv if effective in _CSV_MODES else None,
                include_invisible=bool(include_invisible),
            )
            legend_text = out_txt.read_text(encoding="utf-8") if out_txt.exists() else ""
            result: Dict[str, Any] = {
                "success": True,
                "adapter": self.name,
                "status": "completed",
                "overlay_pdf_path": str(out_pdf),
                "legend_txt_path": str(out_txt),
                "legend_preview": legend_text[:4000],
                "fonts_count": meta.get("fonts_count"),
                "sizes_count": meta.get("sizes_count"),
                "markers_count": meta.get("markers_count"),
                "rectangles": meta.get("rectangles"),
                "fonts": meta.get("fonts"),
                "sizes": meta.get("sizes"),
                "mode": meta.get("mode"),
                "warnings": meta.get("warnings") or [],
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            if meta.get("csv_path") and Path(str(meta["csv_path"])).exists():
                result["overlay_csv_path"] = str(meta["csv_path"])
                result["csv_rows"] = meta.get("csv_rows")
            return result
        except Exception as exc:
            return {"success": False, "error": str(exc), "adapter": self.name}
