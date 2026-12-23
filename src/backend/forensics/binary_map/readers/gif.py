"""Leitor de GIF: cabeçalho, tabelas de cores, extensões e imagens com tempo de exibição."""

from __future__ import annotations

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import Box, Walker, opened, plural, size_text, tag_of, text_of
from forensics.binary_map.source import ByteSource

_DISPOSAL = {0: "não especificado", 1: "manter", 2: "voltar ao fundo", 3: "voltar ao anterior"}


def read_gif(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Gif(data, src.size, builder).run()


class _Gif(Walker):
    def __init__(self, data, size, builder):
        super().__init__(data, size, builder, "GIF", "GIF89a")
        self.time = 0.0
        self.delay = 0.0
        self.images = 0
        self.loops: int | None = None

    def run(self) -> None:
        root = self.root
        head = root.box("header", "Cabeçalho", min(self.size, 6))
        head.tag("signature", "Assinatura", 3)
        version = head.tag("version", "Versão", 3)
        head.close(f"GIF{tag_of(version)}" if version else "cortado")
        screen = root.box("screen", "Tela lógica", min(self.size, 13))
        width = screen.num("width", "Largura", "H", lambda v: f"{v} px")
        height = screen.num("height", "Altura", "H", lambda v: f"{v} px")
        packed = screen.num("packed", "Opções", "B", self.packed) or 0
        screen.num("background", "Cor de fundo", "B")
        screen.num("aspect", "Proporção do pixel", "B", lambda v: "não informada" if not v else fmt.dec((v + 15) / 64))
        screen.close(f"{width} × {height}")
        self.palette(root, packed, "Tabela global de cores")
        closed = False
        while root.pos < self.size:
            sign = self.d[root.pos]
            if sign == 0x3B:
                root.tag("trailer", "Fim do GIF", 1, lambda _raw: "3B")
                closed = True
                break
            if sign == 0x2C:
                self.image(root)
            elif sign == 0x21 and root.pos + 2 <= self.size:
                self.extension(root)
            else:
                stop = next((p for p in self.starts(root.pos + 1)), self.size)
                self.stray(root, stop, "que não formam um bloco GIF", causes=["conteúdo corrompido ou sobrescrito"])
        if not closed:
            root.note("GEN_SIZE", "medium", "GIF sem a marca de fim", self.size - 1, self.size, ["arquivo cortado", "gravação interrompida"])
        self.tail("do GIF")
        length = f" · {fmt.clock(self.time)}" if self.time else ""
        self.b.summary.update(frames=self.images, unit_label="quadro", duration_s=round(self.time, 3))
        self.finish(f"{width} × {height} · {plural(self.images, 'imagem', 'imagens')}{length}")

    def starts(self, pos: int):
        """Próximos inícios plausíveis de bloco, para retomar depois de trecho ilegível."""
        for at in range(pos, min(self.size, pos + (1 << 20))):
            sign = self.d[at]
            if sign == 0x21 and self.d[at + 1 : at + 3] in (b"\xf9\x04", b"\xff\x0b"):
                yield at

    @staticmethod
    def packed(value: int) -> str:
        table = f"tabela de {2 << (value & 7)} cores" if value & 0x80 else "sem tabela de cores"
        return f"0x{value:02X} · {table}, {((value >> 4) & 7) + 1} bits por cor"

    def palette(self, box: Box, packed: int, label: str) -> None:
        if packed & 0x80:
            count = 2 << (packed & 7)
            box.data(label, box.pos + 3 * count, "field", display=f"{count} cores", category="metadata")

    def blocks(self, box: Box) -> tuple[list[tuple[int, int]], int]:
        """Subblocos a partir de `box.pos`: trechos de dados e posição depois do terminador."""
        parts = []
        pos = box.pos
        while pos < self.size:
            size = self.d[pos]
            if not size:
                return parts, pos + 1
            parts.append((pos + 1, min(self.size, pos + 1 + size)))
            pos += 1 + size
        box.cut = True
        return parts, self.size

    def body(self, box: Box, label: str, readable: bool = False, **kw) -> bytes:
        parts, end = self.blocks(box)
        raw = b"".join(self.d[a:b] for a, b in parts[:4096]) if readable else b""
        shown = text_of(raw) if readable else f"{size_text(sum(b - a for a, b in parts))} em {plural(len(parts), 'subbloco', 'subblocos')}"
        box.end = end
        if parts:
            box.data(label, end - 1 if not box.cut else end, "field" if readable else "opaque", display=shown, **kw)
        if not box.cut:
            box.tag("end", "Terminador", 1, lambda _raw: "00")
        return raw

    def extension(self, root: Box) -> None:
        kind = self.d[root.pos + 1]
        title = {0xF9: "Controle de exibição", 0xFE: "Comentário", 0xFF: "Aplicação", 0x01: "Texto"}.get(kind, "Extensão")
        start = root.pos
        box = Box(self, self.add(root.id, "extension", title, "bin_chunk", start, self.size, category="page"), start, self.size)
        box.tag("mark", "Introdutor", 1, lambda _raw: "21")
        box.tag("kind", "Tipo", 1, lambda raw: raw.hex().upper())
        shown = ""
        if kind == 0xF9:
            box.num("size", "Tamanho", "B", size_text)
            box.num("packed", "Opções", "B", lambda v: f"0x{v:02X} · descarte: {_DISPOSAL.get((v >> 2) & 7, 'reservado')}"
                    + (", com transparência" if v & 1 else ""))
            delay = box.num("delay", "Tempo de exibição", "H", lambda v: f"{fmt.dec(v / 100)} s")
            box.num("transparent", "Cor transparente", "B")
            box.tag("end", "Terminador", 1, lambda raw: raw.hex().upper())
            box.end = box.pos
            self.delay = (delay or 0) / 100
            shown = f"{fmt.dec(self.delay)} s"
        elif kind == 0xFF:
            box.num("size", "Tamanho", "B", size_text)
            name = box.text("application", "Identificação", 11)
            shown = text_of(name or b"")
            raw = self.body(box, "Dados", readable=name in (b"NETSCAPE2.0", b"ANIMEXTS1.0", b"XMP DataXMP"))
            if name in (b"NETSCAPE2.0", b"ANIMEXTS1.0") and len(raw) >= 3 and raw[0] == 1:
                self.loops = int.from_bytes(raw[1:3], "little")
                shown += " · repete sem fim" if not self.loops else f" · repete {plural(self.loops, 'vez', 'vezes')}"
                self.b.update(box.id, help="Define quantas vezes a animação repete.")
        else:
            raw = self.body(box, "Texto" if kind == 0xFE else "Dados", readable=kind == 0xFE)
            shown = text_of(raw) if kind == 0xFE else ""
        box.close(shown or size_text(box.end - start))
        root.kids.append((start, box.end))
        root.pos = box.end

    def image(self, root: Box) -> None:
        start = root.pos
        box = Box(self, self.add(root.id, "image", f"Imagem {self.images}", "bin_block", start, self.size, category="page"), start, self.size)
        box.tag("mark", "Separador", 1, lambda _raw: "2C")
        box.num("left", "Esquerda", "H", lambda v: f"{v} px")
        box.num("top", "Topo", "H", lambda v: f"{v} px")
        width = box.num("width", "Largura", "H", lambda v: f"{v} px")
        height = box.num("height", "Altura", "H", lambda v: f"{v} px")
        packed = box.num("packed", "Opções", "B", lambda v: f"0x{v:02X}" + (" · tabela própria" if v & 0x80 else "") + (" · entrelaçada" if v & 0x40 else "")) or 0
        self.palette(box, packed, "Tabela local de cores")
        box.num("lzw", "Bits iniciais do LZW", "B")
        body = box.pos
        self.body(box, "Pixels comprimidos")
        box.close(f"{width} × {height} · {fmt.clock(self.time)}", time=self.time, duration=self.delay)
        self.unit(body, box.end, self.time, self.delay, box.id)
        if box.cut:
            box.note("GEN_SIZE", "medium", f"Imagem {self.images} acaba antes do terminador", causes=["arquivo cortado"])
        self.time += self.delay
        self.delay = 0.0
        self.images += 1
        root.kids.append((start, box.end))
        root.pos = box.end
