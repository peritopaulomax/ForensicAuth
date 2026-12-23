"""Leitor de JPEG 2000: caixas do JP2 e marcadores do codestream."""

from __future__ import annotations

import struct

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import Box, Walker, opened, plural, size_text, tag_of, text_of
from forensics.binary_map.readers.tiff import Tiff
from forensics.binary_map.source import ByteSource

_SUPER = {b"jp2h", b"res ", b"uinf", b"asoc", b"jpch", b"jplh", b"cgrp", b"ftbl", b"moov"}
_HELP = {
    "jP": "Assinatura do JPEG 2000.", "ftyp": "Marca do formato e compatibilidade.", "jp2h": "Cabeçalho da imagem.", "ihdr": "Dimensões e componentes.",
    "colr": "Espaço de cor.", "bpcc": "Bits de cada componente.", "pclr": "Paleta.", "cmap": "Ligação entre componentes e paleta.", "cdef": "Função de cada canal.",
    "res": "Resolução.", "resc": "Resolução de captura.", "resd": "Resolução de exibição.", "jp2c": "Imagem comprimida.", "xml": "Metadados em XML.",
    "uuid": "Metadados identificados por UUID.", "uinf": "Lista e endereço de UUID.", "jp2i": "Direitos de propriedade intelectual.",
}
_COLOR = {12: "CMYK", 14: "CIELab", 16: "sRGB", 17: "tons de cinza", 18: "sYCC", 20: "e-sRGB", 21: "ROMM-RGB"}
_UUID = {"BE7ACFCB97A942E89C71999491E3AFAC": "XMP", "4A706754696666457869662D3E4A5032": "Exif",
         "33C7A4D2B81D4723A0BAF1A3E097AD38": "IPTC", "B14BF8BD083D4B43A5AE8CD7D5A6CE03": "GeoTIFF"}
MARKERS = {
    0xFF4F: ("SOC", "Início do codestream"), 0xFF51: ("SIZ", "Dimensões e componentes"), 0xFF52: ("COD", "Estilo de codificação"),
    0xFF53: ("COC", "Codificação de um componente"), 0xFF55: ("TLM", "Tamanho das partes"), 0xFF57: ("PLM", "Tamanho dos pacotes"),
    0xFF58: ("PLT", "Tamanho dos pacotes da parte"), 0xFF5C: ("QCD", "Quantização"), 0xFF5D: ("QCC", "Quantização de um componente"),
    0xFF5E: ("RGN", "Região de interesse"), 0xFF5F: ("POC", "Ordem de progressão"), 0xFF60: ("PPM", "Cabeçalhos de pacote"),
    0xFF61: ("PPT", "Cabeçalhos de pacote da parte"), 0xFF63: ("CRG", "Registro dos componentes"), 0xFF64: ("COM", "Comentário"),
    0xFF50: ("CAP", "Capacidades"), 0xFF90: ("SOT", "Início de parte"), 0xFF93: ("SOD", "Início dos dados"), 0xFFD9: ("EOC", "Fim do codestream"),
}
_ORDER = {0: "LRCP", 1: "RLCP", 2: "RPCL", 3: "PCRL", 4: "CPRL"}


def read_jpeg2000(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Jp2(data, src.size, builder).run()


class _Jp2(Walker):
    def __init__(self, data, size, builder):
        super().__init__(data, size, builder, "JPEG 2000", "ITU-T T.800", ">")
        self.image = ""
        self.layers = ""

    def run(self) -> None:
        root = self.root
        if self.d[:2] == b"\xff\x4f":
            root.end = self.size
            root.pos = self.codestream(root, 0, self.size)
        else:
            self.boxes(root, self.size)
        self.tail("do JPEG 2000")
        self.finish(" · ".join(x for x in (self.image, self.layers) if x) or size_text(self.size))

    def boxes(self, parent: Box, end: int, depth: int = 0) -> None:
        while parent.pos + 8 <= end:
            start = parent.pos
            size = struct.unpack(">I", self.d[start : start + 4])[0]
            raw = self.d[start + 4 : start + 8]
            head = 8
            if size == 1 and start + 16 <= end:
                size, head = struct.unpack(">Q", self.d[start + 8 : start + 16])[0], 16
            if not all(31 < b < 127 for b in raw) or (size and size < head):
                return
            stop = end if size == 0 else start + size
            short = stop > end
            stop = min(stop, end)
            name = tag_of(raw)
            box = parent.box("box", name, stop, "bin_list" if raw in _SUPER else "bin_chunk", help=_HELP.get(name, ""))
            box.num("size", "Tamanho", "I", lambda v: {0: "até o fim do arquivo", 1: "no campo de 64 bits"}.get(v) or size_text(v))
            box.tag("kind", "Tipo")
            if head == 16:
                box.num("large", "Tamanho de 64 bits", "Q", size_text)
            shown = ""
            if raw in _SUPER and depth < 8:
                with self.inside(short):
                    self.boxes(box, stop, depth + 1)
                shown = plural(sum(1 for _ in box.kids) - 2, "caixa", "caixas")
                box.data("Conteúdo não reconhecido")
            else:
                shown = self.content(box, raw) or ""
                box.data("Dados")
            box.close(shown or size_text(stop - start - head))
            if short and not self.over:
                box.note("GEN_SIZE", "medium", f"Caixa {name} passa do fim: faltam {size_text(start + size - end)}", start, start + 4,
                         ["arquivo cortado", "tamanho alterado"])

    def content(self, box: Box, raw: bytes) -> str | None:
        if raw == b"jP  ":
            box.tag("signature", "Assinatura", 4, lambda v: v.hex(" ").upper())
            return "0D 0A 87 0A"
        if raw == b"ftyp":
            brand = box.tag("brand", "Marca")
            box.num("version", "Versão", "I")
            while box.pos + 4 <= box.end:
                box.tag("compatible", "Compatível com")
            return tag_of(brand) if brand else None
        if raw == b"ihdr":
            height = box.num("height", "Altura", "I", lambda v: f"{v} px")
            width = box.num("width", "Largura", "I", lambda v: f"{v} px")
            parts = box.num("components", "Componentes", "H")
            box.num("bits", "Bits por componente", "B", lambda v: "variável" if v == 255 else f"{(v & 127) + 1}{' com sinal' if v & 128 else ''}")
            box.num("codec", "Compressão", "B", lambda v: f"{v} · {'JPEG 2000' if v == 7 else 'fora da norma'}")
            box.num("unknown", "Espaço de cor desconhecido", "B", lambda v: "sim" if v else "não")
            box.num("rights", "Direitos declarados", "B", lambda v: "sim" if v else "não")
            self.image = f"{width} × {height} · {plural(parts or 0, 'componente', 'componentes')}"
            return self.image
        if raw == b"colr":
            method = box.num("method", "Método", "B", lambda v: {1: "1 · enumerado", 2: "2 · perfil ICC"}.get(v, str(v)))
            box.num("precedence", "Precedência", "b")
            box.num("approximation", "Aproximação", "B")
            if method == 1:
                value = box.num("space", "Espaço de cor", "I", lambda v: f"{v} · {_COLOR.get(v, 'não catalogado')}")
                return _COLOR.get(value)
            box.data("Perfil ICC")
            return "perfil ICC"
        if raw in (b"resc", b"resd"):
            for axis in ("vertical", "horizontal"):
                box.num("num", f"Numerador {axis}", "H")
                box.num("den", f"Denominador {axis}", "H")
            box.num("exp_v", "Expoente vertical", "b")
            box.num("exp_h", "Expoente horizontal", "b")
            return None
        if raw == b"xml ":
            text = text_of(self.d[box.pos : min(box.end, box.pos + 4096)])
            box.data("Texto", status="field", display=text, category="header")
            return text
        if raw == b"uuid":
            kind = box.tag("uuid", "UUID", 16, lambda v: f"{v.hex().upper()} · {_UUID.get(v.hex().upper(), 'não catalogado')}")
            known = _UUID.get(kind.hex().upper()) if kind else None
            if known == "XMP":
                box.data("Texto", status="field", display=text_of(self.d[box.pos : min(box.end, box.pos + 4096)]), category="header")
            elif known in ("Exif", "GeoTIFF") and self.d[box.pos : box.pos + 2] in (b"II", b"MM"):
                start = box.pos
                inner = box.box("tiff", "TIFF interno", box.end, "bin_list")
                Tiff(inner, start, box.end).run()
                inner.close()
            return known
        if raw == b"jp2c":
            box.pos = self.codestream(box, box.pos, box.end)
        return None

    def codestream(self, parent: Box, pos: int, end: int) -> int:
        """Marcadores até EOC. Devolve a posição depois do último lido."""
        parent.pos = pos
        parts = 0
        until: int | None = None
        closed = False
        while parent.pos + 2 <= end:
            start = parent.pos
            code = struct.unpack(">H", self.d[start : start + 2])[0]
            if code not in MARKERS and not 0xFF4F <= code <= 0xFF93:
                break
            name, about = MARKERS.get(code, (f"{code:04X}", "Marcador não catalogado"))
            if code in (0xFF4F, 0xFF93, 0xFFD9):
                parent.tag("marker", name, 2, lambda raw: raw.hex().upper(), about)
                if code == 0xFFD9:
                    closed = True
                    break
                if code == 0xFF93:
                    stop = min(end, until if until is not None else self.last(parent.pos, end))
                    if self.detailed():
                        parent.data(f"Dados da parte {parts - 1}", stop)
                    else:
                        self.skip(parent, stop)
                    until = None
                continue
            size = struct.unpack(">H", self.d[start + 2 : start + 4])[0] if start + 4 <= end else 0
            stop = min(end, start + 2 + size)
            if size < 2:
                break
            box = parent.box("marker", name, stop, help=about)
            box.tag("code", "Marcador", 2, lambda raw: raw.hex().upper())
            box.num("size", "Tamanho", "H", size_text)
            shown = about
            if code == 0xFF90:
                tile = box.num("tile", "Bloco da imagem", "H")
                length = box.num("length", "Tamanho da parte", "I", lambda v: size_text(v) if v else "até o fim")
                part = box.num("part", "Parte", "B")
                box.num("parts", "Partes do bloco", "B", lambda v: str(v) if v else "não informado")
                shown = f"bloco {tile}, parte {part}"
                until = start + length if length else None
                if length and start + length > end:
                    box.note("GEN_SIZE", "medium", f"Parte {parts} passa do fim: faltam {size_text(start + length - end)}", causes=["arquivo cortado"])
                parts += 1
            elif code == 0xFF51:
                shown = self.siz(box)
            elif code == 0xFF52:
                shown = self.cod(box)
            elif code == 0xFF64:
                kind = box.num("kind", "Tipo", "H", lambda v: {0: "0 · binário", 1: "1 · texto"}.get(v, str(v)))
                if kind == 1:
                    shown = text_of(self.d[box.pos : box.end])
                    box.data("Texto", status="field", display=shown, category="header")
            box.data("Parâmetros", status="field", category="metadata")
            box.close(shown)
        if not closed:
            parent.note("GEN_SIZE", "medium", "Codestream sem a marca de fim (EOC)", max(pos, parent.pos - 1), max(pos + 1, parent.pos),
                        ["arquivo cortado", "programa gerador com defeito"])
        self.b.summary["tile_parts"] = parts
        return parent.pos

    def last(self, pos: int, end: int) -> int:
        """Parte sem tamanho declarado vai até o EOC no fim."""
        found = self.d.rfind(b"\xff\xd9", pos, end)
        return found if found >= 0 else end

    def siz(self, box: Box) -> str:
        box.num("caps", "Perfil", "H", lambda v: {0: "0 · sem restrição", 1: "1 · perfil 0", 2: "2 · perfil 1", 3: "3 · cinema 2K", 4: "4 · cinema 4K"}.get(v, str(v)))
        size = [box.num(key, label, "I") or 0 for key, label in (
            ("x", "Largura da grade"), ("y", "Altura da grade"), ("x0", "Início horizontal"), ("y0", "Início vertical"),
            ("tx", "Largura do bloco"), ("ty", "Altura do bloco"), ("tx0", "Início horizontal do bloco"), ("ty0", "Início vertical do bloco"))]
        count = box.num("components", "Componentes", "H") or 0
        for i in range(min(count, 64)):
            box.text("component", f"Componente {i}", 3, lambda v: f"{(v[0] & 127) + 1} bits, passo {v[1]} × {v[2]}", category="metadata")
        shown = f"{size[0] - size[2]} × {size[1] - size[3]} · {plural(count, 'componente', 'componentes')}"
        self.image = self.image or shown
        return shown

    def cod(self, box: Box) -> str:
        box.num("style", "Opções", "B", lambda v: f"0x{v:02X}" + (" · marca SOP" if v & 2 else "") + (" · marca EPH" if v & 4 else ""))
        order = box.num("order", "Progressão", "B", lambda v: f"{v} · {_ORDER.get(v, 'não catalogada')}")
        layers = box.num("layers", "Camadas de qualidade", "H")
        box.num("transform", "Transformação de componentes", "B", lambda v: "sim" if v else "não")
        levels = box.num("levels", "Níveis de decomposição", "B")
        box.num("width", "Largura do bloco de código", "B", lambda v: f"{4 << v} px")
        box.num("height", "Altura do bloco de código", "B", lambda v: f"{4 << v} px")
        box.num("block", "Estilo do bloco de código", "B", lambda v: f"0x{v:02X}")
        wave = box.num("wavelet", "Transformada", "B", lambda v: {0: "0 · 9-7, com perdas", 1: "1 · 5-3, reversível"}.get(v, str(v)))
        self.layers = "5-3 reversível" if wave == 1 else "9-7 com perdas"
        return f"{_ORDER.get(order, '?')} · {plural(layers or 0, 'camada', 'camadas')} · {plural(levels or 0, 'nível', 'níveis')}"
