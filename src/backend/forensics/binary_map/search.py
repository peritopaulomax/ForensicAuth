"""Busca de bytes, texto, número, curinga e regex restrita."""

from __future__ import annotations

import re
import time

from forensics.binary_map.source import ByteSource

LIST_CAP = 10_000
REGEX_MAX = 200
SEARCH_TIMEOUT_S = 5.0


class SearchError(ValueError):
    pass


def validate_regex(pattern: str) -> None:
    if len(pattern) > REGEX_MAX:
        raise SearchError("expressão regular fora do subconjunto seguro")
    if "(" in pattern or ")" in pattern or re.search(r"\\[1-9]", pattern):
        raise SearchError("expressão regular fora do subconjunto seguro")
    if re.search(r"[*+?]{2}|}\s*[*+?]|[*+?]\s*\{", pattern):
        raise SearchError("expressão regular fora do subconjunto seguro")
    for match in re.finditer(r"\{(\d+)(?:,(\d*))?\}", pattern):
        start = int(match.group(1))
        end_raw = match.group(2)
        if end_raw is None:
            continue
        if end_raw == "":
            raise SearchError("expressão regular fora do subconjunto seguro")
        end = int(end_raw)
        if end < start or end > 256 or end - start > 32:
            raise SearchError("expressão regular fora do subconjunto seguro")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise SearchError("expressão regular inválida") from exc


def parse_hex_pattern(text: str) -> list[int | None]:
    parts = text.split()
    if not parts:
        raise SearchError("padrão vazio")
    nibbles: list[int | None] = []
    for part in parts:
        if part.startswith("(") and part.endswith(")"):
            raise SearchError("alternativa ainda não suportada neste padrão")
        if len(part) != 2:
            raise SearchError("cada byte do padrão hexadecimal tem dois dígitos")
        pair = []
        for char in part:
            if char == "?":
                pair.append(None)
            else:
                pair.append(int(char, 16))
        if pair[0] is None and pair[1] is None:
            nibbles.append(None)
        elif pair[0] is None or pair[1] is None:
            nibbles.append(("nibble", pair[0], pair[1]))  # type: ignore[arg-type]
        else:
            nibbles.append((pair[0] << 4) | pair[1])
    return nibbles  # type: ignore[return-value]


def search_bytes(
    src: ByteSource,
    pattern: list,
    offset: int,
    length: int,
    limit: int = LIST_CAP,
    timeout: float = SEARCH_TIMEOUT_S,
) -> dict:
    end = min(src.size, offset + length)
    hits = []
    pos = offset
    overlap = max(1, len(pattern) - 1)
    carry = b""
    carry_at = offset
    anchor_at, anchor = _anchor(pattern)
    started = time.monotonic()
    timed_out = False
    while pos < end and len(hits) < limit:
        if time.monotonic() - started >= timeout:
            timed_out = True
            break
        chunk = src.read(pos, min(1024 * 1024, end - pos))
        buf = carry + chunk
        base = carry_at
        for i in _candidates(buf, pattern, anchor_at, anchor):
            absolute = base + i
            if absolute >= offset and absolute + len(pattern) <= end:
                if not hits or hits[-1] < absolute:
                    hits.append(absolute)
                    if len(hits) >= limit:
                        break
        carry = buf[-overlap:] if len(buf) > overlap else buf
        carry_at = base + len(buf) - len(carry)
        pos += len(chunk)
        if not chunk:
            break
    partial = len(hits) >= limit or timed_out or pos < end
    return {
        "hits": hits,
        "count": len(hits),
        "partial": partial,
        "cap": limit,
        "timeout_s": timeout,
        "scanned_until": pos,
    }


def _anchor(pattern: list) -> tuple[int, bytes]:
    """Maior trecho sem curinga, para localizar candidatos com bytes.find."""
    best_at, best_len = 0, 0
    run_at, run_len = 0, 0
    for j, item in enumerate(pattern):
        if isinstance(item, int):
            if run_len == 0:
                run_at = j
            run_len += 1
            if run_len > best_len:
                best_at, best_len = run_at, run_len
        else:
            run_len = 0
    return best_at, bytes(pattern[best_at : best_at + best_len])


def _candidates(buf: bytes, pattern: list, anchor_at: int, anchor: bytes):
    last = len(buf) - len(pattern)
    if not anchor:
        for i in range(0, last + 1):
            if _match(buf, i, pattern):
                yield i
        return
    found = buf.find(anchor, anchor_at)
    while found >= 0:
        i = found - anchor_at
        if i > last:
            return
        if _match(buf, i, pattern):
            yield i
        found = buf.find(anchor, found + 1)


def _match(buf: bytes, index: int, pattern: list) -> bool:
    for j, item in enumerate(pattern):
        byte = buf[index + j]
        if item is None:
            continue
        if isinstance(item, tuple):
            high, low = item[1], item[2]
            if high is not None and (byte >> 4) != high:
                return False
            if low is not None and (byte & 0x0F) != low:
                return False
            continue
        if byte != item:
            return False
    return True


def search_text(
    src: ByteSource,
    text: str,
    encoding: str,
    offset: int,
    length: int,
    ignore_case: bool,
    limit: int = LIST_CAP,
    timeout: float = SEARCH_TIMEOUT_S,
) -> dict:
    try:
        needle = text.encode(encoding)
    except (LookupError, UnicodeEncodeError) as exc:
        raise SearchError("texto não pode ser codificado nesta codificação") from exc
    if not needle:
        raise SearchError("padrão vazio")
    if ignore_case and encoding.lower() in ("ascii", "latin-1", "utf-8", "windows-1252"):
        # busca simples por blocos, comparando em minúsculas só para ASCII
        return _search_ascii_ci(src, text, offset, length, limit, timeout)
    return search_bytes(src, list(needle), offset, length, limit, timeout)


def _search_ascii_ci(
    src: ByteSource, text: str, offset: int, length: int, limit: int = LIST_CAP, timeout: float = SEARCH_TIMEOUT_S
) -> dict:
    needle = text.lower().encode("ascii", "ignore")
    hits = []
    end = min(src.size, offset + length)
    pos = offset
    carry = b""
    carry_at = offset
    overlap = max(1, len(needle) - 1)
    started = time.monotonic()
    timed_out = False
    while pos < end and len(hits) < limit:
        if time.monotonic() - started >= timeout:
            timed_out = True
            break
        chunk = src.read(pos, min(1024 * 1024, end - pos))
        buf = (carry + chunk).lower()
        base = carry_at
        start = 0
        while True:
            found = buf.find(needle, start)
            if found < 0:
                break
            absolute = base + found
            if absolute >= offset and absolute + len(needle) <= end and (not hits or hits[-1] < absolute):
                hits.append(absolute)
            start = found + 1
            if len(hits) >= limit:
                break
        carry = (carry + chunk)[-overlap:]
        carry_at = pos + len(chunk) - len(carry)
        pos += len(chunk)
        if not chunk:
            break
    return {
        "hits": hits,
        "count": len(hits),
        "partial": len(hits) >= limit or timed_out or pos < end,
        "cap": limit,
        "timeout_s": timeout,
        "scanned_until": pos,
    }


def search_number(
    src: ByteSource,
    value: int,
    width: int,
    endian: str,
    offset: int,
    length: int,
    limit: int = LIST_CAP,
    timeout: float = SEARCH_TIMEOUT_S,
) -> dict:
    if width not in (1, 2, 3, 4, 8):
        raise SearchError("largura de número fora da lista")
    if endian not in ("little", "big"):
        raise SearchError("ordem de bytes desconhecida")
    try:
        needle = int(value).to_bytes(width, endian, signed=value < 0)
    except OverflowError as exc:
        raise SearchError("número não cabe na largura pedida") from exc
    return search_bytes(src, list(needle), offset, length, limit, timeout)


STRUCTURAL = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\])*)\s*(=|!=|<=|>=|<|>)\s*"
    r"(0x[0-9A-Fa-f]+|-?\d+|\"[^\"]{0,200}\")$"
)


def parse_structural(pattern: str) -> tuple[str, str, str]:
    text = pattern.strip()
    if len(text) > 240:
        raise SearchError("busca estrutural fora da gramática")
    match = STRUCTURAL.fullmatch(text)
    if not match:
        raise SearchError("busca estrutural fora da gramática")
    path, op, raw = match.groups()
    segments = path.replace("[", ".").replace("]", "").split(".")
    if len(segments) > 16:
        raise SearchError("caminho estrutural longo demais")
    return path, op, raw.strip('"')


def search_regex(
    src: ByteSource, pattern: str, offset: int, length: int, limit: int = LIST_CAP, timeout: float = SEARCH_TIMEOUT_S
) -> dict:
    validate_regex(pattern)
    compiled = re.compile(pattern.encode("latin-1"))
    hits = []
    end = min(src.size, offset + length)
    pos = offset
    carry = b""
    carry_at = offset
    started = time.monotonic()
    timed_out = False
    while pos < end and len(hits) < limit:
        if time.monotonic() - started >= timeout:
            timed_out = True
            break
        chunk = src.read(pos, min(1024 * 1024, end - pos))
        buf = carry + chunk
        base = carry_at
        for match in compiled.finditer(buf):
            absolute = base + match.start()
            if absolute >= offset and (not hits or hits[-1]["offset"] < absolute):
                hits.append({"offset": absolute, "length": match.end() - match.start()})
            if len(hits) >= limit:
                break
        carry = buf[-64:]
        carry_at = base + len(buf) - len(carry)
        pos += len(chunk)
        if not chunk:
            break
    return {
        "hits": hits,
        "count": len(hits),
        "partial": len(hits) >= limit or timed_out or pos < end,
        "cap": limit,
        "timeout_s": timeout,
        "scanned_until": pos,
    }
