"""Leitor de TIFF e BigTIFF: diretórios, valores de cada tag e dados de imagem na posição real.

O valor que não cabe na entrada fica em outro lugar do arquivo; o item da árvore marca os dois trechos.
Serve também para o bloco Exif de outros formatos.
"""

from __future__ import annotations

import struct

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import Box, Walker, opened, plural, size_text, text_of
from forensics.binary_map.source import ByteSource

MAX_ENTRIES = 4_096
MAX_IFDS = 2_000
MAX_STRIPS = 20_000

TYPES = {1: ("BYTE", 1, "B"), 2: ("ASCII", 1, "s"), 3: ("SHORT", 2, "H"), 4: ("LONG", 4, "I"), 5: ("RATIONAL", 8, "II"),
         6: ("SBYTE", 1, "b"), 7: ("UNDEFINED", 1, "s"), 8: ("SSHORT", 2, "h"), 9: ("SLONG", 4, "i"), 10: ("SRATIONAL", 8, "ii"),
         11: ("FLOAT", 4, "f"), 12: ("DOUBLE", 8, "d"), 13: ("IFD", 4, "I"), 16: ("LONG8", 8, "Q"), 17: ("SLONG8", 8, "q"), 18: ("IFD8", 8, "Q")}

TAGS = {
    254: "Tipo de subarquivo", 255: "Tipo de subarquivo antigo", 256: "Largura", 257: "Altura", 258: "Bits por amostra", 259: "Compressão",
    262: "Interpretação de cor", 263: "Limiar", 266: "Ordem dos bits", 269: "Nome do documento", 270: "Descrição", 271: "Fabricante",
    272: "Modelo", 273: "Posição das faixas", 274: "Orientação", 277: "Amostras por pixel", 278: "Linhas por faixa",
    279: "Tamanho das faixas", 280: "Valor mínimo", 281: "Valor máximo", 282: "Resolução horizontal", 283: "Resolução vertical",
    284: "Organização dos planos", 285: "Nome da página", 290: "Unidade da curva de cinza", 296: "Unidade de resolução",
    297: "Número da página", 301: "Curva de transferência", 305: "Programa", 306: "Data e hora", 315: "Autor", 316: "Computador",
    317: "Preditor", 318: "Ponto branco", 319: "Cores primárias", 320: "Paleta", 322: "Largura do bloco", 323: "Altura do bloco",
    324: "Posição dos blocos", 325: "Tamanho dos blocos", 330: "Subdiretórios", 332: "Tintas", 338: "Amostras extras",
    339: "Formato da amostra", 347: "Tabelas JPEG", 512: "Processo JPEG", 513: "Posição da miniatura JPEG", 514: "Tamanho da miniatura JPEG",
    529: "Coeficientes YCbCr", 530: "Subamostragem YCbCr", 531: "Posição YCbCr", 532: "Referência preto e branco", 700: "XMP",
    18246: "Nota", 33432: "Direitos autorais", 33434: "Tempo de exposição", 33437: "Abertura", 33550: "Escala do pixel (GeoTIFF)",
    33723: "IPTC", 33922: "Pontos de amarração (GeoTIFF)", 34264: "Transformação (GeoTIFF)", 34377: "Recursos do Photoshop",
    34665: "Diretório Exif", 34675: "Perfil ICC", 34735: "Chaves GeoTIFF", 34736: "Valores GeoTIFF", 34737: "Textos GeoTIFF",
    34850: "Programa de exposição", 34853: "Diretório GPS", 34855: "ISO", 34864: "Tipo de sensibilidade", 36864: "Versão Exif",
    36867: "Data original", 36868: "Data de digitalização", 36880: "Fuso da data", 36881: "Fuso da data original",
    36882: "Fuso da digitalização", 37121: "Componentes", 37122: "Bits por pixel comprimido", 37377: "Velocidade (APEX)",
    37378: "Abertura (APEX)", 37379: "Brilho (APEX)", 37380: "Compensação de exposição", 37381: "Abertura máxima", 37382: "Distância do objeto",
    37383: "Modo de medição", 37384: "Fonte de luz", 37385: "Flash", 37386: "Distância focal", 37396: "Área do objeto",
    37500: "Notas do fabricante", 37510: "Comentário do usuário", 37520: "Fração de segundo", 37521: "Fração da data original",
    37522: "Fração da digitalização", 40091: "Título (Windows)", 40092: "Comentário (Windows)", 40093: "Autor (Windows)",
    40094: "Palavras-chave (Windows)", 40095: "Assunto (Windows)", 40960: "Versão FlashPix", 40961: "Espaço de cor",
    40962: "Largura válida", 40963: "Altura válida", 40964: "Áudio relacionado", 40965: "Diretório de interoperabilidade",
    52545: "Manifesto C2PA", 41486: "Resolução do sensor na horizontal", 41487: "Resolução do sensor na vertical", 41488: "Unidade do sensor",
    41495: "Método do sensor", 41728: "Origem do arquivo", 41729: "Tipo de cena", 41730: "Padrão CFA", 41985: "Processamento especial",
    41986: "Modo de exposição", 41987: "Balanço de branco", 41988: "Zoom digital", 41989: "Distância focal em 35 mm",
    41990: "Tipo de captura", 41991: "Controle de ganho", 41992: "Contraste", 41993: "Saturação", 41994: "Nitidez",
    42016: "Identificador da imagem", 42032: "Dono da câmera", 42033: "Número de série da câmera", 42034: "Especificação da lente",
    42035: "Fabricante da lente", 42036: "Modelo da lente", 42037: "Número de série da lente", 42112: "Metadados GDAL", 42113: "Valor vazio GDAL",
    50706: "Versão DNG", 50707: "Versão DNG mínima", 50708: "Modelo único da câmera", 50341: "Correspondência de impressão",
}
GPS = {
    0: "Versão", 1: "Hemisfério da latitude", 2: "Latitude", 3: "Hemisfério da longitude", 4: "Longitude", 5: "Referência da altitude",
    6: "Altitude", 7: "Hora UTC", 8: "Satélites", 9: "Situação", 10: "Modo", 11: "Precisão", 12: "Unidade de velocidade", 13: "Velocidade",
    14: "Referência do rumo", 15: "Rumo", 16: "Referência da direção", 17: "Direção da imagem", 18: "Datum", 19: "Hemisfério do destino",
    20: "Latitude do destino", 21: "Hemisfério do destino", 22: "Longitude do destino", 23: "Referência do rumo ao destino",
    24: "Rumo ao destino", 27: "Método", 28: "Área", 29: "Data", 30: "Correção diferencial", 31: "Erro horizontal",
}
INTEROP = {1: "Índice", 2: "Versão", 4096: "Formato relacionado", 4097: "Largura relacionada", 4098: "Altura relacionada"}
COMPRESSION = {1: "sem compressão", 2: "CCITT RLE", 3: "CCITT G3", 4: "CCITT G4", 5: "LZW", 6: "JPEG antigo", 7: "JPEG", 8: "Deflate",
               9: "JBIG", 10: "JBIG", 32773: "PackBits", 32946: "Deflate", 33003: "JPEG 2000", 33005: "JPEG 2000", 34712: "JPEG 2000",
               34892: "JPEG com perdas", 50000: "Zstandard", 50001: "WebP"}
VALUES = {
    259: COMPRESSION,
    262: {0: "branco é zero", 1: "preto é zero", 2: "RGB", 3: "paleta", 4: "máscara", 5: "CMYK", 6: "YCbCr", 8: "CIELab", 32803: "CFA", 34892: "linear"},
    274: {1: "normal", 2: "espelhada na horizontal", 3: "girada 180°", 4: "espelhada na vertical", 5: "espelhada e girada", 6: "girar 90° à direita",
          7: "espelhada e girada", 8: "girar 90° à esquerda"},
    284: {1: "intercalada", 2: "separada"}, 296: {1: "sem unidade", 2: "polegada", 3: "centímetro"}, 317: {1: "nenhum", 2: "horizontal", 3: "ponto flutuante"},
    339: {1: "inteiro sem sinal", 2: "inteiro com sinal", 3: "ponto flutuante", 4: "indefinido"},
    34850: {0: "não definido", 1: "manual", 2: "automático", 3: "prioridade de abertura", 4: "prioridade de velocidade"},
    37383: {0: "desconhecido", 1: "média", 2: "média central", 3: "pontual", 4: "multiponto", 5: "matricial", 6: "parcial"},
    40961: {1: "sRGB", 65535: "não calibrado"}, 41986: {0: "automática", 1: "manual", 2: "bracketing"}, 41987: {0: "automático", 1: "manual"},
}
_POINTERS = {330: "Subdiretório", 34665: "IFD Exif", 34853: "IFD GPS", 40965: "IFD de interoperabilidade"}
_VERSIONS = {36864, 40960}


class Tiff:
    """Lê um TIFF que começa em `base` e vai até `end`, dentro de `box`."""

    def __init__(self, box: Box, base: int, end: int):
        self.box, self.w, self.base, self.end = box, box.w, base, end
        self.claimed: list[tuple[int, int]] = []
        self.seen: set[int] = set()
        self.ifds = 0
        self.first: dict[int, list] = {}
        self.broken = False

    def at(self, offset: int) -> int:
        return self.base + offset

    def claim(self, start: int, end: int, status: str = "field") -> None:
        self.claimed.append((start, end))
        self.w.paint(start, end, status)

    def unpack(self, code: str, pos: int):
        return struct.unpack_from(self.e + code, self.w.d, pos)

    def run(self) -> None:
        d = self.w.d
        self.e = "<" if d[self.base : self.base + 2] == b"II" else ">"
        self.big = self.base + 4 <= self.end and self.unpack("H", self.base + 2)[0] == 43
        length = 16 if self.big else 8
        self.box.pos = self.base
        head = self.box.box("header", "Cabeçalho", min(self.end, self.base + length))
        head.tag("order", "Ordem dos bytes", 2, lambda raw: "II · little-endian" if raw == b"II" else "MM · big-endian")
        head.num("magic", "Identificação", "H", lambda v: f"{v} · {'BigTIFF' if v == 43 else 'TIFF'}", endian=self.e)
        if self.big:
            head.num("width", "Bytes por posição", "H", endian=self.e)
            head.num("zero", "Reservado", "H", endian=self.e)
        first = head.num("first", "Posição do primeiro IFD", "Q" if self.big else "I", self.place, endian=self.e)
        head.close("BigTIFF" if self.big else "little-endian" if self.e == "<" else "big-endian")
        self.claimed.append((self.base, head.end))
        offset, index = first or 0, 0
        while offset:
            offset = self.ifd(offset, f"IFD {index}", TAGS)
            index += 1
        self.pages = index

    @staticmethod
    def place(value: int) -> str:
        return f"{fmt.num(value)} (0x{value:X})"

    def ifd(self, offset: int, label: str, table: dict) -> int:
        """Lê o diretório e devolve a posição do próximo."""
        w = self.w
        start = self.at(offset)
        head, size, tail = (8, 20, 8) if self.big else (2, 12, 4)
        if offset in self.seen or self.ifds >= MAX_IFDS:
            self.fault(start, f"{label} repete um diretório já lido")
            return 0
        if start + head > self.end:
            self.fault(start, f"{label} começa fora do arquivo")
            return 0
        self.seen.add(offset)
        self.ifds += 1
        count = self.unpack("Q" if self.big else "H", start)[0]
        end = start + head + count * size + tail
        if end > self.end or count > MAX_ENTRIES:
            fits = min(count, max(0, self.end - start - head) // size, MAX_ENTRIES)
            self.fault(start, f"{label} declara {fmt.num(count)} entradas, mais do que cabe")
            count, end = fits, min(self.end, start + head + fits * size)
        box = Box(w, w.add(self.box.id, "ifd", label, "bin_list", start, end, category="page"), start, end)
        self.box.kids.append((start, end))
        self.claimed.append((start, end))
        box.num("count", "Quantidade de entradas", "Q" if self.big else "H", endian=self.e)
        found: dict[int, list] = {}
        below: list[tuple[int, str, dict]] = []
        for _ in range(count):
            self.entry(box, table, found, below)
        following = box.num("next", "Próximo IFD", "Q" if self.big else "I", lambda v: self.place(v) if v else "nenhum", endian=self.e) if box.pos < end else 0
        box.close(self.describe(found) or plural(count, "entrada", "entradas"))
        if not self.first:
            self.first = found
        self.image(box, label, found)
        for place, name, names_ in below:
            self.ifd(place, name, names_)
        return following or 0

    def fault(self, pos: int, message: str) -> None:
        self.broken = True
        pos = min(pos, self.w.size - 1)
        self.w.b.finding("GEN_SIZE", "medium", message, [[pos, 1]], node_id=self.box.id,
                         causes=["arquivo cortado", "posição corrompida", "edição sem corrigir as posições"])

    def entry(self, box: Box, table: dict, found: dict, below: list) -> None:
        w = self.w
        at = box.pos
        size = 20 if self.big else 12
        tag, kind = self.unpack("HH", at)
        count = self.unpack("Q" if self.big else "I", at + 4)[0]
        slot, room = (at + 12, 8) if self.big else (at + 8, 4)
        name, unit, code = TYPES.get(kind, (f"tipo {kind}", 0, ""))
        total = unit * count
        place = slot
        label = table.get(tag) or TAGS.get(tag) if table is TAGS else table.get(tag)
        label = label or f"Tag {tag}"
        ranges = [[at, size]]
        shown = f"tipo {kind} desconhecido"
        values: list = []
        if unit:
            if total > room:
                offset = self.unpack("Q" if self.big else "I", slot)[0]
                place = self.at(offset)
                if place + total > self.end:
                    self.fault(at, f"Valor da tag {tag} fica fora do arquivo")
                    unit = 0
                    shown = "posição fora do arquivo"
                elif total:
                    ranges.append([place, total])
                    self.box.kids.append((place, place + total))
                    self.claim(place, place + total, "opaque" if code == "s" and kind == 7 and total > 256 else "field")
            if unit:
                values, shown = self.value(tag, kind, code, place, count, total)
        node = w.b.add(box.id, f"tag_{tag}", label, "bin_text" if kind in (2, 7) else "bin_number", ranges, paint=False, display=shown,
                       category="header" if kind == 2 else "metadata" if len(ranges) > 1 else "segment", spec_ref="TIFF 6.0",
                       help=f"Tag {tag} (0x{tag:04X}), {name}, {plural(count, 'valor', 'valores')}."
                       + (f" Valor guardado em 0x{place:X}, fora da entrada." if len(ranges) > 1 else ""))
        w.paint(at, at + size)
        box.kids.append((at, at + size))
        box.pos = at + size
        found[tag] = values
        if tag in _POINTERS and table is TAGS and values:
            inner = {34853: GPS, 40965: INTEROP}.get(tag, TAGS)
            for i, value in enumerate(values[:64]):
                below.append((value, _POINTERS[tag] + (f" {i}" if len(values) > 1 else ""), inner))
        elif tag == 37500 and values:
            w.b.update(node, status="opaque")

    def value(self, tag: int, kind: int, code: str, place: int, count: int, total: int) -> tuple[list, str]:
        d = self.w.d
        if code == "s":
            raw = d[place : place + min(total, 4096)]
            if tag in _VERSIONS:
                return [raw], text_of(raw)
            if 40091 <= tag <= 40095:
                return [raw], text_of(raw, "utf-16-le")
            if tag == 37510 and len(raw) > 8:
                body = raw[8:]
                return [raw], text_of(body, "utf-16" if self.e == "<" else "utf-16-be") if raw[:7] == b"UNICODE" else text_of(body)
            if kind == 2:
                return [raw], text_of(raw)
            if tag in (700, 34737) or (total <= 64 and raw.strip(b"\0") and all(31 < b < 127 or b == 0 for b in raw)):
                return [raw], text_of(raw)
            return [raw], raw.hex(" ").upper() if total <= 16 else size_text(total)
        if 40091 <= tag <= 40095 or tag == 700:
            raw = d[place : place + min(total, 4096)]
            return [raw], text_of(raw, None if tag == 700 else "utf-16-le")
        step = TYPES[kind][1]
        used = min(count, MAX_STRIPS)
        flat = self.unpack(code * used if len(code) == 1 else code * used, place)
        if len(code) == 2:
            values = [(a, b) for a, b in zip(flat[::2], flat[1::2])]
            shown = [self.ratio(tag, a, b) for a, b in values[:16]]
        else:
            values = list(flat)
            shown = [fmt.dec(v, 4) if isinstance(v, float) else str(v) for v in values[:16]]
        if tag in VALUES and count == 1:
            shown = [f"{values[0]} · {VALUES[tag].get(values[0], 'não catalogado')}"]
        if tag in (2, 4, 7, 20, 22) and len(code) == 2 and count == 3 and all(b for _a, b in values):
            a, b, c = (x / y for x, y in values)
            shown = [f"{int(a):02d}:{int(b):02d}:{fmt.dec(c)}"] if tag == 7 else [f"{fmt.dec(a, 4)}° {fmt.dec(b, 4)}′ {fmt.dec(c, 3)}″"]
        if tag in (273, 279, 324, 325, 330) and count > 16:
            return values, plural(count, "valor", "valores")
        del step
        return values, " ".join(shown) + (f" … ({fmt.num(count)} valores)" if count > 16 else "")

    @staticmethod
    def ratio(tag: int, a: int, b: int) -> str:
        if not b:
            return "infinito" if a else "não informado"
        if tag == 33434 and a and a < b:
            return f"1/{fmt.dec(b / a, 1)} s"
        return fmt.dec(a / b, 4)

    def describe(self, found: dict) -> str:
        width, height = (found.get(t, [None])[0] if found.get(t) else None for t in (256, 257))
        parts = [f"{width} × {height}"] if width and height else []
        if found.get(259):
            parts.append(COMPRESSION.get(found[259][0], f"compressão {found[259][0]}"))
        return " · ".join(parts)

    def image(self, box: Box, label: str, found: dict) -> None:
        """Faixas ou blocos da imagem e a miniatura JPEG, na posição real."""
        w = self.w
        for places, sizes, word in ((273, 279, "Faixa"), (324, 325, "Bloco"), (513, 514, "Miniatura JPEG")):
            starts, lengths = found.get(places) or [], found.get(sizes) or []
            pieces = []
            lost = 0
            for offset, length in zip(starts, lengths):
                start = self.at(offset)
                if not length:
                    continue
                if start + length > self.end:
                    lost += 1
                    length = self.end - start
                    if length <= 0:
                        continue
                pieces.append((start, start + length))
            if starts and lengths and len(starts) != len(lengths):
                self.fault(box.start, f"{label} tem {len(starts)} posições e {len(lengths)} tamanhos de imagem")
            if lost:
                self.fault(box.start, f"{plural(lost, 'trecho', 'trechos')} de imagem de {label} {'passa' if lost == 1 else 'passam'} do fim do arquivo")
            if not pieces:
                continue
            # Um trecho por item: a imagem pode estar espalhada pelo arquivo.
            title = f"{word} do {label}" if len(pieces) == 1 else f"{word} {{}} do {label}"
            merged: list[tuple[int, int]] = []
            for a, b in sorted(pieces):
                if merged and merged[-1][1] >= a:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], b))
                else:
                    merged.append((a, b))
            for a, b in merged:
                self.claim(a, b, "opaque")
            for i, (a, b) in enumerate(pieces):
                if not w.detailed():
                    w.skipped(a)
                    break
                w.add(self.box.id, "pixels", title.format(i), "bin_data", a, b, display=size_text(b - a), status="opaque")
                self.box.kids.append((a, b))

    def gaps(self) -> list[tuple[int, int]]:
        out = []
        cursor = self.base
        for a, b in [*sorted(self.claimed), (self.end, self.end)]:
            if a > cursor:
                out.append((cursor, a))
            cursor = max(cursor, b)
        return out


def read_tiff(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        w = Walker(data, src.size, builder, "TIFF", "TIFF 6.0")
        tiff = Tiff(w.root, 0, src.size)
        tiff.run()
        lost = []
        for start, end in tiff.gaps():
            zeros = w.blank(start, end)
            w.root.pos = start
            if zeros or end - start == 1:
                w.root.data("Preenchimento", end, "padding")
            else:
                w.root.data("Trecho sem referência", end, "unreferenced", category="unknown",
                            help="Nenhum diretório do arquivo aponta para estes bytes.")
                lost.append([start, end - start])
        if lost:
            builder.finding("GEN_UNREFERENCED", "medium", f"{size_text(sum(n for _a, n in lost))} sem referência em {plural(len(lost), 'trecho', 'trechos')}",
                            lost, node_id=w.root.id, causes=["resto de edição anterior", "dados anexados", "estrutura própria do fabricante"])
        builder.summary["pages"] = tiff.pages
        w.finish(" · ".join(x for x in (tiff.describe(tiff.first), plural(tiff.pages, "página", "páginas") if tiff.pages > 1 else "") if x) or size_text(src.size))
