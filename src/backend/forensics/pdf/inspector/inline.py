"""Imagens inline (BI … ID … EI) no stream de conteúdo."""

from __future__ import annotations

import zlib
from dataclasses import dataclass


@dataclass
class InlineImage:
    entries: dict
    stored: bytes
    decoded: bytes | None
    warning: str


_NAMES = {
    "BPC": "BitsPerComponent",
    "CS": "ColorSpace",
    "D": "Decode",
    "DP": "DecodeParms",
    "F": "Filter",
    "H": "Height",
    "IM": "ImageMask",
    "I": "Interpolate",
    "W": "Width",
}
_SPACES = {"G": "DeviceGray", "RGB": "DeviceRGB", "CMYK": "DeviceCMYK"}
_FILTERS = {
    "AHx": "ASCIIHexDecode",
    "A85": "ASCII85Decode",
    "LZW": "LZWDecode",
    "Fl": "FlateDecode",
    "RL": "RunLengthDecode",
    "CCF": "CCITTFaxDecode",
    "DCT": "DCTDecode",
}


def parse_inline_images(data: bytes) -> list[InlineImage]:
    images = []
    tokens = _tokenize(data)
    for index, token in enumerate(tokens):
        if token[0] != "word" or token[3] != b"BI":
            continue
        entries: dict = {}
        cursor = index + 1
        key = None
        while cursor < len(tokens):
            kind, _start, _end, value = tokens[cursor]
            if kind == "word" and value == b"ID":
                cursor += 1
                break
            if kind == "name" and key is None:
                raw_name = value.decode("latin1").lstrip("/")
                key = _NAMES.get(raw_name, raw_name)
            elif key is not None:
                entries[key] = _value_of(key, kind, value)
                key = None
            cursor += 1
        else:
            images.append(InlineImage(entries, b"", None, "A imagem inline não tem o marcador ID."))
            continue
        if cursor >= len(tokens):
            images.append(InlineImage(entries, b"", None, "A imagem inline acaba antes dos bytes."))
            continue
        start = tokens[cursor - 1][2]
        if start < len(data) and data[start : start + 1] in b" \t\r\n\x0c":
            start += 1
        stored, decoded, warning, resume = _take_data(data, start, entries)
        images.append(InlineImage(entries, stored, decoded, warning))
        while cursor < len(tokens) and tokens[cursor][1] < resume:
            cursor += 1
    return images


def _value_of(key: str, kind: str, value: bytes):
    text = value.decode("latin1", errors="replace")
    if key == "ColorSpace":
        return _SPACES.get(text[1:] if text.startswith("/") else text, text[1:] if text.startswith("/") else text)
    if key == "Filter":
        name = text[1:] if text.startswith("/") else text
        return "/" + _FILTERS.get(name, name)
    if key == "ImageMask":
        return text == "true"
    if kind == "number":
        return int(text) if text.lstrip("-").isdigit() else float(text)
    if kind == "word" and text in {"true", "false"}:
        return text == "true"
    if text.startswith("/"):
        return text[1:]
    return text


def _take_data(data: bytes, start: int, entries: dict) -> tuple[bytes, bytes | None, str, int]:
    expected = _uncompressed_length(entries)
    filt = str(entries.get("Filter") or "")
    if filt in {"", "None"} and expected is not None:
        end = start + expected
        marker = _skip_one_ws(data, end)
        if data[marker : marker + 2] == b"EI":
            return data[start:end], data[start:end], "", marker + 2
    if filt.endswith("DCTDecode"):
        end = data.find(b"\xff\xd9", start)
        if end >= 0:
            end += 2
            marker = _skip_one_ws(data, end)
            if data[marker : marker + 2] == b"EI":
                return data[start:end], None, "", marker + 2
    if filt.endswith("ASCIIHexDecode"):
        end = data.find(b">", start)
        if end >= 0:
            stored = data[start : end + 1]
            return stored, _decode_hex(stored), "", _after_ei(data, end + 1)
    if filt.endswith("ASCII85Decode"):
        end = data.find(b"~>", start)
        if end >= 0:
            return data[start : end + 2], None, "", _after_ei(data, end + 2)
    if filt.endswith("FlateDecode") and expected is not None:
        found = _flate_candidate(data, start, expected)
        if found is not None:
            stored, decoded, resume, ambiguous = found
            warning = "Havia mais de um fim EI possível; foi usado o primeiro que descomprime no tamanho declarado." if ambiguous else ""
            return stored, decoded, warning, resume
    stored, resume, sure = _scan_ei(data, start)
    warning = "" if sure else "O fim da imagem inline foi estimado pelo marcador EI. Os bytes podem incluir ou cortar dados vizinhos."
    return stored, None, warning, resume


def _uncompressed_length(entries: dict) -> int | None:
    try:
        width = int(entries["Width"])
        height = int(entries["Height"])
        bits = int(entries.get("BitsPerComponent") or (1 if entries.get("ImageMask") else 0))
    except (KeyError, TypeError, ValueError):
        return None
    if bits <= 0:
        return None
    space = str(entries.get("ColorSpace") or "")
    channels = {"": 1, "DeviceGray": 1, "DeviceRGB": 3, "DeviceCMYK": 4}.get(space)
    if entries.get("ImageMask"):
        channels = 1
    if channels is None:
        return None
    total_bits = width * height * channels * bits
    return (total_bits + 7) // 8


def _flate_candidate(data: bytes, start: int, expected: int):
    position = start
    matches = []
    while True:
        found = data.find(b"EI", position)
        if found < 0 or len(matches) > 8:
            break
        if found > start and data[found - 1] in b" \t\r\n\x0c":
            stored = data[start : found - 1]
            try:
                decoded = zlib.decompress(stored)
            except zlib.error:
                decoded = None
            if decoded is not None and len(decoded) == expected:
                matches.append((stored, decoded, found + 2))
                if len(matches) > 1:
                    break
        position = found + 2
    if not matches:
        return None
    stored, decoded, resume = matches[0]
    return stored, decoded, resume, len(matches) > 1


def _scan_ei(data: bytes, start: int) -> tuple[bytes, int, bool]:
    position = start
    while True:
        found = data.find(b"EI", position)
        if found < 0:
            return data[start:], len(data), False
        if found > start and data[found - 1] in b" \t\r\n\x0c":
            return data[start : found - 1], found + 2, True
        position = found + 2


def _after_ei(data: bytes, index: int) -> int:
    index = _skip_one_ws(data, index)
    if data[index : index + 2] == b"EI":
        return index + 2
    return index


def _skip_one_ws(data: bytes, index: int) -> int:
    if index < len(data) and data[index] in b" \t\r\n\x0c":
        return index + 1
    return index


def _decode_hex(data: bytes) -> bytes:
    digits = bytes(byte for byte in data if byte in b"0123456789abcdefABCDEF")
    if len(digits) % 2:
        digits += b"0"
    return bytes.fromhex(digits.decode("ascii"))


def _tokenize(data: bytes) -> list[tuple[str, int, int, bytes]]:
    tokens = []
    index = 0
    length = len(data)
    while index < length:
        byte = data[index]
        if byte in b" \t\r\n\x0c":
            index += 1
            continue
        if byte == 0x25:
            while index < length and data[index] not in b"\r\n":
                index += 1
            continue
        if byte == 0x28:
            end = _skip_literal(data, index)
            tokens.append(("string", index, end, data[index:end]))
            index = end
            continue
        if byte == 0x3C:
            if data[index : index + 2] == b"<<":
                end = _skip_dict(data, index)
                tokens.append(("dict", index, end, data[index:end]))
                index = end
                continue
            end = data.find(b">", index + 1)
            end = length if end < 0 else end + 1
            tokens.append(("hex", index, end, data[index:end]))
            index = end
            continue
        if byte == 0x2F:
            end = index + 1
            while end < length and data[end] not in b" \t\r\n\x0c\x00()<>[]{}/%":
                end += 1
            tokens.append(("name", index, end, data[index:end]))
            index = end
            continue
        if byte in b"+-.0123456789":
            end = index + 1
            while end < length and data[end] in b"+-.0123456789":
                end += 1
            chunk = data[index:end]
            if any(char in b"0123456789" for char in chunk):
                tokens.append(("number", index, end, chunk))
                index = end
                continue
        end = index + 1
        while end < length and data[end] not in b" \t\r\n\x0c\x00()<>[]{}/%":
            end += 1
        tokens.append(("word", index, end, data[index:end]))
        index = end
    return tokens


def _skip_literal(data: bytes, index: int) -> int:
    index += 1
    depth = 1
    while index < len(data) and depth:
        if data[index] == 0x5C:
            index += 2
            continue
        if data[index] == 0x28:
            depth += 1
        elif data[index] == 0x29:
            depth -= 1
        index += 1
    return index


def _skip_dict(data: bytes, index: int) -> int:
    index += 2
    depth = 1
    while index < len(data) and depth:
        if data[index : index + 2] == b"<<":
            depth += 1
            index += 2
            continue
        if data[index : index + 2] == b">>":
            depth -= 1
            index += 2
            continue
        if data[index] == 0x28:
            index = _skip_literal(data, index)
            continue
        index += 1
    return index
