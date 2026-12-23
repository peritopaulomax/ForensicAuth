"""Leitor de Matroska e WebM: elementos EBML, faixas, grupos e blocos com tempo."""

from __future__ import annotations

import struct
import zlib

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import MAX_REGIONS, Box, Walker, moment, opened, plural, size_text, text_of
from forensics.binary_map.source import ByteSource

CRC_LIMIT = 64 * 1024 * 1024
MAX_DEPTH = 12
_CLUSTER = b"\x1f\x43\xb6\x75"

# Código: (rótulo, tipo). m: contém outros; u, i, f: número; s, 8: texto; d: data; b: binário.
ELEMENTS = {
    0x1A45DFA3: ("EBML", "m"), 0x4286: ("Versão EBML", "u"), 0x42F7: ("Versão EBML para leitura", "u"), 0x42F2: ("Maior identificador", "u"), 0x42F3: ("Maior tamanho", "u"),
    0x4282: ("Tipo do documento", "s"), 0x4287: ("Versão do tipo", "u"), 0x4285: ("Versão do tipo para leitura", "u"), 0xEC: ("Reserva (Void)", "v"), 0xBF: ("CRC-32", "c"),
    0x18538067: ("Segmento", "m"), 0x114D9B74: ("Sumário (SeekHead)", "m"), 0x4DBB: ("Entrada do sumário", "m"), 0x53AB: ("Elemento", "e"), 0x53AC: ("Posição", "u"),
    0x1549A966: ("Informações", "m"), 0x73A4: ("Identificador do segmento", "b"), 0x7384: ("Nome do arquivo", "8"), 0x3CB923: ("Segmento anterior", "b"),
    0x3EB923: ("Próximo segmento", "b"), 0x2AD7B1: ("Escala de tempo (ns)", "u"), 0x4489: ("Duração", "f"), 0x4461: ("Data de criação", "d"), 0x7BA9: ("Título", "8"),
    0x4D80: ("Biblioteca", "8"), 0x5741: ("Programa", "8"),
    0x1654AE6B: ("Faixas", "m"), 0xAE: ("Faixa", "m"), 0xD7: ("Número", "u"), 0x73C5: ("Identificador", "u"), 0x83: ("Tipo", "u"), 0xB9: ("Ativada", "u"), 0x88: ("Padrão", "u"),
    0x55AA: ("Forçada", "u"), 0x9C: ("Aceita agrupamento", "u"), 0x6DE7: ("Cache mínimo", "u"), 0x23E383: ("Duração do quadro (ns)", "u"), 0x23314F: ("Escala da faixa", "f"),
    0x536E: ("Nome", "8"), 0x22B59C: ("Idioma", "s"), 0x22B59D: ("Idioma (IETF)", "s"), 0x86: ("Codec", "s"), 0x63A2: ("Dados do codec", "b"), 0x258688: ("Nome do codec", "8"),
    0x56AA: ("Atraso do codec (ns)", "u"), 0x56BB: ("Pré-rolagem (ns)", "u"), 0xE0: ("Vídeo", "m"), 0xB0: ("Largura", "u"), 0xBA: ("Altura", "u"), 0x54B0: ("Largura de exibição", "u"),
    0x54BA: ("Altura de exibição", "u"), 0x54B2: ("Unidade de exibição", "u"), 0x9A: ("Entrelaçado", "u"), 0x9D: ("Ordem dos campos", "u"), 0x53B8: ("Modo estéreo", "u"), 0x55B0: ("Cor", "m"),
    0xE1: ("Áudio", "m"), 0xB5: ("Taxa de amostragem", "f"), 0x78B5: ("Taxa de saída", "f"), 0x9F: ("Canais", "u"), 0x6264: ("Bits por amostra", "u"), 0x6D80: ("Codificações", "m"),
    0x1F43B675: ("Grupo (Cluster)", "m"), 0xE7: ("Tempo do grupo", "u"), 0xA7: ("Posição do grupo", "u"), 0xAB: ("Tamanho do grupo anterior", "u"), 0xA3: ("Bloco", "k"),
    0xA0: ("Bloco com dados extras", "m"), 0xA1: ("Bloco", "k"), 0x9B: ("Duração do bloco", "u"), 0xFB: ("Referência", "i"), 0x75A2: ("Descarte no fim (ns)", "i"), 0x75A1: ("Acréscimos", "m"),
    0x1C53BB6B: ("Índice (Cues)", "m"), 0xBB: ("Ponto do índice", "m"), 0xB3: ("Tempo", "u"), 0xB7: ("Posições", "m"), 0xF7: ("Faixa", "u"), 0xF1: ("Posição do grupo", "u"),
    0xF0: ("Posição no grupo", "u"), 0xB2: ("Duração", "u"), 0x5378: ("Número do bloco", "u"),
    0x1043A770: ("Capítulos", "m"), 0x45B9: ("Edição", "m"), 0xB6: ("Capítulo", "m"), 0x73C4: ("Identificador do capítulo", "u"), 0x91: ("Início (ns)", "u"), 0x92: ("Fim (ns)", "u"),
    0x80: ("Texto do capítulo", "m"), 0x85: ("Nome", "8"), 0x437C: ("Idioma", "s"), 0x45BC: ("Identificador da edição", "u"),
    0x1254C367: ("Etiquetas", "m"), 0x7373: ("Etiqueta", "m"), 0x63C0: ("Alvo", "m"), 0x67C8: ("Campo", "m"), 0x45A3: ("Nome", "8"), 0x4487: ("Valor", "8"), 0x447A: ("Idioma", "s"),
    0x4484: ("Padrão", "u"), 0x68CA: ("Nível do alvo", "u"), 0x63CA: ("Tipo do alvo", "s"), 0x63C5: ("Faixa do alvo", "u"),
    0x1941A469: ("Anexos", "m"), 0x61A7: ("Anexo", "m"), 0x466E: ("Nome do arquivo", "8"), 0x4660: ("Tipo MIME", "s"), 0x465C: ("Conteúdo", "b"), 0x46AE: ("Identificador", "u"), 0x467E: ("Descrição", "8"),
}
_KINDS = {1: "vídeo", 2: "áudio", 3: "complexa", 16: "logotipo", 17: "legenda", 18: "botões", 32: "controle", 33: "metadados"}
_TOP = {0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1F43B675, 0x1C53BB6B, 0x1043A770, 0x1254C367, 0x1941A469}


def read_matroska(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Mkv(data, src.size, builder, "Matroska", "RFC 9559", ">").run()


class _Mkv(Walker):
    def run(self) -> None:
        self.scale = 1_000_000
        self.duration = 0.0
        self.tracks: dict[int, dict] = {}
        self.track: dict = {}
        self.cluster_time = 0
        self.clusters: set[int] = set()
        self.cues: list[tuple[int, int]] = []
        self.seek: tuple[int, int] | None = None
        self.segment = 0
        self.blocks = 0
        self.frames: dict[int, list] = {}
        self.kind = ""
        self.final = 0.0
        self.crcs: list[tuple[int, int]] = []
        root = self.root
        while root.pos < self.size:
            head = self.header(root.pos)
            if head is None or head[0] not in (0x1A45DFA3, 0x18538067, 0xEC):
                break
            self.element(root, self.size, 0)
        self.tail("do segmento")
        self.report()

    def header(self, pos: int) -> tuple[int, int, int] | None:
        """Identificador, tamanho (-1 quando aberto) e bytes de cabeçalho."""
        raw = self.d[pos : pos + 12]
        if not raw or not raw[0]:
            return None
        width = 9 - raw[0].bit_length()
        if width > 4 or len(raw) < width + 1 or not raw[width]:
            return None
        code = int.from_bytes(raw[:width], "big")
        wide = 9 - raw[width].bit_length()
        body = raw[width : width + wide]
        if len(body) < wide:
            return None
        size = int.from_bytes(body, "big") & ((1 << (7 * wide)) - 1)
        return code, -1 if size == (1 << (7 * wide)) - 1 else size, width + wide

    def element(self, parent: Box, end: int, depth: int) -> str:
        start = parent.pos
        code, size, head = self.header(start)  # quem chama já conferiu
        label, kind = ELEMENTS.get(code, (f"Elemento {code:X}", "b"))
        open_ = size < 0
        stop = self.open_end(code, start + head, end) if open_ else start + head + size
        short = stop > end
        stop = min(stop, end)
        if code == 0x18538067:
            self.segment = start + head
        elif code == 0x1F43B675:
            self.clusters.add(start)
        elif code == 0xAE:
            self.track = {}
        elif kind == "k":
            self.block(parent, code, start, head, stop)
            return ""
        shown = ""
        if not self.room():
            self.skip(parent, stop)
            if code == 0x1F43B675:
                self.blocks += 1
            return ""
        nested = kind == "m" and depth < MAX_DEPTH
        box = parent.box("element", label, stop, "bin_list" if nested else "bin_chunk", help=f"Elemento {code:X}.")
        width = (code.bit_length() + 7) // 8
        box.tag("id", "Identificador", width, lambda raw: raw.hex().upper())
        box.text("size", "Tamanho", head - width, lambda _raw: "aberto" if open_ else size_text(size), category="segment",
                 help="Gravação ao vivo não preenche o tamanho." if open_ else "")
        with self.inside(short):
            shown = self.nest(box, code, stop, depth) if nested else self.leaf(box, code, kind, stop)
        if code == 0xAE:
            shown = self.close_track()
        box.close(shown or size_text(stop - start - head))
        if short and not self.over:
            box.note("GEN_SIZE", "medium", f"{label} passa do fim: faltam {size_text(start + head + size - end)}", start, start + head,
                     ["arquivo cortado", "gravação interrompida", "tamanho alterado"])
        return shown

    def open_end(self, code: int, pos: int, end: int) -> int:
        """Elemento sem tamanho vai até o próximo do mesmo nível."""
        if code != 0x1F43B675:
            return end
        while pos < end:
            head = self.header(pos)
            if head is None or head[0] in _TOP:
                return pos
            if head[1] < 0:
                return end
            pos += head[2] + head[1]
        return end

    def nest(self, box: Box, code: int, end: int, depth: int) -> str:
        count = 0
        last: dict[str, str] = {}
        total = 0
        while box.pos < end:
            head = self.header(box.pos)
            if head is None or (head[0] not in ELEMENTS and head[1] > end - box.pos):
                if self.over and end - box.pos <= 12:
                    box.data("Elemento cortado", end)
                    break
                at = self.d.find(_CLUSTER, box.pos + 1, end) if code == 0x18538067 else -1
                self.stray(box, at if at > 0 else end, f"ilegíveis dentro de {ELEMENTS[code][0]}", causes=["conteúdo corrompido ou sobrescrito", "tamanho errado no elemento anterior"])
                continue
            count += 1
            name = ELEMENTS.get(head[0], ("", ""))[0]
            at = box.pos
            shown = self.element(box, end, depth + 1)
            last.setdefault(name, shown)
            if head[0] == 0xBF and count == 1 and head[1] == 4:
                total = at + head[2] + 4
        if total:
            self.checksum(box, total, end)
        if code == 0x1F43B675:
            return f"{fmt.clock(self.cluster_time * self.scale / 1e9)} · {plural(count, 'elemento', 'elementos')}"
        if code == 0x4DBB:
            return last.get("Elemento", "")
        if code == 0x67C8:
            return f"{last.get('Nome', '')} = {last.get('Valor', '')}"
        if code == 0x61A7:
            return last.get("Nome do arquivo", "")
        if code == 0xBB:
            return last.get("Tempo", "")
        if code == 0xE0 and "Largura" in last:
            return f"{last['Largura']} × {last.get('Altura', '?')}"
        if code == 0xE1:
            return " · ".join(last[k] for k in ("Taxa de amostragem", "Canais") if k in last)
        return plural(count, "elemento", "elementos")

    def checksum(self, box: Box, pos: int, end: int) -> None:
        # Elemento cortado não tem como conferir; o corte já tem achado próprio.
        if self.over or end - pos > CRC_LIMIT:
            return
        stored = struct.unpack("<I", self.d[pos - 4 : pos])[0]
        if zlib.crc32(self.d[pos:end]) != stored:
            box.note("GEN_CHECKSUM", "high", "CRC-32 do elemento não confere", pos - 4, pos, ["conteúdo alterado depois da gravação", "erro de cópia"])

    def leaf(self, box: Box, code: int, kind: str, end: int) -> str:
        size = end - box.pos
        raw = self.d[box.pos : min(end, box.pos + 4096)]
        if kind == "v":
            return f"{size_text(size)}{', zerados' if box.spare() else ', com conteúdo'}"
        if kind in "ui":
            value = int.from_bytes(raw[:8], "big", signed=kind == "i")
            shown = self.number(code, value)
            category = "segment"
        elif kind == "f":
            value = struct.unpack(">f" if size == 4 else ">d", raw)[0] if size in (4, 8) else 0.0
            shown = fmt.num(round(value, 3))
            if code == 0x4489:
                self.duration = value
                shown = fmt.clock(value * self.scale / 1e9)
            elif code in (0xB5, 0x78B5):
                shown += " Hz"
                self.track["rate"] = value
            category = "segment"
        elif kind == "d":
            shown = moment(int.from_bytes(raw[:8], "big", signed=True) / 1e9, 2001)
            category = "segment"
        elif kind == "c":
            shown = raw[::-1].hex().upper()
            category = "crc"
        elif kind == "e":
            found = ELEMENTS.get(int.from_bytes(raw, "big"))
            shown = found[0] if found else raw.hex().upper()
            category = "codec"
        elif kind in "s8":
            shown = text_of(raw)
            category = "header"
            if code == 0x4282:
                self.kind = shown
                self.b.summary["format_label"] = "WebM" if shown == "webm" else "Matroska"
                self.b.update(self.root.id, label=self.b.summary["format_label"])
            elif code == 0x86:
                self.track["codec"] = shown
        else:
            shown = raw.hex(" ").upper() if size <= 16 else size_text(size)
            box.data("Dados", display=shown)
            return shown
        box.data("Valor", status="field", display=shown, category=category)
        return shown

    def number(self, code: int, value: int) -> str:
        if code == 0x2AD7B1:
            self.scale = value or 1_000_000
        elif code == 0xE7:
            self.cluster_time = value
            return f"{fmt.num(value)} · {fmt.clock(value * self.scale / 1e9)}"
        elif code == 0xD7:
            self.track["number"] = value
        elif code == 0x83:
            self.track["kind"] = value
            return f"{value} · {_KINDS.get(value, 'não catalogado')}"
        elif code == 0x23E383:
            self.track["step"] = value / 1e9
            return f"{fmt.num(value)} · {fmt.dec(1e9 / value, 3)} quadros/s" if value else "0"
        elif code == 0xB0:
            self.track["width"] = value
        elif code == 0xBA:
            self.track["height"] = value
        elif code == 0x9F:
            self.track["channels"] = value
        elif code == 0xB3:
            return fmt.clock(value * self.scale / 1e9)
        elif code == 0xF1:
            self.cues.append((value, self.root.w.b.nodes[-1]["ranges"][0][0]))
        elif code in (0x91, 0x92):
            return fmt.clock(value / 1e9)
        return fmt.num(value) if value < 1 << 53 else f"0x{value:X}"

    def close_track(self) -> str:
        t = self.track
        number = t.get("number", 0)
        self.tracks[number] = t
        parts = [f"{number}", _KINDS.get(t.get("kind"), "?"), t.get("codec", "")]
        if t.get("width"):
            parts.append(f"{t['width']} × {t.get('height')}")
        return " · ".join(x for x in parts if x)

    def block(self, parent: Box, code: int, start: int, head: int, stop: int) -> None:
        d = self.d
        body = start + head
        lead = d[body] if body < stop else 0
        width = 9 - lead.bit_length() if lead else 9
        if body + width + 3 > stop or width > 8:
            parent.data("Bloco ilegível", stop, "unknown")
            return
        track = int.from_bytes(d[body : body + width], "big") & ((1 << (7 * width)) - 1)
        relative = struct.unpack(">h", d[body + width : body + width + 2])[0]
        bits = d[body + width + 2]
        info = self.tracks.get(track, {})
        time = (self.cluster_time + relative) * self.scale / 1e9
        order = len(self.frames.setdefault(track, []))
        key = code == 0xA3 and bits & 0x80
        word = {1: "Quadro", 2: "Áudio", 17: "Legenda"}.get(info.get("kind"), "Bloco")
        same = sum(1 for t in self.tracks.values() if t.get("kind") == info.get("kind")) > 1
        shown = f"{fmt.clock(max(0, time))} · {size_text(stop - body - width - 3)}" + (" · quadro-chave" if key and info.get("kind") == 1 else "")
        self.frames[track].append(None)
        self.final = max(self.final, time)
        self.blocks += 1
        if not self.room():
            self.skip(parent, stop)
            return
        many = self.blocks > MAX_REGIONS
        before, self.quiet = self.quiet, self.quiet or many
        box = parent.box("block", f"{word} da faixa {track}, {order}" if same else f"{word} {order}", stop, "bin_block",
                         time=max(0.0, time), duration=info.get("step") or 0.0)
        target = box.id
        if self.detailed():
            box.tag("id", "Identificador", 1, lambda raw: raw.hex().upper())
            box.text("size", "Tamanho", head - 1, lambda _raw: size_text(stop - body), category="segment")
            box.text("track", "Faixa", width, lambda _raw: str(track), category="segment")
            box.num("time", "Tempo relativo ao grupo", "h", lambda v: f"{fmt.dec(v * self.scale / 1e6)} ms")
            box.num("flags", "Opções", "B", lambda v: f"0x{v:02X}" + (" · quadro-chave" if v & 0x80 and code == 0xA3 else "") + (" · agrupado" if v & 6 else "") + (" · invisível" if v & 8 else ""))
            target = box.data("Dados") or box.id
            box.close(shown)
        else:
            self.b.update(box.id, display=shown, status="opaque")
            self.paint(start, stop, "opaque")
        self.quiet = before
        if many:
            self.paint(start, stop, "opaque")
        if info.get("kind") == 1 or not any(t.get("kind") == 1 for t in self.tracks.values()):
            self.unit(body + width + 3, stop, max(0.0, time), info.get("step") or 0.0, target)

    def report(self) -> None:
        b = self.b
        wrong = [at for where, at in self.cues if self.segment + where not in self.clusters]
        if wrong and self.detail_from is None:
            b.finding("GEN_POINTER", "medium", f"{plural(len(wrong), 'entrada', 'entradas')} do índice não {'aponta' if len(wrong) == 1 else 'apontam'} para o começo de um grupo",
                      [[at, 1] for at in wrong[:200]], causes=["bytes inseridos ou removidos sem refazer o índice", "programa gerador com defeito"])
        # Sem duração declarada, o quadro vale o intervalo até o próximo.
        for current, following in zip(b.units, b.units[1:]):
            if not current["duration"] and following["time"] > current["time"]:
                current["duration"] = following["time"] - current["time"]
        declared = self.duration * self.scale / 1e9
        if declared and self.blocks and self.final < declared - max(1.0, declared * 0.02):
            b.finding("GEN_FIELD", "medium", f"O cabeçalho declara {fmt.clock(declared)}, e o último bloco começa em {fmt.clock(self.final)}", [[self.segment, 1]],
                      causes=["arquivo cortado", "blocos retirados sem corrigir o cabeçalho"])
        video = next((n for n, t in self.tracks.items() if t.get("kind") == 1), None)
        frames = len(self.frames.get(video, [])) if video is not None else self.blocks
        b.summary.update(frames=frames, unit_label="quadros" if video is not None else "blocos", duration_s=round(declared or self.final, 3))
        parts = []
        for t in self.tracks.values():
            size = f" {t['width']} × {t.get('height')}" if t.get("width") else ""
            parts.append((t.get("codec") or "?") + size)
        self.finish(" · ".join([*parts[:4], plural(frames, "quadro", "quadros") if video is not None else plural(frames, "bloco", "blocos"), fmt.clock(declared or self.final)]))
