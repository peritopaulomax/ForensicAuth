"""Imagens e textos de prova: quadro hexadecimal, entropia e histograma.

Tudo é desenhado aqui, a partir da evidência, e não a partir da tela. O mesmo pedido, com a mesma
versão do leitor, gera os mesmos bytes: por isso nada aqui leva data nem nome de usuário.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FIGURE_BYTES = 256
TEXT_BYTES = 64 * 1024
LEGEND_ITEMS = 40

INK, MUTED, LINE, ACCENT = "#14213a", "#54637a", "#d3dce6", "#0e7490"
_COLORS = {
    "page": "#c9defc", "crc": "#dccdfb", "segment": "#bfe9e4", "header": "#c4ecc6",
    "metadata": "#ffdfae", "codec": "#fcc6de", "payload": "#edf0f4", "unknown": "#cfd4da", "invalid": "#ffb9b3",
}


def field_color(category: str, status: str) -> str:
    """Mesmas cores da tela (hexFormat.ts, fieldColor)."""
    if status == "invalid" or category == "invalid":
        return _COLORS["invalid"]
    if status in ("unknown", "unreferenced"):
        return _COLORS["unknown"]
    return _COLORS.get(category, _COLORS["page"])


@lru_cache(maxsize=16)
def _font(size: int, mono: bool = False, bold: bool = False) -> ImageFont.FreeTypeFont:
    import matplotlib

    name = f"DejaVuSans{'Mono' if mono else ''}{'-Bold' if bold else ''}.ttf"
    return ImageFont.truetype(str(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name), size)


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _printable(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "·" for b in data)


def hex_lines(offset: int, data: bytes) -> list[str]:
    out = []
    first = offset - offset % 16
    for row in range(first, offset + len(data), 16):
        cells, text = [], []
        for at in range(row, row + 16):
            inside = offset <= at < offset + len(data)
            cells.append(f"{data[at - offset]:02X}" if inside else "  ")
            text.append(_printable(data[at - offset : at - offset + 1]) if inside else " ")
        out.append(f"{row:08X}  {' '.join(cells[:8])}  {' '.join(cells[8:])}  {''.join(text)}".rstrip())
    return out


def header_lines(
    *,
    filename: str,
    sha256: str,
    offset: int,
    length: int,
    reader_version: str,
    template_name: str = "nenhum",
    template_version: str = "nenhum",
) -> list[str]:
    return [
        f"arquivo: {filename}",
        f"sha256: {sha256}",
        f"offset: {offset} (0x{offset:08X})",
        f"tamanho: {length}",
        f"leitor: {reader_version}",
        f"template: {template_name}",
        f"versao_template: {template_version}",
        "somente leitura",
    ]


def proof_text(
    *,
    filename: str,
    sha256: str,
    offset: int,
    data: bytes,
    reader_version: str,
    template_name: str = "nenhum",
    template_version: str = "nenhum",
    selected: int | None = None,
    fields: list[dict] | None = None,
) -> str:
    """`selected` é o tamanho pedido; quando `data` é menor, o texto declara o corte."""
    selected = len(data) if selected is None else selected
    lines = header_lines(
        filename=filename, sha256=sha256, offset=offset, length=selected, reader_version=reader_version,
        template_name=template_name, template_version=template_version,
    )
    if selected > len(data):
        lines.append(f"corte: a seleção tem {selected} bytes e o quadro mostra os primeiros {len(data)}")
    lines += ["", *hex_lines(offset, data)]
    if fields:
        lines += ["", "campos:"]
        for field in fields:
            value = f": {field['display']}" if field.get("display") else ""
            lines.append(f"{_start(field, offset):08X}  {field['name']}{value}")
    return "\n".join(lines) + "\n"


def _start(field: dict, default: int) -> int:
    return field["ranges"][0][0] if field["ranges"] else default


class _Page:
    """Folha branca que cresce para baixo."""

    def __init__(self, width: int):
        self.width = width
        self.y = 24
        self.items: list = []

    def text(self, value: str, x: int = 24, size: int = 18, color: str = INK, mono: bool = False, bold: bool = False, advance: bool = True) -> None:
        font = _font(size, mono, bold)
        limit = self.width - 24 - x
        lines = _wrap(value, font, limit)
        for line in lines:
            self.items.append(("text", x, self.y, line, font, color))
            self.y += int(size * 1.45)
        if not advance:
            self.y -= int(size * 1.45) * len(lines)

    def box(self, x0: int, y0: int, x1: int, y1: int, fill: str | None, outline: str | None = None) -> None:
        self.items.append(("box", x0, y0, x1, y1, fill, outline))

    def line(self, points: list[tuple[float, float]], color: str, width: int = 1) -> None:
        self.items.append(("line", points, color, width))

    def save(self, path: Path) -> None:
        image = Image.new("RGB", (self.width, self.y + 24), "white")
        draw = ImageDraw.Draw(image)
        for item in self.items:
            if item[0] == "text":
                _, x, y, value, font, color = item
                draw.text((x, y), value, font=font, fill=color)
            elif item[0] == "box":
                _, x0, y0, x1, y1, fill, outline = item
                draw.rectangle((x0, y0, x1, y1), fill=fill, outline=outline)
            else:
                _, points, color, width = item
                draw.line(points, fill=color, width=width)
        image.save(path, format="PNG")


def _wrap(value: str, font, limit: int) -> list[str]:
    value = " ".join(value.split()) if "  " not in value else value
    if font.getlength(value) <= limit:
        return [value]
    out, current = [], ""
    for char in value:
        if font.getlength(current + char) > limit:
            space = current.rfind(" ")
            if space > len(current) // 2:
                out.append(current[:space])
                current = current[space + 1 :]
            else:
                out.append(current)
                current = ""
        current += char
    return [*out, current]


def _heading(page: _Page, title: str, info: dict, extra: list[str]) -> None:
    page.text(title, size=24, bold=True)
    page.text(info["filename"], size=20, bold=True)
    page.text(f"SHA-256 {info['sha256']}", size=16, mono=True)
    for line in extra:
        page.text(line, size=16, color=MUTED)
    if info.get("template"):
        approved = info["template"]["approved"]
        page.text(f"Template {info['template']['name']}, versão {info['template']['version']}, {'aprovado' if approved else 'NÃO APROVADO'}",
                  size=16, bold=not approved, color=MUTED if approved else "#b42318")
        page.text(f"SHA-256 do template {info['template']['sha256']}", size=14, mono=True, color=MUTED)
    page.y += 12


def write_figure(path: Path, info: dict, offset: int, data: bytes, selected: int, fields: list[dict]) -> None:
    """Quadro de prova. `fields` traz nome, valor, trechos, categoria e situação, do menor para o maior."""
    shown = data[:FIGURE_BYTES]
    page = _Page(1240)
    extra = [f"Trecho 0x{offset:08X} a 0x{offset + max(0, len(shown) - 1):08X} · leitor {info['format']}, versão {info['reader_version']}"]
    if selected > len(shown):
        extra.append(f"Cortado: a seleção tem {_number(selected)} bytes e a figura mostra os primeiros {len(shown)}")
    _heading(page, "Quadro de prova", info, extra)

    owner: dict[int, dict] = {}
    for field in sorted(fields, key=lambda f: -sum(size for _, size in f["ranges"])):
        for start, size in field["ranges"]:
            for at in range(max(start, offset), min(start + size, offset + len(shown))):
                owner[at] = field
    mono = _font(20, mono=True)
    char = mono.getlength("0")
    cell, height = char * 2 + 12, 32
    x_hex, x_text = 24 + char * 8 + 24, 24 + char * 8 + 24 + cell * 16 + 16 + 24
    first = offset - offset % 16
    for row in range(first, offset + len(shown), 16):
        page.items.append(("text", 24, page.y + 3, f"{row:08X}", mono, MUTED))
        for i in range(16):
            at = row + i
            if not offset <= at < offset + len(shown):
                continue
            field = owner.get(at)
            x = x_hex + i * cell + (16 if i > 7 else 0)
            tx = x_text + i * (char + 2)
            if field:
                fill = field_color(field["category"], field["status"])
                page.box(int(x), page.y, int(x + cell), page.y + height - 2, fill)
                page.box(int(tx), page.y, int(tx + char + 2), page.y + height - 2, fill)
                if at == max(offset, _range_start(field, at)):
                    page.line([(x, page.y), (x, page.y + height - 2)], INK)
            byte = shown[at - offset]
            page.items.append(("text", int(x + 6), page.y + 3, f"{byte:02X}", mono, INK))
            page.items.append(("text", int(tx + 1), page.y + 3, _printable(bytes([byte])), mono, INK))
        page.y += height
    page.y += 16
    seen, legend = set(), []
    for at in sorted(owner):
        field = owner[at]
        if id(field) not in seen:
            seen.add(id(field))
            legend.append((at, field))
    for at, field in legend[:LEGEND_ITEMS]:
        page.box(24, page.y + 4, 42, page.y + 20, field_color(field["category"], field["status"]), LINE)
        page.text(f"{_range_start(field, at):08X}", x=54, size=16, mono=True, color=MUTED, advance=False)
        value = f": {field['display'][:160]}" if field.get("display") else ""
        page.text(f"{field['name']}{value}", x=160, size=16)
    if len(legend) > LEGEND_ITEMS:
        page.text(f"e mais {len(legend) - LEGEND_ITEMS} campos, listados no texto", x=160, size=16, color=MUTED)
    page.save(path)


def _range_start(field: dict, at: int) -> int:
    return next((start for start, size in field["ranges"] if start <= at < start + size), at)


_LEFT, _RIGHT, _PLOT = 90, 1216, 420


def _axes(page: _Page, ticks_y: list[tuple[float, str]], ticks_x: list[tuple[float, str]]) -> tuple[int, int]:
    top, bottom = page.y + 8, page.y + 8 + _PLOT
    page.box(_LEFT, top, _RIGHT, bottom, None, LINE)
    small = _font(15)
    for ratio, label in ticks_y:
        y = bottom - ratio * _PLOT
        page.line([(_LEFT, y), (_RIGHT, y)], LINE)
        page.items.append(("text", int(_LEFT - 8 - small.getlength(label)), int(y - 10), label, small, MUTED))
    for ratio, label in ticks_x:
        x = _LEFT + ratio * (_RIGHT - _LEFT)
        width = small.getlength(label)
        page.items.append(("text", int(min(max(x - width / 2, _LEFT), _RIGHT - width)), bottom + 8, label, small, MUTED))
    page.y = bottom + 42
    return top, bottom


def write_entropy(path: Path, info: dict, profile: dict) -> None:
    """Entropia por bloco do arquivo inteiro."""
    values, block = profile["entropy"], profile["block"]
    ref = profile["random_reference"]
    page = _Page(1240)
    _heading(page, "Entropia ao longo do arquivo", info,
             [f"{_number(len(values))} blocos de {_number(block)} bytes · arquivo de {_number(profile['file_size'])} bytes",
              "Vai de 0 (bytes iguais) a 8 bits por byte (bytes sem padrão, como em dado comprimido ou cifrado)."])
    size = max(1, profile["file_size"])
    top, bottom = _axes(page, [(v / 8, str(v)) for v in range(0, 9, 2)],
                        [(k / 4, f"0x{int(size * k / 4):X}") for k in range(5)])
    level = bottom - ref["mean"] / 8 * _PLOT
    page.line([(_LEFT, level), (_RIGHT, level)], "#92560a", 2)
    points = []
    for i, value in enumerate(values):
        for edge in (i * block, min(size, (i + 1) * block)):
            points.append((_LEFT + edge / size * (_RIGHT - _LEFT), bottom - value / 8 * _PLOT))
    if len(points) > 1:
        page.line(points, ACCENT, 2)
    mean = f"{ref['mean']:.2f}".replace(".", ",")
    page.text(f"Linha marrom: média esperada de bytes aleatórios em blocos deste tamanho ({mean}).", size=16, color=MUTED)
    page.save(path)


def write_histogram(path: Path, info: dict, profile: dict) -> None:
    """Quantas vezes cada valor de byte aparece."""
    hist = profile["histogram"]
    counts, total = hist["counts"], hist["length"]
    peak = max(counts) or 1
    page = _Page(1240)
    top_values = sorted(range(256), key=lambda v: (-counts[v], v))[:5]
    _heading(page, "Histograma dos valores de byte", info,
             [f"{_number(total)} bytes · {hist['missing_count']} dos 256 valores não aparecem"])
    top, bottom = _axes(page, [(k / 4, _number(int(peak * k / 4))) for k in range(5)],
                        [(v / 256, f"{v:02X}") for v in range(0, 256, 32)] + [(1.0, "FF")])
    step = (_RIGHT - _LEFT) / 256
    for value, count in enumerate(counts):
        if count:
            x = _LEFT + value * step
            page.box(int(x), int(bottom - max(1, count / peak * _PLOT)), int(x + step - 1), bottom, ACCENT)
    share = ", ".join(f"{v:02X} ({counts[v] / total * 100:.1f}%)".replace(".", ",") for v in top_values if counts[v]) if total else "nenhum"
    page.text(f"Mais frequentes: {share}", size=16, color=MUTED)
    page.save(path)
