"""Constrói o mapa e grava o índice."""

from __future__ import annotations

import hashlib
from pathlib import Path

from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.coverage import summarize
from forensics.binary_map.index_store import index_path, write_index
from forensics.binary_map.readers.dispatch import read_structure
from forensics.binary_map.source import ByteSource

FLAG_LIMIT = 1000


def _covered(findings: list[dict], start: int, length: int) -> bool:
    end = start + length
    pieces = []
    for item in findings:
        for off, size in item["ranges"]:
            lo, hi = max(start, off), min(end, off + size)
            if hi > lo:
                pieces.append((lo, hi))
    pieces.sort()
    cursor = start
    for lo, hi in pieces:
        if lo > cursor:
            return False
        cursor = max(cursor, hi)
    return cursor >= end


class FileChanged(Exception):
    code = "file_changed"


def build_map(path: str | Path, filename: str = "", expected_sha256: str | None = None) -> dict:
    with ByteSource(path) as src:
        digest = src.sha256()
        if expected_sha256 and digest != expected_sha256:
            raise FileChanged("O conteúdo do arquivo não confere com o SHA-256 registrado na evidência")
        builder, info = read_structure(src, filename or Path(path).name)
        for start, length in builder.coverage.overlaps:
            builder.finding(
                "GEN_OVERLAP",
                "medium",
                f"Duas estruturas ocupam {length} bytes a partir de {start}",
                [[start, length]],
            )
        regions = builder.coverage.finalize()
        explained = list(builder.findings)
        generic = 0
        for region in regions:
            if region["length"] <= 0 or region["status"] not in ("unknown", "unreferenced"):
                continue
            if _covered(explained, region["start"], region["length"]):
                continue
            if region["status"] == "unknown":
                builder.finding(
                    "GEN_UNKNOWN",
                    "low",
                    f"{region['length']} bytes não identificados a partir de {region['start']}",
                    [[region["start"], region["length"]]],
                    causes=["formato não coberto", "dados anexados", "preenchimento não previsto"],
                )
            else:
                builder.finding(
                    "GEN_UNREFERENCED",
                    "medium",
                    f"{region['length']} bytes sem referência a partir de {region['start']}",
                    [[region["start"], region["length"]]],
                    causes=["entrada ausente na tabela", "resto de conteúdo removido"],
                )
            if generic < FLAG_LIMIT:
                builder.flag_nodes_covering(region["start"], min(region["length"], 1))
            generic += 1
        builder.findings.sort(key=lambda item: item["anchor"])
        reader_bytes = Path(__file__).read_bytes()
        payload = {
            "schema_version": 2,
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
            "units": builder.units,
            "summary": builder.summary,
            "mtime": src.mtime(),
        }
        if builder.frames:
            payload["frames"] = builder.frames
        return payload


def build_and_store(
    path: str | Path,
    results_dir: str | Path,
    evidence_id: str,
    filename: str = "",
    expected_sha256: str | None = None,
) -> dict:
    payload = build_map(path, filename, expected_sha256)
    dest = index_path(results_dir, evidence_id, payload["evidence_sha256"], payload["reader"]["id"])
    write_index(dest, payload)
    payload["index_path"] = str(dest)
    return payload
