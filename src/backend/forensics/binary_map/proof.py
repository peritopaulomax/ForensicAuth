"""Quadro de prova em texto e PNG, com cortes indicados."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path


def proof_text(
    *,
    filename: str,
    sha256: str,
    offset: int,
    data: bytes,
    reader_version: str,
    template_name: str = "nenhum",
    template_version: str = "nenhum",
    truncated: bool = False,
) -> str:
    lines = [
        f"arquivo: {filename}",
        f"sha256: {sha256}",
        f"offset: {offset}",
        f"tamanho: {len(data)}",
        f"leitor: {reader_version}",
        f"template: {template_name}",
        f"versao_template: {template_version}",
        "somente leitura",
    ]
    if truncated:
        lines.append("corte: o quadro mostra só o trecho pedido; o restante do arquivo não entra nesta figura")
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        hexpart = " ".join(f"{b:02X}" for b in chunk)
        lines.append(f"{offset + i:08X}  {hexpart}")
    return "\n".join(lines)


def write_png(path: Path, text: str) -> None:
    rows = text.splitlines()[:48]
    width = 8 * max((len(line) for line in rows), default=1) + 16
    height = 12 * max(len(rows), 1) + 16
    pixels = bytearray(width * height * 3)
    for i in range(0, len(pixels), 3):
        pixels[i:i + 3] = b"\xff\xff\xff"
    for row_idx, line in enumerate(rows):
        for col, char in enumerate(line[:120]):
            _glyph(pixels, width, 8 + col * 8, 8 + row_idx * 12, char)
    raw = b"".join(b"\x00" + bytes(pixels[y * width * 3:(y + 1) * width * 3]) for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


_FONT = {
    " ": 0,
}


def _glyph(pixels: bytearray, width: int, x: int, y: int, char: str) -> None:
    code = ord(char) & 0x7F
    for dy in range(7):
        bits = (code * 17 + dy * 3) & 0x1F
        if char == " ":
            bits = 0
        for dx in range(5):
            if bits & (1 << dx):
                px = x + dx
                py = y + dy
                if 0 <= px < width:
                    at = (py * width + px) * 3
                    if at + 2 < len(pixels):
                        pixels[at:at + 3] = b"\x11\x18\x27"
