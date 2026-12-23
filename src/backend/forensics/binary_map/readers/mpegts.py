"""Leitor de MPEG-TS: tabelas PAT e PMT, pacotes, tempo pelo PTS e continuidade de cada fluxo.

Cobre pacotes de 188 bytes, de 192 (M2TS, de câmeras e Blu-ray) e de 204.
"""

from __future__ import annotations

import numpy as np

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import Box, Walker, opened, plural, size_text
from forensics.binary_map.source import ByteSource

MAX_RUNS = 1_000
MAX_GROUPS = 60_000
MAX_LOSSES = 100
CHUNK = 1 << 16

STREAMS = {0x01: "vídeo MPEG-1", 0x02: "vídeo MPEG-2", 0x03: "áudio MPEG-1", 0x04: "áudio MPEG-2", 0x06: "dados privados", 0x0F: "áudio AAC", 0x10: "vídeo MPEG-4",
           0x11: "áudio AAC LATM", 0x15: "metadados", 0x1B: "vídeo H.264", 0x20: "vídeo H.264 MVC", 0x24: "vídeo H.265", 0x42: "vídeo AVS", 0x80: "áudio LPCM",
           0x81: "áudio AC-3", 0x82: "áudio DTS", 0x83: "áudio TrueHD", 0x84: "áudio E-AC-3", 0x85: "áudio DTS-HD", 0x86: "sinalização SCTE-35", 0x87: "áudio E-AC-3",
           0x90: "legendas PGS", 0xEA: "vídeo VC-1"}
PIDS = {0: "PAT", 1: "CAT", 0x10: "NIT", 0x11: "SDT", 0x12: "EIT", 0x14: "TDT", 0x1FFF: "nulo"}


def packet_layout(data, size: int) -> tuple[int, int] | None:
    """Tamanho do pacote e posição do 0x47 dentro dele."""
    for packet, lead in ((188, 0), (192, 4), (204, 0)):
        total = min(5, size // packet)
        if total >= 3 and all(data[i * packet + lead] == 0x47 for i in range(total)):
            return packet, lead
    return None


def read_mpegts(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Ts(data, src.size, builder, "MPEG-TS", "ISO/IEC 13818-1", ">").run()


def _pts(raw: bytes) -> int:
    return ((raw[0] >> 1) & 7) << 30 | raw[1] << 22 | (raw[2] >> 1) << 15 | raw[3] << 7 | raw[4] >> 1


class _Ts(Walker):
    def run(self) -> None:
        self.packet, self.lead = packet_layout(self.d, self.size) or (188, 0)
        self.streams: dict[int, int] = {}
        self.programs: dict[int, int] = {}
        self.sections = {0}
        self.shown: set[tuple[int, bytes]] = set()
        self.counts: dict[int, int] = {}
        self.last: dict[int, int] = {}
        self.losses: list[tuple[int, int, int, int]] = []
        self.starts: list[int] = []
        self.base: float | None = None
        self.final = 0.0
        self.groups = 0
        root = self.root
        runs = []
        pos = 0
        gaps = 0
        while pos + self.packet <= self.size:
            end = self.synced(pos)
            if end > pos:
                runs.append((pos, end))
                self.scan(pos, end)
            if end + self.packet > self.size:
                pos = end
                break
            gaps += 1
            following = self.resync(end + 1) if gaps <= MAX_RUNS else self.size
            pos = following
            if following >= self.size:
                pos = end
                break
            runs.append((end, -following))
        self.video = next((pid for pid, kind in self.streams.items() if "vídeo" in STREAMS.get(kind, "")), None)
        if self.video is None:
            self.video = next(iter(self.streams), None)
        self.clock_base()
        many = self.size // self.packet > 20_000
        for start, end in runs:
            if end < 0:
                self.quiet = False
                self.stray(root, -end, "sem sincronismo de pacote", causes=["conteúdo corrompido ou sobrescrito", "dados inseridos"])
            elif many:
                with self.silent(start, end):
                    self.packets(start, end)
            else:
                self.packets(start, end)
        root.pos = max(root.pos, pos)
        self.tail("do último pacote")
        self.report()

    # Varredura rápida

    def synced(self, pos: int) -> int:
        """Fim da sequência de pacotes com 0x47 no lugar."""
        while pos + self.packet <= self.size:
            count = min(CHUNK, (self.size - pos) // self.packet)
            marks = np.frombuffer(self.d, np.uint8, count * self.packet, pos)[self.lead :: self.packet]
            bad = np.flatnonzero(marks != 0x47)
            stop = int(bad[0]) if bad.size else count
            del marks
            pos += stop * self.packet
            if bad.size:
                return pos
        return pos

    def resync(self, pos: int) -> int:
        while True:
            at = self.d.find(b"\x47", pos)
            if at < 0:
                return self.size
            start = at - self.lead
            if start >= pos and all(at + i * self.packet < self.size and self.d[at + i * self.packet] == 0x47 for i in (1, 2, 3)):
                return start
            pos = at + 1

    def scan(self, start: int, end: int) -> None:
        """Contagem por PID, continuidade e tabelas, em blocos."""
        for lo in range(start, end, CHUNK * self.packet):
            count = min(CHUNK, (end - lo) // self.packet)
            raw = np.frombuffer(self.d, np.uint8, count * self.packet, lo).reshape(count, self.packet)
            head = raw[:, self.lead : self.lead + 6].copy()
            del raw
            pid = ((head[:, 1].astype(np.int32) & 0x1F) << 8) | head[:, 2]
            control, counter = (head[:, 3] >> 4) & 3, head[:, 3] & 15
            jump = ((control & 2) != 0) & (head[:, 4] > 0) & ((head[:, 5] & 0x80) != 0)
            unit = (head[:, 1] & 0x40) != 0
            order = np.argsort(pid, kind="stable")
            ids, firsts = np.unique(pid[order], return_index=True)
            for k, value in enumerate(ids.tolist()):
                rows = order[firsts[k] : firsts[k + 1] if k + 1 < len(firsts) else count]
                self.counts[value] = self.counts.get(value, 0) + len(rows)
                if value == 0x1FFF:
                    continue
                loaded = rows[(control[rows] & 1) != 0]
                if loaded.size:
                    now = counter[loaded].astype(np.int16)
                    before = np.concatenate(([self.last.get(value, -1)], now[:-1]))
                    # Repetir uma vez o mesmo contador é permitido pela norma.
                    lost = (before >= 0) & (now != before) & (now != (before + 1) % 16) & ~jump[loaded]
                    for i in np.flatnonzero(lost)[: MAX_LOSSES * 10].tolist():
                        self.losses.append((lo + int(loaded[i]) * self.packet, value, int(before[i]), int(now[i])))
                    self.last[value] = int(now[-1])
                if value in self.sections:
                    for i in rows[unit[rows]][:50].tolist():
                        self.section(lo + i * self.packet, value)
            wanted = [p for p in self.streams]
            if wanted:
                self.starts.extend((lo + np.flatnonzero(unit & np.isin(pid, wanted)).astype(np.int64) * self.packet).tolist())

    def payload(self, at: int) -> tuple[int, int]:
        """Início e fim da carga do pacote."""
        head = at + self.lead
        control = (self.d[head + 3] >> 4) & 3
        start = head + 4 + (1 + self.d[head + 4] if control & 2 else 0)
        end = head + 188
        return (min(start, end) if control & 1 else end), end

    def section(self, at: int, pid: int) -> None:
        start, end = self.payload(at)
        if start >= end:
            return
        start += 1 + self.d[start]
        raw = self.d[start:end]
        if len(raw) < 12:
            return
        stop = min(len(raw), 3 + (((raw[1] & 15) << 8) | raw[2]) - 4)
        if pid == 0 and raw[0] == 0:
            for i in range(8, stop - 3, 4):
                program, target = raw[i] << 8 | raw[i + 1], (raw[i + 2] & 31) << 8 | raw[i + 3]
                if program:
                    self.programs[target] = program
                    self.sections.add(target)
        elif raw[0] == 2:
            i = 12 + ((raw[10] & 15) << 8 | raw[11])
            while i + 5 <= stop:
                self.streams[(raw[i + 1] & 31) << 8 | raw[i + 2]] = raw[i]
                i += 5 + ((raw[i + 3] & 15) << 8 | raw[i + 4])

    def stamp(self, at: int) -> float | None:
        """PTS do PES que começa neste pacote, em segundos."""
        start, end = self.payload(at)
        raw = self.d[start : min(end, start + 14)]
        if len(raw) == 14 and raw[:3] == b"\0\0\1" and raw[7] & 0x80:
            return _pts(raw[9:14]) / 90_000
        return None

    def pid(self, at: int) -> int:
        return (self.d[at + self.lead + 1] & 31) << 8 | self.d[at + self.lead + 2]

    def clock_base(self) -> None:
        found = [t for t in (self.stamp(at) for at in self.starts[:400]) if t is not None]
        self.base = min(found) if found else None

    # Árvore

    def packets(self, start: int, end: int) -> None:
        """Um item por quadro de vídeo: do pacote que começa o quadro até o próximo."""
        root = self.root
        marks = [at for at in self.starts if start <= at < end and self.pid(at) == self.video]
        root.pos = start
        if not marks:
            self.group(start, end, "Pacotes", None, None)
            return
        if marks[0] > start:
            self.group(start, marks[0], "Pacotes antes do primeiro quadro", None, None)
        times = [self.stamp(at) for at in marks]
        order = sorted(t for t in times if t is not None)
        steps = [b - a for a, b in zip(order, order[1:]) if 0 < b - a < 5]
        step = sorted(steps)[len(steps) // 2] if steps else 0.0
        for i, at in enumerate(marks):
            stop = marks[i + 1] if i + 1 < len(marks) else end
            if self.groups >= MAX_GROUPS or not self.room():
                self.skip(root, end)
                self.groups += len(marks) - i
                break
            time = times[i] - self.base if times[i] is not None and self.base is not None else None
            self.group(at, stop, f"Quadro {self.groups}", time if time is not None and time >= 0 else None, step)
            self.groups += 1

    def group(self, start: int, end: int, label: str, time: float | None, step: float | None) -> None:
        count = (end - start) // self.packet
        box = self.root.box("group", label, end, "bin_block", time=time, duration=step if time is not None else None)
        if self.detailed():
            for i in range(count):
                if not self.detailed():
                    box.data("Demais pacotes")
                    break
                self.one(box, start + i * self.packet)
        else:
            self.b.update(box.id, status="opaque")
            self.paint(start, end, "opaque")
        shown = f"{plural(count, 'pacote', 'pacotes')} · {size_text(end - start)}"
        if time is not None:
            shown = f"{fmt.clock(time)} · {shown}"
            self.final = max(self.final, time + (step or 0))
            self.unit(start, end, time, step or 0, box.id)
        if box.kids:
            box.close(shown)
        else:
            self.b.update(box.id, display=shown)

    def one(self, parent: Box, at: int) -> None:
        d = self.d
        head = at + self.lead
        pid = self.pid(at)
        begins = bool(d[head + 1] & 0x40)
        control, counter = (d[head + 3] >> 4) & 3, d[head + 3] & 15
        kind = PIDS.get(pid) or ("PMT" if pid in self.programs else STREAMS.get(self.streams.get(pid, -1), "")) or "não listado"
        notes = [kind, f"contador {counter}"]
        # Tabela repetida não é aberta de novo.
        table = begins and pid in self.sections and (pid, d[at + self.lead + 4 : at + self.lead + 60]) not in self.shown
        full = table or begins or control & 2
        extra = {"category": "crc" if pid in self.sections else "codec" if pid == 0x1FFF else "payload"}
        if not full:
            parent.pos = at
            parent._leaf("packet", f"PID {pid}", "bin_data", at + self.packet, display=" · ".join(notes), status="opaque", **extra)
            return
        box = parent.box("packet", f"PID {pid}", at + self.packet, start=at, **extra)
        if self.lead:
            box.num("arrival", "Instante de chegada", "I", lambda v: f"{fmt.num(v & 0x3FFFFFFF)} (27 MHz)")
        box.tag("sync", "Sincronismo", 1, lambda _raw: "47")
        box.num("pid", "PID e opções", "H", lambda v: f"{v & 0x1FFF}" + (" · início de unidade" if v & 0x4000 else "") + (" · com erro" if v & 0x8000 else ""))
        box.num("control", "Controle e contador", "B", lambda v: {1: "só carga", 2: "só adaptação", 3: "adaptação e carga"}.get((v >> 4) & 3, "reservado")
                + f", contador {v & 15}" + (", cifrado" if v >> 6 else ""))
        start, end = self.payload(at)
        if control & 2:
            self.adaptation(box, start if control & 1 else end, notes)
        if start < end and box.pos <= start:
            box.pos = start
            if table:
                self.shown.add((pid, d[at + self.lead + 4 : at + self.lead + 60]))
                self.table(box, end, pid, notes)
            elif begins and pid not in self.sections:
                self.pes(box, end, notes)
            box.data("Carga", end)
        if self.packet == 204:
            box.data("Correção de erros", at + 204)
        box.close(" · ".join(notes))

    def adaptation(self, parent: Box, end: int, notes: list[str]) -> None:
        box = parent.box("adaptation", "Adaptação", end)
        size = box.num("size", "Tamanho", "B", size_text) or 0
        if size:
            bits = box.num("flags", "Opções", "B", lambda v: f"0x{v:02X}" + (" · descontinuidade" if v & 0x80 else "") + (" · acesso aleatório" if v & 0x40 else "")) or 0
            if bits & 0x40:
                notes.append("acesso aleatório")
            if bits & 0x10:
                box.text("pcr", "PCR", 6, lambda raw: self.span(((int.from_bytes(raw, "big") >> 15) * 300 + (int.from_bytes(raw, "big") & 511)) / 27e6),
                         "Relógio de referência do programa.", category="segment")
        box.data("Preenchimento", status="padding")
        box.close(size_text(size))

    def span(self, seconds: float) -> str:
        text = f"{fmt.dec(seconds, 6)} s"
        return text + (f" · {fmt.clock(seconds - self.base)} do início" if self.base is not None and seconds >= self.base else "")

    def pes(self, parent: Box, end: int, notes: list[str]) -> None:
        d = self.d
        pos = parent.pos
        if d[pos : pos + 3] != b"\0\0\1" or pos + 9 > end:
            return
        code = d[pos + 3]
        if code in (0xBC, 0xBE, 0xBF, 0xF0, 0xF1, 0xF2, 0xF8, 0xFF):
            return
        box = parent.box("pes", "Cabeçalho PES", min(end, pos + 9 + d[pos + 8]))
        box.tag("start", "Início", 3, lambda raw: raw.hex(" ").upper())
        box.num("stream", "Fluxo", "B", lambda v: f"0x{v:02X} · {'vídeo' if 0xE0 <= v < 0xF0 else 'áudio' if 0xC0 <= v < 0xE0 else 'outro'}")
        box.num("size", "Tamanho", "H", lambda v: size_text(v) if v else "não informado")
        bits = box.num("flags", "Opções", "H", lambda v: f"0x{v:04X}") or 0
        box.num("head", "Tamanho do cabeçalho", "B", size_text)
        if bits & 0x80:
            raw = box.text("pts", "PTS", 5, lambda v: self.span(_pts(v) / 90_000), "Instante de apresentação.", category="segment")
            if raw:
                notes.append(f"PTS {fmt.dec(_pts(raw) / 90_000, 3)} s")
            if bits & 0x40:
                box.text("dts", "DTS", 5, lambda v: self.span(_pts(v) / 90_000), "Instante de decodificação.", category="segment")
        box.data("Demais campos", status="field")
        box.close()

    def table(self, parent: Box, end: int, pid: int, notes: list[str]) -> None:
        d = self.d
        pointer = d[parent.pos]
        parent.num("pointer", "Deslocamento", "B")
        if pointer:
            parent.data("Fim da tabela anterior", parent.pos + pointer)
        pos = parent.pos
        if pos + 8 > end:
            return
        size = ((d[pos + 1] & 15) << 8) | d[pos + 2]
        stop = min(end, pos + 3 + size)
        kind = d[pos]
        name = {0: "PAT", 2: "PMT", 0x42: "SDT", 0x40: "NIT"}.get(kind, f"0x{kind:02X}")
        box = parent.box("table", f"Tabela {name}", stop, "bin_list")
        box.num("id", "Identificador", "B", lambda v: f"0x{v:02X} · {name}")
        box.num("size", "Tamanho", "H", lambda v: size_text(v & 0xFFF))
        if kind in (0, 2) and pos + 3 + size <= end:
            box.num("number", "Número do programa" if kind == 2 else "Identificador do transporte", "H")
            box.num("version", "Versão", "B", lambda v: f"{(v >> 1) & 31}{', em vigor' if v & 1 else ''}")
            box.num("section", "Seção", "B")
            box.num("last", "Última seção", "B")
            if kind == 0:
                while box.pos + 8 <= stop:
                    program = d[box.pos] << 8 | d[box.pos + 1]
                    box.num("program", f"Programa {program}" if program else "Rede", "I", lambda v: f"PID {v & 0x1FFF}")
            else:
                box.num("pcr", "PID do relógio", "H", lambda v: str(v & 0x1FFF))
                size = box.num("info", "Tamanho dos descritores", "H", lambda v: size_text(v & 0xFFF)) or 0
                box.data("Descritores", box.pos + (size & 0xFFF), "field", category="metadata")
                while box.pos + 9 <= stop:
                    i = box.pos
                    target, more = (d[i + 1] & 31) << 8 | d[i + 2], (d[i + 3] & 15) << 8 | d[i + 4]
                    shown = STREAMS.get(d[i], f"tipo 0x{d[i]:02X}")
                    entry = box.box("stream", f"Fluxo do PID {target}", min(stop - 4, i + 5 + more))
                    entry.num("kind", "Tipo", "B", lambda v, s=shown: f"0x{v:02X} · {s}")
                    entry.num("pid", "PID", "H", lambda v: str(v & 0x1FFF))
                    entry.num("info", "Tamanho dos descritores", "H", lambda v: size_text(v & 0xFFF))
                    entry.data("Descritores", status="field", category="metadata")
                    entry.close(shown)
            box.data("Conteúdo", stop - 4, "field")
            box.num("crc", "CRC-32", "I", lambda v: f"{v:08X}", category="crc")
        else:
            box.data("Conteúdo", status="field")
        box.close()
        notes[0] = name
        # O resto do pacote depois da tabela é 0xFF por norma.
        if parent.pos < end and not d[parent.pos : end].strip(b"\xff"):
            parent.data("Preenchimento", end, "padding")

    def report(self) -> None:
        total = sum(self.counts.values())
        if self.losses:
            per: dict[int, int] = {}
            for _at, pid, _before, _now in self.losses:
                per[pid] = per.get(pid, 0) + 1
            where = ", ".join(f"PID {pid}: {n}" for pid, n in sorted(per.items())[:6])
            self.b.finding("TS_CONTINUITY", "medium", f"{plural(len(self.losses), 'salto', 'saltos')} no contador de continuidade ({where})",
                           [[at, self.packet] for at, *_rest in sorted(self.losses)[:MAX_LOSSES]],
                           causes=["pacotes perdidos na transmissão ou na gravação", "trechos retirados ou emendados", "junção de arquivos"],
                           data={"first": [{"offset": at, "pid": pid, "before": before, "now": now} for at, pid, before, now in sorted(self.losses)[:20]]})
        kinds = [STREAMS.get(kind, f"tipo 0x{kind:02X}") for kind in self.streams.values()]
        listed = set(self.streams) | set(self.programs) | set(PIDS)
        self.b.summary.update(frames=self.groups, unit_label="quadros", duration_s=round(self.final, 3), packets=total, packet_size=self.packet,
                              pids={str(pid): n for pid, n in sorted(self.counts.items())}, unlisted_pids=[p for p in sorted(self.counts) if p not in listed])
        self.finish(" · ".join([*kinds[:4], plural(total, "pacote", "pacotes"), *([fmt.clock(self.final)] if self.final else [])]))
