"""Leitores de PNG e BMP, campo a campo."""

from __future__ import annotations

import struct
import zlib

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import Box, Walker, opened, plural, size_text, tag_of, text_of
from forensics.binary_map.source import ByteSource

CRC_LIMIT = 256 * 1024 * 1024
_COLOR = {0: "tons de cinza", 2: "RGB", 3: "paleta", 4: "tons de cinza com transparência", 6: "RGB com transparência"}
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_INTENT = {0: "perceptual", 1: "colorimétrica relativa", 2: "saturação", 3: "colorimétrica absoluta"}
_DISPOSE = {0: "manter", 1: "limpar", 2: "voltar ao anterior"}


def read_png(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Png(data, src.size, builder, "PNG", "W3C PNG, 3ª edição", ">").run()


class _Png(Walker):
    def run(self) -> None:
        root = self.root
        root.tag("signature", "Assinatura", 8, lambda raw: raw.hex(" ").upper())
        self.shown, self.frames, self.checked, self.pixels = "", 0, True, 0
        ended = False
        while root.pos + 12 <= self.size:
            start = root.pos
            size = struct.unpack(">I", self.d[start : start + 4])[0]
            name = tag_of(self.d[start + 4 : start + 8])
            stop = start + 12 + size
            if stop > self.size:
                box = root.box(name, name, self.size, "chunk")
                box.num("size", "Tamanho", "I", size_text)
                box.tag("kind", "Tipo")
                box.data("Dados")
                box.close("cortado")
                box.note("GEN_SIZE", "high", f"Bloco {name} passa do fim: faltam {size_text(stop - self.size)}", causes=["arquivo cortado", "tamanho alterado"])
                self.finish(self.shown or "cortado")
                return
            if not self.room():
                self.skip(root, stop)
                continue
            box = root.box(name, name, stop, "chunk")
            box.num("size", "Tamanho", "I", size_text)
            box.tag("kind", "Tipo")
            inner = Box(self, box.id, box.pos, stop - 4)
            reader = getattr(self, f"_{name}", None) if name in _KNOWN else None
            shown = reader(inner) if reader and self.detailed() else ""
            inner.data("Dados")
            box.kids += inner.kids
            box.pos = stop - 4
            good = self.check(start + 4, stop - 4)
            box.num("crc", "CRC", "I", lambda v, g=good: f"{v:08X}{'' if g is None else ' · confere' if g else ' · não confere'}", category="crc",
                    status="invalid" if good is False else "field")
            if good is False:
                self.b.finding("GEN_CHECKSUM", "high", f"CRC do bloco {name} não confere", [[stop - 4, 4]], node_id=self.b.nodes[-1]["id"],
                               causes=["conteúdo alterado depois da gravação", "erro de cópia"])
            box.close(shown or size_text(size))
            if name == "IDAT":
                self.pixels += size
            if name == "IEND":
                ended = True
                break
        if not ended:
            root.note("GEN_SIZE", "medium", "PNG sem o bloco IEND", self.size - 1, self.size, ["arquivo cortado", "gravação interrompida"])
            root.data("Bloco cortado")
        if not self.checked:
            self.b.summary["crc_checked"] = False
        self.tail("do PNG")
        self.finish(self.shown or "sem IHDR")

    def check(self, start: int, stop: int) -> bool | None:
        if stop - start > CRC_LIMIT:
            self.checked = False
            return None
        return zlib.crc32(self.d[start:stop]) == struct.unpack(">I", self.d[stop : stop + 4])[0]

    def _IHDR(self, b: Box) -> str:
        width, height = b.num("width", "Largura", "I", lambda v: f"{v} px"), b.num("height", "Altura", "I", lambda v: f"{v} px")
        depth = b.num("depth", "Bits por canal", "B")
        color = b.num("color", "Tipo de cor", "B", lambda v: f"{v} · {_COLOR.get(v, 'inválido')}")
        b.num("compression", "Compressão", "B", lambda v: "0 · Deflate" if not v else f"{v} · fora da norma")
        b.num("filter", "Filtro", "B", lambda v: "0 · por linha" if not v else f"{v} · fora da norma")
        b.num("interlace", "Entrelaçamento", "B", lambda v: {0: "não", 1: "Adam7"}.get(v, f"{v} · fora da norma"))
        self.shown = f"{width} × {height} · {_COLOR.get(color, 'cor inválida')}, {(depth or 0) * _CHANNELS.get(color, 0)} bits por pixel"
        return self.shown

    def _PLTE(self, b: Box) -> str:
        count = (b.end - b.pos) // 3
        b.data("Cores", b.pos + count * 3, "field", display=plural(count, "cor", "cores"), category="metadata")
        return plural(count, "cor", "cores")

    def _gAMA(self, b: Box) -> str:
        v = b.num("gamma", "Gama", "I", lambda v: fmt.dec(v / 100000, 5))
        return fmt.dec((v or 0) / 100000, 5)

    def _sRGB(self, b: Box) -> str:
        v = b.num("intent", "Intenção de renderização", "B", lambda v: f"{v} · {_INTENT.get(v, 'fora da norma')}")
        return _INTENT.get(v, "")

    def _cHRM(self, b: Box) -> str:
        for key in ("Branco x", "Branco y", "Vermelho x", "Vermelho y", "Verde x", "Verde y", "Azul x", "Azul y"):
            b.num("point", key, "I", lambda v: fmt.dec(v / 100000, 5))
        return ""

    def _pHYs(self, b: Box) -> str:
        x, y = b.num("x", "Pixels por unidade na horizontal", "I"), b.num("y", "Pixels por unidade na vertical", "I")
        unit = b.num("unit", "Unidade", "B", lambda v: {0: "0 · só proporção", 1: "1 · metro"}.get(v, str(v)))
        return f"{round((x or 0) * 0.0254)} × {round((y or 0) * 0.0254)} ppp" if unit == 1 else f"proporção {x}:{y}"

    def _tIME(self, b: Box) -> str:
        parts = [b.num(k, label, code) for k, label, code in (("year", "Ano", "H"), ("month", "Mês", "B"), ("day", "Dia", "B"), ("hour", "Hora", "B"), ("minute", "Minuto", "B"), ("second", "Segundo", "B"))]
        if None in parts:
            return ""
        year, month, day, hour, minute, second = parts
        return f"{day:02d}/{month:02d}/{year} {hour:02d}:{minute:02d}:{second:02d} UTC"

    def _key(self, b: Box) -> str:
        end = self.d.find(b"\0", b.pos, min(b.end, b.pos + 80))
        raw = b.text("keyword", "Chave", (end if end >= 0 else b.end) - b.pos + (end >= 0), lambda r: text_of(r, "latin-1"), category="metadata") or b""
        return text_of(raw, "latin-1")

    def _tEXt(self, b: Box) -> str:
        key = self._key(b)
        raw = b.text("text", "Texto", b.end - b.pos, lambda r: text_of(r, "latin-1"), category="metadata") or b""
        return f"{key}: {text_of(raw, 'latin-1')}"

    def _zTXt(self, b: Box) -> str:
        key = self._key(b)
        b.num("method", "Compressão", "B", lambda v: "0 · Deflate" if not v else str(v))
        return f"{key}: {self._inflated(b, 'latin-1')}"

    def _iTXt(self, b: Box) -> str:
        key = self._key(b)
        packed = b.num("packed", "Texto comprimido", "B", lambda v: "sim" if v else "não")
        b.num("method", "Compressão", "B", lambda v: "0 · Deflate" if not v else str(v))
        for name, label in (("language", "Idioma"), ("translated", "Chave traduzida")):
            end = self.d.find(b"\0", b.pos, b.end)
            if end < 0:
                return key
            b.text(name, label, end + 1 - b.pos, lambda r: text_of(r) or "não informado", category="metadata")
        if packed:
            return f"{key}: {self._inflated(b, 'utf-8')}"
        raw = b.text("text", "Texto", b.end - b.pos, text_of, category="metadata") or b""
        return f"{key}: {text_of(raw)}"

    def _inflated(self, b: Box, encoding: str) -> str:
        raw = self.d[b.pos : min(b.end, b.pos + 65536)]
        try:
            text = text_of(zlib.decompressobj().decompress(raw, 65536), encoding)
        except zlib.error:
            text = "não foi possível descomprimir"
        b.data("Texto comprimido", None, "field", display=text, category="metadata")
        return text

    def _iCCP(self, b: Box) -> str:
        name = self._key(b)
        b.num("method", "Compressão", "B", lambda v: "0 · Deflate" if not v else str(v))
        b.data("Perfil comprimido")
        return name

    def _eXIf(self, b: Box) -> str:
        b.data("Exif", None, "opaque", category="metadata")
        return "Exif"

    def _caBX(self, b: Box) -> str:
        b.data("Manifesto C2PA", None, "opaque", category="metadata")
        return "Manifesto C2PA"

    def _acTL(self, b: Box) -> str:
        frames = b.num("frames", "Quadros", "I")
        loops = b.num("loops", "Repetições", "I", lambda v: str(v) if v else "sem fim")
        return f"{plural(frames or 0, 'quadro', 'quadros')} · {'repete sem fim' if not loops else plural(loops, 'repetição', 'repetições')}"

    def _fcTL(self, b: Box) -> str:
        b.num("sequence", "Número de sequência", "I")
        width, height = b.num("width", "Largura", "I", lambda v: f"{v} px"), b.num("height", "Altura", "I", lambda v: f"{v} px")
        b.num("x", "Esquerda", "I", lambda v: f"{v} px")
        b.num("y", "Topo", "I", lambda v: f"{v} px")
        top, bottom = b.num("delay", "Tempo, numerador", "H"), b.num("divisor", "Tempo, denominador", "H", lambda v: str(v) if v else "0 · vale 100")
        b.num("dispose", "Descarte", "B", lambda v: f"{v} · {_DISPOSE.get(v, 'fora da norma')}")
        b.num("blend", "Mistura", "B", lambda v: {0: "0 · substitui", 1: "1 · sobrepõe"}.get(v, str(v)))
        return f"{width} × {height} · {fmt.dec((top or 0) / (bottom or 100))} s"

    def _IDAT(self, b: Box) -> str:
        b.data("Pixels comprimidos")
        return ""


_KNOWN = {n[1:] for n in vars(_Png) if n.startswith("_") and len(n) == 5 and n[1:].isalpha()}

_BMP_CODEC = {0: "sem compressão", 1: "RLE de 8 bits", 2: "RLE de 4 bits", 3: "máscaras de cor", 4: "JPEG", 5: "PNG", 6: "máscaras de cor e transparência"}
_BMP_HEAD = {12: "BITMAPCOREHEADER", 40: "BITMAPINFOHEADER", 52: "BITMAPV2INFOHEADER", 56: "BITMAPV3INFOHEADER", 64: "OS/2 2.x", 108: "BITMAPV4HEADER", 124: "BITMAPV5HEADER"}


def read_bmp(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Bmp(data, src.size, builder, "BMP", "Microsoft, BITMAPFILEHEADER").run()


class _Bmp(Walker):
    def run(self) -> None:
        root = self.root
        head = root.box("file_header", "Cabeçalho do arquivo", min(14, self.size), "struct")
        head.tag("signature", "Assinatura", 2)
        declared = head.num("size", "Tamanho do arquivo", "I", size_text)
        head.num("reserved1", "Reservado 1", "H")
        head.num("reserved2", "Reservado 2", "H")
        pixels = head.num("pixels", "Posição dos pixels", "I", lambda v: f"{fmt.num(v)} (0x{v:X})")
        head.close("BMP")
        if pixels is None or root.pos + 4 > self.size:
            root.note("GEN_SIZE", "high", "BMP menor que o cabeçalho", 0, self.size, ["arquivo cortado"])
            root.data("Dados")
            self.finish("cortado")
            return
        size = struct.unpack("<I", self.d[14:18])[0]
        info = root.box("dib", "Cabeçalho da imagem", min(self.size, 14 + max(size, 4)), "struct")
        info.num("size", "Tamanho do cabeçalho", "I", lambda v: f"{v} bytes · {_BMP_HEAD.get(v, 'tipo desconhecido')}")
        old = size == 12
        width = info.num("width", "Largura", "H" if old else "i", lambda v: f"{v} px")
        height = info.num("height", "Altura", "H" if old else "i", lambda v: f"{abs(v)} px, {'de cima para baixo' if v < 0 else 'de baixo para cima'}")
        info.num("planes", "Planos", "H")
        depth = info.num("bits", "Bits por pixel", "H")
        codec, used = 0, 0
        if not old:
            codec = info.num("codec", "Compressão", "I", lambda v: f"{v} · {_BMP_CODEC.get(v, 'desconhecida')}")
            info.num("image", "Tamanho da imagem", "I", lambda v: size_text(v) if v else "não informado")
            info.num("x", "Pixels por metro na horizontal", "i")
            info.num("y", "Pixels por metro na vertical", "i")
            used = info.num("colors", "Cores usadas", "I", lambda v: fmt.num(v) if v else "todas")
            info.num("important", "Cores importantes", "I", lambda v: fmt.num(v) if v else "todas")
        if size >= 52:
            for key in ("vermelho", "verde", "azul") + (("transparência",) if size >= 56 else ()):
                info.num("mask", f"Máscara de {key}", "I", lambda v: f"{v:08X}")
        if size >= 108:
            info.tag("space", "Espaço de cor", 4, lambda raw: raw[::-1].decode("latin-1").strip() if raw.strip(b"\0") else "calibrado")
            info.data("Pontos de cor e gama", info.pos + 48, "field", category="metadata")
        if size >= 124:
            info.num("intent", "Intenção de renderização", "I")
            info.num("profile", "Posição do perfil de cor", "I")
            info.num("profile_size", "Tamanho do perfil de cor", "I", size_text)
            info.num("reserved", "Reservado", "I")
        info.data("Demais campos")
        shown = f"{width} × {abs(height or 0)} · {depth} bits" + (f" · {_BMP_CODEC.get(codec, 'desconhecida')}" if codec else "")
        info.close(shown)
        if size == 40 and codec in (3, 6):
            for key in ("vermelho", "verde", "azul", "transparência")[: 3 + (codec == 6)]:
                root.num("mask", f"Máscara de {key}", "I", lambda v: f"{v:08X}")
        colors = (used or (1 << depth if depth and depth <= 8 else 0)) * (3 if old else 4)
        if colors and root.pos + colors <= min(pixels, self.size):
            root.data("Tabela de cores", root.pos + colors, "field", display=plural(colors // (3 if old else 4), "cor", "cores"), category="metadata")
        if root.pos < pixels <= self.size:
            self.stray(root, pixels, "entre os cabeçalhos e os pixels", causes=["dados escondidos", "perfil de cor", "alinhamento do programa gravador"]) if not self.blank(root.pos, pixels) else root.spare(pixels)
        stop = self.size
        if not codec and width and height and depth:
            stop = pixels + ((abs(width) * depth + 31) // 32) * 4 * abs(height)
            if stop > self.size:
                root.note("GEN_SIZE", "medium", f"Pixels cortados: faltam {size_text(stop - self.size)}", min(pixels, self.size - 1), self.size, ["arquivo cortado", "dimensões alteradas"])
        if pixels < self.size:
            root.data("Pixels", min(stop, self.size))
        if declared and declared != self.size:
            root.note("GEN_FIELD", "low", f"O cabeçalho declara {size_text(declared)}, e o arquivo tem {size_text(self.size)}", 2, 6, ["dados anexados", "arquivo cortado", "programa que não preenche o campo"])
        self.tail("dos pixels")
        self.finish(shown)
