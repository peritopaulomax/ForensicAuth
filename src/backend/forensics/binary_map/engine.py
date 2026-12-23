"""Constrói o mapa e grava o índice."""

from __future__ import annotations

import hashlib
from pathlib import Path

from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.coverage import summarize
from forensics.binary_map.index_store import index_path, write_index
from forensics.binary_map.readers.dispatch import read_structure
from forensics.binary_map.source import ByteSource


def build_map(path: str | Path, filename: str = "") -> dict:
    with ByteSource(path) as src:
        digest = src.sha256()
        builder, info = read_structure(src, filename or Path(path).name)
        for start, length in builder.coverage.overlaps:
            builder.finding(
                "GEN_OVERLAP",
                "medium",
                f"Duas estruturas ocupam {length} bytes a partir de {start}",
                [[start, length]],
            )
        regions = builder.coverage.finalize()
        for region in regions:
            if region["status"] == "unknown" and region["length"] > 0:
                builder.finding(
                    "GEN_UNKNOWN",
                    "low",
                    f"{region['length']} bytes não identificados a partir de {region['start']}",
                    [[region["start"], region["length"]]],
                    causes=["formato não coberto", "dados anexados", "preenchimento não previsto"],
                )
            if region["status"] == "unreferenced":
                builder.finding(
                    "GEN_UNREFERENCED",
                    "medium",
                    f"{region['length']} bytes sem referência a partir de {region['start']}",
                    [[region["start"], region["length"]]],
                    causes=["entrada ausente na tabela", "resto de conteúdo removido"],
                )
        reader_bytes = Path(__file__).read_bytes()
        payload = {
            "schema_version": 1,
            "evidence_sha256": digest,
            "file_size": src.size,
            "format": info["format"],
            "reader": {
                "id": info["format"],
                "version": READER_BUNDLE_VERSION,
                "sha256": hashlib.sha256(reader_bytes).hexdigest(),
            },
            "partial": builder.partial,
            "stop_reason": builder.stop_reason,
            "coverage": regions,
            "coverage_summary": summarize(regions, src.size),
            "nodes": builder.nodes,
            "findings": builder.findings,
            "series": builder.series,
            "time_marks": builder.time_marks,
            "mtime": src.mtime(),
        }
        return payload


def build_and_store(path: str | Path, results_dir: str | Path, evidence_id: str, filename: str = "") -> dict:
    payload = build_map(path, filename)
    dest = index_path(results_dir, evidence_id, payload["evidence_sha256"], payload["reader"]["id"])
    write_index(dest, payload)
    payload["index_path"] = str(dest)
    return payload
