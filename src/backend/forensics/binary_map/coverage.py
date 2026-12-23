"""Cobertura: cada byte tem exatamente uma situação."""

from __future__ import annotations

STATUSES = ("field", "opaque", "padding", "unreferenced", "unknown", "invalid")

# Maior número vence. Campo detalhado prevalece sobre carga opaca.
# Inválido e não identificado prevalecem sobre os dois, para não esconder falha.
_RANK = {
    "opaque": 1,
    "field": 2,
    "padding": 3,
    "unreferenced": 4,
    "unknown": 5,
    "invalid": 6,
}


class CoverageMap:
    def __init__(self, size: int):
        self.size = size
        self._paints: list[tuple[int, int, str]] = []
        self.overlaps: list[tuple[int, int]] = []

    def paint(self, start: int, length: int, status: str) -> None:
        if status not in _RANK:
            raise ValueError(f"situacao desconhecida: {status}")
        if length <= 0 or start >= self.size:
            return
        if start < 0:
            length += start
            start = 0
        end = min(self.size, start + length)
        if end <= start:
            return
        if self._paints:
            last_s, last_e, last_st = self._paints[-1]
            if last_e == start and last_st == status:
                self._paints[-1] = (last_s, end, status)
                return
        self._paints.append((start, end, status))

    def finalize(self) -> list[dict]:
        marks = [0] * (0)  # placeholder to keep type checkers quiet
        del marks
        events: list[tuple[int, int, str]] = []
        for start, end, status in self._paints:
            events.append((start, 1, status))
            events.append((end, 0, status))
        events.sort(key=lambda item: (item[0], item[1]))
        active: dict[str, int] = {}
        regions: list[dict] = []
        cursor = 0
        idx = 0
        while idx < len(events) or cursor < self.size:
            next_pos = events[idx][0] if idx < len(events) else self.size
            if next_pos > cursor:
                status = self._winner(active)
                if len(active) > 1:
                    self.overlaps.append((cursor, next_pos - cursor))
                self._append(regions, cursor, next_pos - cursor, status)
                cursor = next_pos
            if idx >= len(events):
                break
            pos = events[idx][0]
            while idx < len(events) and events[idx][0] == pos:
                _, kind, status = events[idx]
                if kind == 1:
                    active[status] = active.get(status, 0) + 1
                else:
                    active[status] = active.get(status, 1) - 1
                    if active[status] <= 0:
                        active.pop(status, None)
                idx += 1
        if cursor < self.size:
            self._append(regions, cursor, self.size - cursor, "unknown")
        total = sum(item["length"] for item in regions)
        if total != self.size:
            raise RuntimeError(f"cobertura {total} != tamanho {self.size}")
        return regions

    def _winner(self, active: dict[str, int]) -> str:
        if not active:
            return "unknown"
        return max(active, key=lambda status: _RANK[status])

    @staticmethod
    def _append(regions: list[dict], start: int, length: int, status: str) -> None:
        if length <= 0:
            return
        if regions and regions[-1]["status"] == status and regions[-1]["start"] + regions[-1]["length"] == start:
            regions[-1]["length"] += length
            return
        regions.append({"start": start, "length": length, "status": status})


def summarize(regions: list[dict], size: int) -> dict:
    counts = {status: 0 for status in STATUSES}
    for region in regions:
        counts[region["status"]] += region["length"]
    return {
        "file_size": size,
        "bytes": counts,
        "percent": {
            status: (0.0 if size == 0 else round(100.0 * counts[status] / size, 4))
            for status in STATUSES
        },
        "complete": sum(counts.values()) == size,
    }
