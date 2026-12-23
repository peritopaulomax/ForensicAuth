"""Montagem da árvore de nós e dos achados."""

from __future__ import annotations

from forensics.binary_map.coverage import CoverageMap

FORBIDDEN = ("adulterado", "falso", "fraude")


class MapBuilder:
    def __init__(self, size: int):
        self.size = size
        self.coverage = CoverageMap(size)
        self.nodes: list[dict] = []
        self.findings: list[dict] = []
        self.series: list[dict] = []
        self.time_marks: list[dict] = []
        self._next_id = 1
        self.partial = False
        self.stop_reason: str | None = None

    def add(
        self,
        parent_id: int | None,
        name: str,
        label: str,
        type_name: str,
        ranges: list[list[int]],
        *,
        value=None,
        display: str | None = None,
        status: str = "field",
        nature: str = "fact",
        spec_ref: str = "",
        bits: dict | None = None,
        view: str = "file",
        paint: bool = True,
    ) -> int:
        node_id = self._next_id
        self._next_id += 1
        clean_ranges = []
        for offset, length in ranges:
            if length <= 0:
                continue
            clean_ranges.append([int(offset), int(length)])
            if paint and view == "file":
                self.coverage.paint(int(offset), int(length), status)
        node = {
            "id": node_id,
            "parent_id": parent_id,
            "name": name,
            "label": label,
            "type": type_name,
            "ranges": clean_ranges,
            "bits": bits,
            "value": value,
            "display": display if display is not None else ("" if value is None else str(value)),
            "status": status,
            "nature": nature,
            "spec_ref": spec_ref,
            "view": view,
            "children_count": 0,
        }
        self.nodes.append(node)
        if parent_id is not None:
            for parent in self.nodes:
                if parent["id"] == parent_id:
                    parent["children_count"] += 1
                    break
        return node_id

    def add_series(self, parent_id: int, name: str, start: int, stride: int, count: int, item_size: int, status: str) -> None:
        self.series.append(
            {
                "parent_id": parent_id,
                "name": name,
                "start": start,
                "stride": stride,
                "count": count,
                "item_size": item_size,
                "status": status,
            }
        )
        for parent in self.nodes:
            if parent["id"] == parent_id:
                parent["children_count"] += count
                break

    def finding(
        self,
        code: str,
        severity: str,
        message: str,
        ranges: list[list[int]],
        *,
        nature: str = "fact",
        causes: list[str] | None = None,
    ) -> None:
        lowered = message.lower()
        for word in FORBIDDEN:
            if word in lowered:
                raise ValueError("achado automatico com linguagem conclusiva")
        self.findings.append(
            {
                "code": code,
                "severity": severity,
                "nature": nature,
                "ranges": ranges,
                "message": message,
                "possible_causes": causes or [],
                "validated": False,
            }
        )

    def mark_time(self, offset: int, seconds: float, precision: str) -> None:
        self.time_marks.append({"offset": offset, "seconds": seconds, "precision": precision})
