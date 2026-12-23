"""Montagem da árvore de nós e dos achados."""

from __future__ import annotations

from forensics.binary_map.coverage import CoverageMap

FORBIDDEN = ("adulterado", "falso", "fraude")

CATEGORIES = ("page", "crc", "segment", "header", "metadata", "codec", "payload", "unknown", "invalid")

_DEFAULT_CATEGORY = {
    "field": "header",
    "opaque": "payload",
    "padding": "payload",
    "unreferenced": "unknown",
    "unknown": "unknown",
    "invalid": "invalid",
}


class MapBuilder:
    def __init__(self, size: int):
        self.size = size
        self.coverage = CoverageMap(size)
        self.nodes: list[dict] = []
        self.findings: list[dict] = []
        self.series: list[dict] = []
        # Bytes que pertencem a um nó com filhos e a nenhum dos filhos dele.
        self.frames: dict[int, list[list[int]]] = {}
        self.time_marks: list[dict] = []
        self.units: list[dict] = []
        self.summary: dict = {}
        self._next_id = 1
        self._by_id: dict[int, dict] = {}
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
        category: str | None = None,
        help: str = "",
        time: float | None = None,
        duration: float | None = None,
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
        if category is None:
            category = _DEFAULT_CATEGORY.get(status, "header")
        if category not in CATEGORIES:
            raise ValueError(f"categoria desconhecida: {category}")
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
            "category": category,
            "help": help,
            "time": time,
            "duration": duration,
            "has_finding": False,
        }
        self.nodes.append(node)
        self._by_id[node_id] = node
        if parent_id is not None:
            parent = self._by_id.get(parent_id)
            if parent is not None:
                parent["children_count"] += 1
        return node_id

    def node(self, node_id: int) -> dict | None:
        return self._by_id.get(node_id)

    def update(self, node_id: int, **fields) -> None:
        node = self._by_id[node_id]
        node.update(fields)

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
        parent = self._by_id.get(parent_id)
        if parent is not None:
            parent["children_count"] += count

    def finding(
        self,
        code: str,
        severity: str,
        message: str,
        ranges: list[list[int]],
        *,
        nature: str = "fact",
        causes: list[str] | None = None,
        node_id: int | None = None,
        data: dict | None = None,
        anchor: int | None = None,
    ) -> None:
        lowered = message.lower()
        for word in FORBIDDEN:
            if word in lowered:
                raise ValueError("achado automatico com linguagem conclusiva")
        if anchor is None:
            anchor = ranges[0][0] if ranges else 0
        self.findings.append(
            {
                "code": code,
                "severity": severity,
                "nature": nature,
                "ranges": ranges,
                "anchor": int(anchor),
                "message": message,
                "possible_causes": causes or [],
                "validated": False,
                "data": data or {},
            }
        )
        current = self._by_id.get(node_id) if node_id is not None else None
        while current is not None:
            current["has_finding"] = True
            current = self._by_id.get(current["parent_id"]) if current["parent_id"] is not None else None

    def flag_nodes_covering(self, offset: int, length: int) -> None:
        """Marca o nó mais específico que contém o trecho e seus ancestrais."""
        best = None
        for node in self.nodes:
            if node["view"] != "file":
                continue
            for start, size in node["ranges"]:
                if start <= offset and offset + length <= start + size:
                    if best is None or size < best[1]:
                        best = (node["id"], size)
                    break
        if best is not None:
            current = self._by_id.get(best[0])
            while current is not None:
                current["has_finding"] = True
                current = self._by_id.get(current["parent_id"]) if current["parent_id"] is not None else None

    def mark_time(self, offset: int, seconds: float, precision: str) -> None:
        self.time_marks.append({"offset": offset, "seconds": seconds, "precision": precision})

    def add_unit(self, offset: int, size: int, time: float, duration: float, node_id: int, kind: str) -> None:
        """Pacote ou quadro com posição no tempo, para a linha do tempo."""
        self.units.append(
            {"offset": offset, "size": size, "time": time, "duration": duration, "node_id": node_id, "kind": kind}
        )
