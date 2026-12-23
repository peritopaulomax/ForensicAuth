"""COM-04: plugins leem o callback em _on_progress."""

from pathlib import Path

PLUGINS = [
    "src/backend/core/plugins/isomedia_compare_plugin.py",
    "src/backend/core/plugins/jpeg_structure_compare_plugin.py",
    "src/backend/core/plugins/pdf_inspector_plugin.py",
    "src/backend/core/plugins/pdf_forensic_extract_plugin.py",
    "src/backend/core/plugins/pdf_structure_similarity_plugin.py",
    "src/backend/core/plugins/isomedia_parser_plugin.py",
]


def test_plugins_read_on_progress_key():
    for rel in PLUGINS:
        src = Path(rel).read_text(encoding="utf-8")
        assert "pop_progress_callback" in src, rel
        assert "_progress_reporter" not in src, rel
