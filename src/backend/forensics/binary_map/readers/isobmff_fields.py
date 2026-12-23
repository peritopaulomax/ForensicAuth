"""Campos internos das caixas MP4, MOV e HEIC."""

from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone

from forensics.binary_map.fmt import clock, dec, num

TABLE_ROWS = 64

HANDLERS = {
    "vide": "vídeo", "soun": "áudio", "hint": "dicas de transmissão", "meta": "metadados", "mdta": "metadados",
    "mdir": "metadados do iTunes", "text": "texto", "sbtl": "legendas", "subt": "legendas", "tmcd": "código de tempo", "pict": "imagens",
}
CODECS = {
    "avc1": "H.264", "avc3": "H.264", "hvc1": "H.265", "hev1": "H.265", "av01": "AV1", "vp09": "VP9", "mp4v": "MPEG-4 Visual",
    "jpeg": "Motion JPEG", "apcn": "Apple ProRes 422", "apch": "Apple ProRes 422 HQ", "mp4a": "AAC ou MPEG-4 Audio", "alac": "Apple Lossless",
    "ac-3": "Dolby AC-3", "ec-3": "Dolby E-AC-3", "Opus": "Opus", "samr": "AMR", "sawb": "AMR-WB", "sowt": "PCM little-endian",
    "twos": "PCM big-endian", "lpcm": "PCM", "ipcm": "PCM", "fLaC": "FLAC", "tx3g": "legenda", "tmcd": "código de tempo", "mebx": "metadados com tempo",
}
TAGS = {
    "©nam": "Título", "©ART": "Artista", "©alb": "Álbum", "©day": "Data", "©too": "Programa", "©swr": "Programa", "©cmt": "Comentário",
    "©xyz": "Localização", "©mak": "Fabricante", "©mod": "Modelo", "©gen": "Gênero", "©wrt": "Compositor", "©cpy": "Direitos autorais",
    "covr": "Capa", "trkn": "Número da faixa", "aART": "Artista do álbum", "desc": "Descrição", "cprt": "Direitos autorais",
    "com.apple.quicktime.make": "Fabricante", "com.apple.quicktime.model": "Modelo", "com.apple.quicktime.software": "Programa",
    "com.apple.quicktime.creationdate": "Data de criação", "com.apple.quicktime.location.ISO6709": "Localização",
    "com.apple.quicktime.content.identifier": "Identificador do conteúdo", "com.android.version": "Versão do Android",
    "com.android.capture.fps": "Quadros por segundo na captura", "com.android.manufacturer": "Fabricante", "com.android.model": "Modelo",
}
_AVC = {66: "Baseline", 77: "Main", 88: "Extended", 100: "High", 110: "High 10", 122: "High 4:2:2", 244: "High 4:4:4"}


def date_1904(seconds: int) -> str:
    if not seconds:
        return "não informada"
    try:
        return f"{datetime(1904, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds):%d/%m/%Y %H:%M:%S} UTC"
    except OverflowError:
        return f"fora do intervalo ({num(seconds)})"


def _rotation(raw: bytes) -> str:
    a, b, _u, c, d, _v, x, y, _w = struct.unpack(">9i", raw)
    unit = 65536
    turn = {(unit, 0, 0, unit): "sem rotação", (0, unit, -unit, 0): "girar 90°", (-unit, 0, 0, -unit): "girar 180°", (0, -unit, unit, 0): "girar 270°",
            (-unit, 0, 0, unit): "espelhar na horizontal", (unit, 0, 0, -unit): "espelhar na vertical"}.get((a, b, c, d))
    return (turn or "outra transformação") + (f", deslocada {x / unit:g} × {y / unit:g}" if x or y else "")


class Fields:
    """Lê os campos em ordem. O que não couber ou sobrar fica como conteúdo não detalhado."""

    def __init__(self, src, builder, node: int, start: int, length: int, category: str, spec: str):
        self.src, self.b, self.node, self.pos, self.end = src, builder, node, start, start + length
        self.category, self.spec = category, spec

    def left(self) -> int:
        return self.end - self.pos

    def raw(self, name: str, label: str, size: int, show=None, node: int | None = None, **kw) -> bytes | None:
        if size <= 0 or self.left() < size:
            return None
        data = self.src.read(self.pos, size)
        kw.setdefault("category", self.category)
        self.b.add(self.node if node is None else node, name, label, "bytes", [[self.pos, size]],
                   display=show(data) if show else f"{num(size)} bytes", spec_ref=self.spec, **kw)
        self.pos += size
        return data

    def num(self, name: str, label: str, code: str, show=None, **kw) -> int | None:
        size = struct.calcsize(">" + code)
        if self.left() < size:
            return None
        value = struct.unpack(">" + code, self.src.read(self.pos, size))[0]
        self.raw(name, label, size, lambda _d: show(value) if show else num(value), value=value, **kw)
        return value

    def full(self, flags=None) -> int:
        """Versão (1 byte) e opções (3 bytes) das caixas completas."""
        version = self.num("versao", "Versão", "B") or 0
        self.raw("opcoes", "Opções", 3, lambda d: (flags or (lambda v: f"0x{v:X}"))(int.from_bytes(d, "big")))
        return version

    def reserved(self, size: int, label: str = "Reservado") -> None:
        self.raw("reservado", label, size, lambda d: f"{d.hex(' ').upper()[:60]}" if d.strip(b"\0") else "zerado", status="padding", category="payload")

    def text(self, name: str, label: str, size: int, **kw) -> str:
        data = self.raw(name, label, size, lambda d: _text(d), **kw)
        return _text(data) if data else ""

    def rest(self, label: str = "Conteúdo") -> None:
        if self.left() > 0:
            self.raw("conteudo", label, self.left())

    def rows(self, count: int | None, size: int, label: str, show) -> None:
        """Linhas de uma tabela. Só as primeiras viram item; as demais ficam juntas."""
        count = min(count or 0, self.left() // size)
        for i in range(min(count, TABLE_ROWS)):
            self.raw("linha", f"{label} {i + 1}", size, show, category="segment")
        if count > TABLE_ROWS:
            self.raw("linhas", "Demais linhas", (count - TABLE_ROWS) * size, lambda _d: f"{num(count - TABLE_ROWS)} linhas", category="segment")


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", "replace").strip() or "vazio"


def describe(src, builder, kind: bytes, node: int, start: int, length: int, category: str, spec: str, ctx: dict, walk) -> bool:
    """Detalha a caixa quando há leitor para ela. `walk(nó, início, fim)` lê caixas internas."""
    reader = _BOXES.get(kind)
    if reader is None or length <= 0:
        return False
    f = Fields(src, builder, node, start, length, category, spec)
    shown = reader(f, ctx, walk)
    f.rest()
    if shown:
        builder.update(node, display=shown)
    return True


def _ftyp(f: Fields, ctx, walk) -> str:
    brand = f.text("marca", "Marca principal", 4)
    f.raw("versao_menor", "Versão da marca", 4, lambda d: num(int.from_bytes(d, "big")))
    others = []
    while f.left() >= 4 and len(others) < TABLE_ROWS:
        others.append(f.text("compativel", "Compatível com", 4))
    return f"{brand} · compatível com {', '.join(others)}" if others else brand


def _times(f: Fields, wide: bool) -> tuple[int, int]:
    code = "Q" if wide else "I"
    made = f.num("criacao", "Data de criação", code, date_1904, category="metadata")
    changed = f.num("modificacao", "Data de modificação", code, date_1904, category="metadata")
    return made or 0, changed or 0


def _span(value: int | None, scale: int | None, wide: bool) -> str:
    if value is None or value == (1 << (64 if wide else 32)) - 1:
        return "não informada"
    return f"{clock(value / scale)} · {num(value)} unidades" if scale else f"{num(value)} unidades"


def _mvhd(f: Fields, ctx, walk) -> str:
    wide = f.full() == 1
    made, _changed = _times(f, wide)
    scale = f.num("escala", "Unidades por segundo", "I")
    ctx["movie_scale"] = scale
    length = f.num("duracao", "Duração", "Q" if wide else "I", lambda v: _span(v, scale, wide))
    f.num("velocidade", "Velocidade", "i", lambda v: dec(v / 65536))
    f.num("volume", "Volume", "h", lambda v: dec(v / 256))
    f.reserved(10)
    f.raw("matriz", "Matriz de exibição", 36, _rotation)
    f.reserved(24)
    f.num("proxima", "Próxima trilha", "I")
    return f"{_span(length, scale, wide).split(' · ')[0]} · criado em {date_1904(made)}" if made else _span(length, scale, wide).split(" · ")[0]


def _tkhd(f: Fields, ctx, walk) -> str:
    names = ((1, "ativa"), (2, "usada na reprodução"), (4, "usada na prévia"))
    wide = f.full(lambda v: f"0x{v:X} · " + (", ".join(t for bit, t in names if v & bit) or "desativada")) == 1
    _times(f, wide)
    track = f.num("trilha", "Número da trilha", "I")
    f.reserved(4)
    f.num("duracao", "Duração", "Q" if wide else "I", lambda v: _span(v, ctx.get("movie_scale"), wide))
    f.reserved(8)
    f.num("camada", "Camada", "h")
    f.num("grupo", "Grupo de alternativas", "h")
    f.num("volume", "Volume", "h", lambda v: dec(v / 256))
    f.reserved(2)
    f.raw("matriz", "Matriz de exibição", 36, _rotation)
    width = f.num("largura", "Largura de exibição", "I", lambda v: f"{v / 65536:g} px")
    height = f.num("altura", "Altura de exibição", "I", lambda v: f"{v / 65536:g} px")
    size = f" · {width / 65536:g} × {height / 65536:g}" if width and height else ""
    return f"trilha {track}{size}"


def _mdhd(f: Fields, ctx, walk) -> str:
    wide = f.full() == 1
    _times(f, wide)
    scale = f.num("escala", "Unidades por segundo", "I")
    length = f.num("duracao", "Duração", "Q" if wide else "I", lambda v: _span(v, scale, wide))
    f.num("idioma", "Idioma", "H", lambda v: "indefinido" if v in (0x55C4, 0x7FFF) else "".join(chr(0x60 + (v >> s & 31)) for s in (10, 5, 0)) if v >= 0x400 else f"código Macintosh {v}")
    f.reserved(2)
    return _span(length, scale, wide).split(" · ")[0]


def _hdlr(f: Fields, ctx, walk) -> str:
    f.full()
    f.raw("componente", "Tipo de componente", 4, lambda d: _text(d) if d.strip(b"\0") else "não usado")
    kind = f.raw("tipo_trilha", "Tipo da trilha", 4, lambda d: f"{_text(d)} · {HANDLERS.get(_text(d), 'outro')}") or b""
    f.raw("fabricante", "Fabricante do componente", 4, lambda d: _text(d) if d.strip(b"\0") else "não informado")
    f.reserved(8)
    name = f.src.read(f.pos, f.left())
    # QuickTime grava o tamanho antes do texto; o MP4 termina com zero.
    skip = 1 if name[:1] and name[0] == len(name) - 1 and name[0] >= 1 else 0
    f.raw("nome", "Nome", f.left(), lambda d: _text(d[skip:]), category="metadata")
    return HANDLERS.get(_text(kind), _text(kind))


def _vmhd(f: Fields, ctx, walk) -> str:
    f.full()
    f.num("modo", "Modo de composição", "H", lambda v: "0 · cópia" if not v else str(v))
    f.raw("cor", "Cor de composição", 6, lambda d: d.hex(" ").upper())
    return ""


def _smhd(f: Fields, ctx, walk) -> str:
    f.full()
    f.num("balanco", "Balanço", "h", lambda v: "centro" if not v else dec(v / 256))
    f.reserved(2)
    return ""


def _elst(f: Fields, ctx, walk) -> str:
    wide = f.full() == 1
    count = f.num("quantidade", "Quantidade", "I")
    code, scale = (">Qq2h" if wide else ">Ii2h"), ctx.get("movie_scale")

    def row(raw: bytes) -> str:
        length, start, whole, part = struct.unpack(code, raw)
        speed = whole + part / 65536
        return f"{_span(length, scale, wide).split(' · ')[0]} · {'trecho vazio' if start == -1 else f'a partir de {num(start)}'}" + ("" if speed == 1 else f" · velocidade {speed:g}")

    f.rows(count, struct.calcsize(code), "Trecho", row)
    return f"{count} {'trecho' if count == 1 else 'trechos'}"


def _dref(f: Fields, ctx, walk) -> str:
    f.full()
    f.num("quantidade", "Quantidade", "I")
    if f.left() >= 12:
        f.raw("referencia", "Referência", f.left(), lambda d: "neste arquivo" if d[4:8] == b"url " and d[11] & 1 else _text(d[4:]))
    return ""


def _stsd(f: Fields, ctx, walk) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I") or 0
    shown = []
    for i in range(min(count, 16)):
        if f.left() < 16:
            break
        size = int.from_bytes(f.src.read(f.pos, 4), "big")
        code = _text(f.src.read(f.pos + 4, 4))
        if size < 16 or size > f.left():
            break
        start = f.pos
        entry = f.b.add(f.node, code, f"Codec {i + 1}", "box", [[start, size]], display=f"{code} · {CODECS.get(code, 'outro')}", category="codec", spec_ref=f.spec, paint=False)
        shown.append(CODECS.get(code, code))
        inner = Fields(f.src, f.b, entry, start, size, "codec", f.spec)
        inner.num("tamanho", "Tamanho", "I", lambda v: f"{num(v)} bytes")
        inner.raw("codigo", "Código do codec", 4, lambda d: f"{_text(d)} · {CODECS.get(_text(d), 'outro')}")
        inner.reserved(6)
        inner.num("referencia", "Referência de dados", "H")
        handler = ctx.get("handler")
        if handler == "vide" and size >= 86:
            shown[-1] += _video(inner)
        elif handler == "soun" and size >= 36:
            shown[-1] += _audio(inner)
        if _boxes_fit(f.src, inner.pos, start + size):
            walk(entry, inner.pos, start + size)
        else:
            inner.rest("Dados do codec")
        f.pos = start + size
    return ", ".join(shown)


def _video(f: Fields) -> str:
    f.num("versao", "Versão", "H")
    f.num("revisao", "Revisão", "H")
    f.raw("fabricante", "Fabricante do codec", 4, lambda d: _text(d) if d.strip(b"\0") else "não informado")
    f.num("temporal", "Qualidade temporal", "I")
    f.num("espacial", "Qualidade espacial", "I")
    width, height = f.num("largura", "Largura", "H", lambda v: f"{v} px"), f.num("altura", "Altura", "H", lambda v: f"{v} px")
    f.num("resolucao_x", "Resolução horizontal", "I", lambda v: f"{v / 65536:g} ppp")
    f.num("resolucao_y", "Resolução vertical", "I", lambda v: f"{v / 65536:g} ppp")
    f.reserved(4)
    f.num("quadros", "Quadros por amostra", "H")
    f.raw("nome", "Nome do codificador", 32, lambda d: d[1 : 1 + min(d[0], 31)].decode("utf-8", "replace") or "não informado", category="metadata")
    f.num("profundidade", "Bits por pixel", "H")
    f.num("tabela", "Tabela de cores", "h", lambda v: "nenhuma" if v == -1 else str(v))
    return f" {width} × {height}"


def _audio(f: Fields) -> str:
    version = f.num("versao", "Versão", "H")
    f.num("revisao", "Revisão", "H")
    f.raw("fabricante", "Fabricante do codec", 4, lambda d: _text(d) if d.strip(b"\0") else "não informado")
    channels = f.num("canais", "Canais", "H")
    f.num("bits", "Bits por amostra", "H")
    f.num("compressao", "Tipo de compressão", "h")
    f.num("pacote", "Tamanho do pacote", "H")
    rate = f.num("taxa", "Taxa de amostragem", "I", lambda v: f"{num(v >> 16)} Hz")
    if version == 1:
        f.raw("extensao", "Extensão do QuickTime", 16)
    elif version == 2:
        f.raw("extensao", "Extensão do QuickTime", 36)
    return f" {num((rate or 0) >> 16)} Hz, {channels} {'canal' if channels == 1 else 'canais'}"


def _boxes_fit(src, pos: int, end: int) -> bool:
    if pos >= end:
        return False
    while pos + 8 <= end:
        size = int.from_bytes(src.read(pos, 4), "big")
        if size < 8 or pos + size > end or not all(32 <= c < 127 or c == 0xA9 for c in src.read(pos + 4, 4)):
            return False
        pos += size
    return pos == end


def _avcc(f: Fields, ctx, walk) -> str:
    f.num("versao", "Versão", "B")
    profile = f.num("perfil", "Perfil", "B", lambda v: f"{v} · {_AVC.get(v, 'outro')}")
    f.raw("restricoes", "Restrições do perfil", 1, lambda d: f"0x{d[0]:02X}")
    level = f.num("nivel", "Nível", "B", lambda v: dec(v / 10))
    f.rest("Parâmetros SPS e PPS")
    return f"{_AVC.get(profile, profile)}, nível {dec((level or 0) / 10)}"


def _btrt(f: Fields, ctx, walk) -> str:
    f.num("reserva", "Tamanho do buffer", "I", lambda v: f"{num(v)} bytes")
    f.num("maxima", "Taxa máxima", "I", lambda v: f"{num(v)} bit/s")
    mean = f.num("media", "Taxa média", "I", lambda v: f"{num(v)} bit/s")
    return f"{num(mean or 0)} bit/s"


def _pasp(f: Fields, ctx, walk) -> str:
    x, y = f.num("x", "Proporção horizontal", "I"), f.num("y", "Proporção vertical", "I")
    return f"{x}:{y}"


def _stts(f: Fields, ctx, walk) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I")

    def row(raw: bytes) -> str:
        total, step = struct.unpack(">II", raw)
        return f"{num(total)} amostras de {num(step)} unidades"

    f.rows(count, 8, "Linha", row)
    return f"{num(count or 0)} {'linha' if count == 1 else 'linhas'}"


def _ctts(f: Fields, ctx, walk) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I")
    f.rows(count, 8, "Linha", lambda d: "{} amostras deslocadas {} unidades".format(*map(num, struct.unpack(">Ii", d))))
    return f"{num(count or 0)} linhas"


def _stss(f: Fields, ctx, walk) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I")
    f.rows(count, 4, "Quadro-chave", lambda d: f"amostra {num(int.from_bytes(d, 'big'))}")
    return f"{num(count or 0)} {'quadro-chave' if count == 1 else 'quadros-chave'}"


def _stsc(f: Fields, ctx, walk) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I")
    f.rows(count, 12, "Linha", lambda d: "do bloco {}: {} amostras por bloco, codec {}".format(*map(num, struct.unpack(">III", d))))
    return f"{num(count or 0)} {'linha' if count == 1 else 'linhas'}"


def _stsz(f: Fields, ctx, walk) -> str:
    f.full()
    fixed = f.num("fixo", "Tamanho único", "I", lambda v: f"{num(v)} bytes" if v else "varia por amostra")
    count = f.num("quantidade", "Quantidade", "I")
    if not fixed:
        f.rows(count, 4, "Amostra", lambda d: f"{num(int.from_bytes(d, 'big'))} bytes")
    return f"{num(count or 0)} amostras"


def _stco(f: Fields, ctx, walk, size: int = 4) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I")
    f.rows(count, size, "Bloco", lambda d: f"posição {num(int.from_bytes(d, 'big'))} (0x{int.from_bytes(d, 'big'):X})")
    return f"{num(count or 0)} {'bloco' if count == 1 else 'blocos'}"


def _keys(f: Fields, ctx, walk) -> str:
    f.full()
    count = f.num("quantidade", "Quantidade", "I") or 0
    names = ctx["keys"] = []
    for i in range(min(count, 1000)):
        size = int.from_bytes(f.src.read(f.pos, 4), "big") if f.left() >= 8 else 0
        if size < 8 or size > f.left():
            break
        names.append(_text(f.src.read(f.pos + 8, size - 8)))
        f.raw("chave", f"Chave {i + 1}", size, lambda _d, n=names[-1]: f"{n}" + (f" · {TAGS[n]}" if n in TAGS else ""), category="metadata")
    return f"{count} chaves"


def _ilst(f: Fields, ctx, walk) -> str:
    """Etiquetas: cada caixa interna é uma etiqueta, com o valor numa caixa `data`."""
    shown = []
    while f.left() >= 8:
        size = int.from_bytes(f.src.read(f.pos, 4), "big")
        code = f.src.read(f.pos + 4, 4)
        if size < 8 or size > f.left():
            break
        index = int.from_bytes(code, "big")
        names = ctx.get("keys") or []
        name = names[index - 1] if 1 <= index <= len(names) else code.decode("latin-1")
        start = f.pos
        body = f.src.read(start + 8, min(size - 8, 4096))
        value = f"{num(size - 8)} bytes"
        if body[4:8] == b"data" and len(body) >= 16:
            kind = int.from_bytes(body[8:12], "big") & 0xFFFFFF
            raw = body[16 : int.from_bytes(body[:4], "big")]
            if kind == 1:
                value = _text(raw)
            elif kind in (21, 22) and len(raw) <= 8:
                value = num(int.from_bytes(raw, "big", signed=kind == 21))
            elif kind in (13, 14):
                value = f"imagem {'JPEG' if kind == 13 else 'PNG'} de {num(size - 24)} bytes"
        f.raw("etiqueta", TAGS.get(name, name), size, lambda _d, v=value: v, category="metadata", help=f"Etiqueta {name}.")
        shown.append(TAGS.get(name, name))
    return ", ".join(shown[:6])


def _quicktime_text(f: Fields, ctx, walk) -> str:
    """Etiqueta do QuickTime direto em `udta`: tamanho, idioma e texto."""
    size = int.from_bytes(f.src.read(f.pos, 2), "big") if f.left() >= 4 else 0
    if not size or size != f.left() - 4:
        return ""
    f.num("tamanho_texto", "Tamanho do texto", "H", lambda v: f"{v} bytes")
    f.num("idioma", "Idioma", "H", lambda v: f"0x{v:04X}")
    return f.text("texto", "Texto", size, category="metadata")


def _uuid(f: Fields, ctx, walk) -> str:
    known = {"be7acfcb97a942e89c71999491e3afac": "XMP", "d8fec3d61b0e483c92975828877ec481": "C2PA", "a5d40b30e81411ddba2f0800200c9a66": "dados da Canon"}
    raw = f.raw("identificador", "Identificador", 16, lambda d: known.get(d.hex(), d.hex().upper())) or b""
    return known.get(raw.hex(), "")


_BOXES = {
    b"ftyp": _ftyp, b"styp": _ftyp, b"mvhd": _mvhd, b"tkhd": _tkhd, b"mdhd": _mdhd, b"hdlr": _hdlr, b"vmhd": _vmhd, b"smhd": _smhd,
    b"elst": _elst, b"dref": _dref, b"stsd": _stsd, b"avcC": _avcc, b"btrt": _btrt, b"pasp": _pasp, b"stts": _stts, b"ctts": _ctts,
    b"stss": _stss, b"stsc": _stsc, b"stsz": _stsz, b"stco": _stco, b"co64": lambda f, c, w: _stco(f, c, w, 8),
    b"keys": _keys, b"ilst": _ilst, b"uuid": _uuid,
    **{code.encode("latin-1"): _quicktime_text for code in ("©xyz", "©day", "©mak", "©mod", "©swr", "©too", "©nam", "©cmt", "©cpy")},
}
