"""Leitor de ASF: WMA e WMV. Objetos do cabeçalho, pacotes de dados e índice."""

from __future__ import annotations

import struct
import uuid

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import MAX_REGIONS, Box, Walker, moment, opened, plural, size_text, tag_of, text_of
from forensics.binary_map.readers.riff import FORMATS
from forensics.binary_map.source import ByteSource

GUIDS = {
    "75B22630-668E-11CF-A6D9-00AA0062CE6C": ("Cabeçalho", "header"), "75B22636-668E-11CF-A6D9-00AA0062CE6C": ("Dados", "data"),
    "33000890-E5B1-11CF-89F4-00A0C90349CB": ("Índice simples", "index"), "D6E229D3-35DA-11D1-9034-00A0C90349BE": ("Índice", ""), "FEB103F8-12AD-4C64-840F-2A1D2F7AD48C": ("Índice de mídia", ""),
    "8CABDCA1-A947-11CF-8EE4-00C00C205365": ("Propriedades do arquivo", "file"), "B7DC0791-A9B7-11CF-8EE6-00C00C205365": ("Propriedades do fluxo", "stream"),
    "5FBF03B5-A92E-11CF-8EE3-00C00C205365": ("Extensão do cabeçalho", "extension"), "86D15240-311D-11D0-A3A4-00A0C90348F6": ("Lista de codecs", "codecs"),
    "75B22633-668E-11CF-A6D9-00AA0062CE6C": ("Descrição do conteúdo", "content"), "D2D0A440-E307-11D2-97F0-00A0C95EA850": ("Descrição estendida", "extended"),
    "7BF875CE-468D-11D1-8D82-006097C9A2B2": ("Taxas dos fluxos", "rates"), "1806D474-CADF-4509-A4BA-9AABCB96AAE8": ("Reserva", "spare"),
    "14E6A5CB-C672-4332-8399-A96952065B5A": ("Propriedades estendidas do fluxo", ""), "C5F8CBEA-5BAF-4877-8467-AA8C44FA4CCA": ("Metadados", ""),
    "44231C94-9498-49D1-A141-1D134E457054": ("Biblioteca de metadados", ""), "7C4346A9-EFE0-4BFC-B229-393EDE415C85": ("Lista de idiomas", ""),
    "D4FED15B-88D3-454F-81F0-ED5C45999E24": ("Prioridade dos fluxos", ""), "A08649CF-4775-4670-8A16-6E35357566CD": ("Exclusão mútua", ""),
    "26F18B5D-4584-47EC-9F5F-0E651F0452C9": ("Compatibilidade", ""), "298AE614-2622-4C17-B935-DAE07EE9289C": ("Proteção estendida", ""), "2211B3FB-BD23-11D2-B4B7-00A0C955FC6E": ("Proteção (DRM)", ""),
    "F487CD01-A951-11CF-8EE6-00C00C205365": ("Marcadores", ""), "1EFB1A30-0B62-11D0-A39B-00A0C90348F6": ("Comandos", ""),
}
MEDIA = {"F8699E40-5B4D-11CF-A8FD-00805F5C442B": "áudio", "BC19EFC0-5B4D-11CF-A8FD-00805F5C442B": "vídeo", "59DACFC0-59E6-11D0-A3AC-00A0C90348F6": "comando", "B61BE100-5B4E-11CF-A8FD-00805F5C442B": "JFIF"}
_CONTENT = ("Título", "Autor", "Direitos autorais", "Descrição", "Classificação")
MAGIC = uuid.UUID("75B22630-668E-11CF-A6D9-00AA0062CE6C").bytes_le


def guid(raw: bytes) -> str:
    return str(uuid.UUID(bytes_le=raw)).upper()


def filetime(value: int) -> str:
    return moment(value / 1e7, 1601) if value else "não informada"


def ticks(value: int) -> str:
    return fmt.clock(value / 1e7)


def utf16(raw: bytes) -> str:
    return text_of(raw, "utf-16-le")


def read_asf(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Asf(data, src.size, builder, "ASF", "ASF 1.2").run()


class _Asf(Walker):
    def run(self) -> None:
        self.file: dict = {}
        self.media: list[str] = []
        self.packets = 0
        self.data_packets: int | None = None
        root = self.root
        while root.pos + 24 <= self.size and self.valid(root.pos, self.size):
            self.object(root, self.size, 0)
        self.tail("do ASF")
        self.report()

    def valid(self, pos: int, end: int) -> bool:
        """Objeto conhecido, ou desconhecido cujo tamanho cabe."""
        if pos + 24 > end:
            return False
        size = struct.unpack("<Q", self.d[pos + 16 : pos + 24])[0]
        return size >= 24 and (guid(self.d[pos : pos + 16]) in GUIDS or size <= end - pos)

    def object(self, parent: Box, end: int, depth: int) -> None:
        start = parent.pos
        code = guid(self.d[start : start + 16])
        size = struct.unpack("<Q", self.d[start + 16 : start + 24])[0]
        label, kind = GUIDS.get(code, ("Objeto não catalogado", ""))
        stop = start + size
        short = stop > end
        stop = min(stop, end)
        box = parent.box("object", label, stop, "bin_list" if kind in ("header", "extension", "data") else "bin_chunk")
        box.tag("guid", "Identificador", 16, guid)
        box.num("size", "Tamanho", "Q", size_text)
        reader = getattr(self, f"on_{kind}", None) if kind else None
        with self.inside(short):
            shown = reader(box, stop, depth) if reader else ""
        box.data("Dados")
        box.close(shown or size_text(size))
        if short and not self.over:
            box.note("GEN_SIZE", "medium", f"{label} passa do fim: faltam {size_text(start + size - end)}", start, start + 24,
                     ["arquivo cortado", "gravação interrompida", "tamanho alterado"])

    def many(self, box: Box, end: int, depth: int) -> None:
        while depth < 6 and self.valid(box.pos, end):
            self.object(box, end, depth + 1)

    def on_header(self, box: Box, end: int, depth: int) -> str:
        count = box.num("count", "Objetos", "I")
        box.num("reserved1", "Reservado", "B")
        box.num("reserved2", "Reservado", "B")
        self.many(box, end, depth)
        return plural(count or 0, "objeto", "objetos")

    def on_extension(self, box: Box, end: int, depth: int) -> str:
        box.tag("reserved", "Reservado", 16, guid)
        box.num("reserved2", "Reservado", "H")
        size = box.num("inner", "Tamanho dos dados", "I", size_text) or 0
        self.many(box, min(end, box.pos + size), depth)
        return size_text(size)

    def on_file(self, box: Box, _end: int, _depth: int) -> str:
        f = self.file
        box.tag("id", "Identificador do arquivo", 16, guid)
        f["at"] = box.pos
        f["size"] = box.num("bytes", "Tamanho do arquivo", "Q", size_text)
        f["created"] = box.num("created", "Data de criação", "Q", filetime)
        f["packets_at"] = box.pos
        f["packets"] = box.num("packets", "Pacotes de dados", "Q")
        f["play"] = box.num("play", "Duração com pré-carga", "Q", ticks) or 0
        box.num("send", "Duração de envio", "Q", ticks)
        f["preroll"] = box.num("preroll", "Pré-carga", "Q", lambda v: f"{fmt.num(v)} ms") or 0
        f["flags"] = box.num("flags", "Opções", "I", lambda v: f"0x{v:X}" + (" · transmissão ao vivo" if v & 1 else "") + (" · permite busca" if v & 2 else "")) or 0
        f["packet"] = box.num("least", "Menor pacote", "I", size_text) or 0
        f["most"] = box.num("most", "Maior pacote", "I", size_text) or 0
        box.num("rate", "Taxa máxima", "I", lambda v: f"{fmt.num(v)} bit/s")
        return f"{fmt.clock(self.length())} · {filetime(f['created'] or 0)}"

    def length(self) -> float:
        return max(0.0, self.file.get("play", 0) / 1e7 - self.file.get("preroll", 0) / 1e3)

    def on_stream(self, box: Box, end: int, _depth: int) -> str:
        kind = MEDIA.get(guid(self.d[box.pos : box.pos + 16]), "outro")
        box.tag("kind", "Tipo", 16, lambda raw: f"{kind} · {guid(raw)}")
        box.tag("correction", "Correção de erros", 16, guid)
        box.num("offset", "Deslocamento de tempo", "Q", ticks)
        size = box.num("specific", "Tamanho dos dados do tipo", "I", size_text) or 0
        box.num("error", "Tamanho da correção", "I", size_text)
        number = box.num("number", "Número do fluxo", "H", lambda v: f"{v & 127}{' · cifrado' if v & 0x8000 else ''}") or 0
        box.num("reserved", "Reservado", "I")
        stop = min(end, box.pos + size)
        shown = kind
        if kind == "áudio" and size >= 16:
            tag = box.num("tag", "Formato", "H", lambda v: f"{v} · {FORMATS.get(v, 'não catalogado')}")
            channels = box.num("channels", "Canais", "H")
            rate = box.num("rate", "Taxa de amostragem", "I", lambda v: f"{fmt.num(v)} Hz")
            speed = box.num("speed", "Bytes por segundo", "I")
            box.num("align", "Bytes por bloco", "H")
            box.num("bits", "Bits por amostra", "H")
            self.b.summary.update(channels=channels, input_rate=rate)
            shown = f"{FORMATS.get(tag, f'formato {tag}')} · {fmt.num(rate or 0)} Hz · {plural(channels or 0, 'canal', 'canais')} · {fmt.num((speed or 0) * 8 // 1000)} kbit/s"
        elif kind == "vídeo" and size >= 51:
            width = box.num("width", "Largura", "I", lambda v: f"{v} px")
            height = box.num("height", "Altura", "I", lambda v: f"{v} px")
            box.num("reserved3", "Reservado", "B")
            box.num("format", "Tamanho do formato", "H", size_text)
            for key, label, code in (("head", "Tamanho do cabeçalho", "I"), ("w", "Largura da imagem", "i"), ("h", "Altura da imagem", "i"), ("planes", "Planos", "H"), ("bits", "Bits por pixel", "H")):
                box.num(key, label, code)
            codec = box.tag("codec", "Codec")
            shown = f"{tag_of(codec or b'????')} · {width} × {height}"
        box.data("Dados do tipo", stop)
        box.data("Correção de erros")
        self.media.append(shown)
        return f"fluxo {number & 127} · {shown}"

    def on_content(self, box: Box, _end: int, _depth: int) -> str:
        sizes = [box.num("size", f"Tamanho de {name}", "H", size_text) or 0 for name in _CONTENT]
        found = [utf16(box.text("text", name, size, utf16) or b"") for name, size in zip(_CONTENT, sizes)]
        return " · ".join(x for x in found if x)

    def on_extended(self, box: Box, _end: int, _depth: int) -> str:
        count = box.num("count", "Quantidade", "H") or 0
        for _ in range(min(count, 5000)):
            if box.pos + 6 > box.end:
                break
            raw = self.d[box.pos : box.end]
            length = struct.unpack_from("<H", raw)[0]
            if 6 + length > len(raw):
                break
            name = utf16(raw[2 : 2 + length])
            kind, size = struct.unpack_from("<HH", raw, 2 + length)
            body = raw[6 + length : 6 + length + size]
            if len(body) < size:
                break
            box.text("field", name or "Campo", 6 + length + size, lambda _raw, k=kind, v=body: self.typed(k, v))
        return plural(count, "campo", "campos")

    @staticmethod
    def typed(kind: int, raw: bytes) -> str:
        if kind == 0:
            return utf16(raw)
        if kind == 2:
            return "sim" if any(raw) else "não"
        if kind in (3, 4, 5):
            return fmt.num(int.from_bytes(raw, "little"))
        return size_text(len(raw))

    def on_codecs(self, box: Box, _end: int, _depth: int) -> str:
        box.tag("reserved", "Reservado", 16, guid)
        count = box.num("count", "Quantidade", "I") or 0
        names = []
        for i in range(min(count, 100)):
            box.num("kind", f"Tipo do codec {i}", "H", lambda v: {1: "1 · vídeo", 2: "2 · áudio"}.get(v, str(v)))
            size = box.num("size", "Letras do nome", "H") or 0
            names.append(utf16(box.text("name", "Nome", size * 2, utf16) or b""))
            size = box.num("size", "Letras da descrição", "H") or 0
            box.text("about", "Descrição", size * 2, utf16)
            size = box.num("size", "Tamanho das informações", "H", size_text) or 0
            box.text("info", "Informações", size, lambda raw: raw.hex(" ").upper()[:60], category="codec")
        return " · ".join(x for x in names if x)

    def on_rates(self, box: Box, _end: int, _depth: int) -> str:
        count = box.num("count", "Quantidade", "H") or 0
        for _ in range(min(count, 127)):
            number = box.num("stream", "Fluxo", "H", lambda v: str(v & 127))
            box.num("rate", f"Taxa do fluxo {(number or 0) & 127}", "I", lambda v: f"{fmt.num(v)} bit/s")
        return plural(count, "fluxo", "fluxos")

    def on_spare(self, box: Box, _end: int, _depth: int) -> str:
        return "zerada" if box.spare() else "com conteúdo"

    def on_index(self, box: Box, _end: int, _depth: int) -> str:
        box.tag("id", "Identificador do arquivo", 16, guid)
        box.num("step", "Intervalo", "Q", ticks)
        box.num("most", "Maior quantidade de pacotes", "I")
        count = box.num("count", "Entradas", "I") or 0
        box.data("Entradas", status="field", display=plural(count, "entrada", "entradas"), category="crc")
        return plural(count, "entrada", "entradas")

    def on_data(self, box: Box, end: int, _depth: int) -> str:
        box.tag("id", "Identificador do arquivo", 16, guid)
        self.data_packets = box.num("packets", "Pacotes", "Q")
        box.num("reserved", "Reservado", "H")
        size = self.file.get("packet") or 0
        if not size or size != self.file.get("most"):
            box.data("Pacotes de tamanho variável", end)
            return plural(self.data_packets or 0, "pacote", "pacotes")
        total = (end - box.pos) // size
        many = total > MAX_REGIONS
        for i in range(total):
            start = box.pos
            if not self.room():
                self.skip(box, start + (total - i) * size)
                self.packets += total - i
                break
            before, self.quiet = self.quiet, self.quiet or many
            self.packet(box, start, start + size)
            self.quiet = before
            if many:
                self.paint(start, start + size, "opaque")
            self.packets += 1
        if box.pos < end:
            box.note("GEN_SIZE", "medium", f"Último pacote cortado: tem {size_text(end - box.pos)} de {size_text(size)}", box.pos, end, ["arquivo cortado", "gravação interrompida"])
            box.data("Pacote cortado", end)
        return plural(self.packets, "pacote", "pacotes")

    def packet(self, parent: Box, start: int, end: int) -> None:
        """Cabeçalho do pacote: correção de erros, tamanhos, instante de envio e duração."""
        d = self.d
        pos = start
        lead = d[pos]
        correction = 1 + (lead & 15) if lead & 0x80 else 0
        pos += correction
        kinds = d[pos]
        width = [0, 1, 2, 4]
        sizes = [width[(kinds >> shift) & 3] for shift in (5, 1, 3)]
        at = pos + 2 + sum(sizes)
        send, length = struct.unpack("<IH", d[at : at + 6]) if at + 6 <= end else (0, 0)
        time = max(0.0, send / 1000)
        node = parent.box("packet", f"Pacote {self.packets}", end, "bin_block", time=time, duration=length / 1000)
        shown = f"{fmt.clock(time)} · {size_text(end - start)}"
        if self.detailed():
            if correction:
                node.text("correction", "Correção de erros", correction, lambda raw: raw.hex(" ").upper(), category="crc")
            node.num("kinds", "Tipos de tamanho", "B", lambda v: f"0x{v:02X}{' · várias cargas' if v & 1 else ''}")
            node.num("props", "Tipos de campo", "B", lambda v: f"0x{v:02X}")
            for name, size in zip(("Tamanho do pacote", "Sequência", "Tamanho do preenchimento"), sizes):
                if size:
                    node.num("size", name, {1: "B", 2: "H", 4: "I"}[size])
            node.num("send", "Instante de envio", "I", lambda v: f"{fmt.num(v)} ms")
            node.num("length", "Duração", "H", lambda v: f"{fmt.num(v)} ms")
            if kinds & 1:
                node.num("payloads", "Cargas", "B", lambda v: str(v & 63))
            node.data("Cargas")
            node.close(shown)
        else:
            self.b.update(node.id, display=shown, status="opaque")
            self.paint(start, end, "opaque")
        self.unit(start, end, time, length / 1000, node.id, "pacote")

    def report(self) -> None:
        b, f, root = self.b, self.file, self.root
        live = f.get("flags", 0) & 1
        if f.get("size") and not live and f["size"] != self.size:
            root.note("GEN_SIZE", "medium", f"O cabeçalho declara um arquivo de {size_text(f['size'])}, e ele tem {fmt.num(self.size)}", f["at"], f["at"] + 8,
                      ["arquivo cortado", "dados anexados", "edição sem corrigir o cabeçalho"])
        if f.get("packets") and not live and self.packets and f["packets"] != self.packets:
            root.note("GEN_FIELD", "medium", f"O cabeçalho declara {plural(f['packets'], 'pacote', 'pacotes')}, e o arquivo contém {fmt.num(self.packets)}", f["packets_at"], f["packets_at"] + 8,
                      ["arquivo cortado", "pacotes retirados ou acrescentados"])
        if not f:
            root.note("GEN_SIZE", "medium", "ASF sem as propriedades do arquivo", 0, min(24, self.size), ["arquivo cortado"])
        video = any("×" in text for text in self.media)
        label = "WMV" if video else "WMA" if self.media else "ASF"
        b.summary.update(format_label=label, frames=self.packets, unit_label="pacotes", duration_s=round(self.length(), 3))
        b.update(root.id, label=label)
        self.finish(" · ".join([*self.media[:3], fmt.clock(self.length())]))
