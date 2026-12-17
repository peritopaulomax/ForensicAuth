"""Estrutura gravada no arquivo, sem reconstruir a xref."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from types import SimpleNamespace

from pyhanko.pdf_utils import generic

HEADER = re.compile(rb"(\d{1,10})\s+(\d{1,5})\s+obj(?=[\s<(/\[+%-])")
TERMINATOR = re.compile(rb"(?<!\S)startxref\s+(\d{1,15})\s+%%EOF[ \t]*(?:\r\n?|\n)?")
_REF = generic.Reference(0, pdf=SimpleNamespace(strict=True))


@dataclass
class XrefEntry:
    number: int
    generation: int
    offset: int
    kind: str
    section: int
    container: int | None = None
    index: int | None = None
    change: str = ""


@dataclass
class XrefSection:
    offset: int
    kind: str
    entries: list[XrefEntry] = field(default_factory=list)
    prev: int | None = None
    supplement: int | None = None
    trailer: str = ""
    role: str = ""
    revision: int | None = None
    end: int = 0
    complete: bool = True


@dataclass
class RawPdf:
    header_offset: int | None
    version: str
    eof_offsets: list[int]
    startxrefs: list[int]
    sections: list[XrefSection]
    warnings: list[str]
    # Limite exclusivo, imediatamente após o %%EOF e seu terminador de linha.
    ends: dict[int, int] = field(default_factory=dict)
    linearized: bool = False
    active: dict[int, XrefEntry] = field(default_factory=dict)

    def active_offsets(self) -> dict[tuple[int, int], int]:
        return {
            (e.number, e.generation): e.offset for e in self.active.values()
            if e.kind == "n" and e.offset > 0
        }

    def at_revision(self, revision):
        return {
            e.number: e for s in reversed(self.sections)
            if s.revision is not None and s.revision <= revision
            for e in s.entries
        }


def inspect_raw(data: bytes) -> RawPdf:
    warnings: list[str] = []
    headers = _find_all(data, b"%PDF-")
    header_offset = headers[0] if headers else None
    version = ""
    if header_offset is None:
        warnings.append("O arquivo não contém o cabeçalho %PDF.")
    else:
        end = header_offset + 5
        while end < len(data) and data[end] not in b" \t\r\n":
            end += 1
        version = data[header_offset + 5 : end].decode("latin1", errors="replace")
        if header_offset != 0:
            warnings.append(
                f"O cabeçalho %PDF não está no início: está no deslocamento {header_offset}. "
                "Os bytes anteriores fazem parte do arquivo gravado."
            )
        if len(headers) > 1:
            warnings.append(
                "Há mais de um cabeçalho %PDF, nos deslocamentos "
                + ", ".join(str(item) for item in headers)
                + "."
            )

    markers = list(TERMINATOR.finditer(data))
    eof_offsets = [data.index(b"%%EOF", m.start(), m.end()) for m in markers]
    startxrefs = [int(m[1]) for m in markers]
    if not eof_offsets:
        warnings.append("O arquivo não contém %%EOF.")
    if not startxrefs:
        warnings.append("O arquivo não contém startxref. A tabela de objetos não está no lugar previsto.")
    if data.count(b"%%EOF") != len(markers) or data.count(b"startxref") != len(markers):
        warnings.append("Marcadores startxref ou %%EOF sem par; podem ocorrer dentro de streams.")
    if markers and markers[-1].end() < len(data):
        warnings.append(f"{len(data)-markers[-1].end()} bytes após o último %%EOF e sua quebra de linha.")

    sections: list[XrefSection] = []
    raw = RawPdf(header_offset, version, eof_offsets, startxrefs, sections, warnings)
    first = HEADER.search(data, header_offset or 0, 1024)
    if first:
        try:
            head, _ = _extract_dict(data, first.end())
            raw.linearized = bool(_dictionary(head).get("/Linearized"))
        except Exception:
            pass  # O primeiro objeto não precisa ser um dicionário.
    visited = set()

    def read(offset):
        if offset in visited:
            warnings.append(f"Referência repetida ou cíclica de XREF em {offset}.")
            return None
        visited.add(offset)
        try:
            if not 0 <= offset < len(data):
                raise ValueError("fora do arquivo")
            if data.startswith(b"xref", offset):
                return _parse_table(data, offset, len(sections), warnings)
            return _parse_stream_xref(data, offset, len(sections), warnings)
        except Exception as exc:
            warnings.append(f"XREF não interpretada no byte {offset}: {exc}")
            return None

    # Ordem de precedência: suplemento híbrido, tabela, revisão anterior.
    # Um arquivo linearizado pode ter duas XREFs e apenas uma revisão.
    groups = []
    offset = startxrefs[-1] if startxrefs else None
    boundary = len(data) + 1
    while offset is not None:
        main = read(offset)
        if main is None:
            break
        group = []
        if main.supplement is not None:
            main.role = "híbrida · tabela"
            extra = read(main.supplement)
            if extra and extra.kind == "stream":
                extra.role = "híbrida · suplemento"
                group.append(extra)
            else:
                main.complete = False
                warnings.append(f"/XRefStm inválido em {offset}.")
        group.append(main)
        following = main.prev
        if raw.linearized and following is not None and following > offset:
            main.role = "linearizada · primeira página"
            tail = read(following)
            following = None
            if tail:
                tail.role = "linearizada · principal"
                group.append(tail)
                following = tail.prev
        end = next((m.end() for m in markers if int(m[1]) == offset
                    and m.start() >= max(s.end for s in group) and m.end() < boundary), None)
        if end is None:
            warnings.append(f"Limite da revisão da XREF {offset} não confirmado. Exportação desativada.")
        groups.append((group, end))
        sections.extend(group)
        boundary = min(s.offset for s in group)
        offset = following
    for rev, (group, end) in enumerate(reversed(groups), 1):
        overwritten = {}
        if end is not None:
            raw.ends[rev] = end
        for section in reversed(group):
            section.revision = rev
            for e in section.entries:
                # Uma entrada livre na tabela de um híbrido pode ser só o
                # marcador para uma entrada comprimida no suplemento.
                past = overwritten.setdefault(e.number, raw.active.get(e.number))
                e.change = _change(e, past)
                raw.active[e.number] = e
    for offset in startxrefs:
        if offset in visited or (offset == 0 and raw.linearized):
            continue
        warnings.append(f"startxref {offset} fora da cadeia ativa /Prev. Não incorporado ao índice.")
        detached = read(offset)
        if detached:
            detached.role = "fora da cadeia"
            sections.append(detached)
    for i, section in enumerate(sections):
        for e in section.entries:
            e.section = i
            if e.kind == "n":
                match = HEADER.match(data, e.offset)
                if not match or (int(match[1]), int(match[2])) != (e.number, e.generation):
                    warnings.append(f"XREF {section.offset}: {e.number} {e.generation} não confirmado em {e.offset}.")
    return raw


def _change(entry, previous):
    if entry.kind == "f":
        return "livre"
    if entry.kind not in ("n", "c"):
        return "desconhecido"
    if previous is None:
        return "novo"
    if previous.kind == "f" or previous.generation != entry.generation:
        return "reutilizado"
    if (entry.offset, entry.container, entry.index) == (previous.offset, previous.container, previous.index):
        return "repetido"
    return "modificado"


def _dictionary(blob):
    return generic.read_object(io.BytesIO(blob), _REF)


def _trailer(section, blob):
    d = _dictionary(blob)
    section.trailer = blob.decode("latin1")
    for field_name, key in (("prev", "/Prev"), ("supplement", "/XRefStm")):
        if key in d:
            value = d.raw_get(key)
            if not isinstance(value, int) or value < 0:
                raise ValueError(f"{key} inválido")
            setattr(section, field_name, int(value))
    return d


def _parse_table(data: bytes, offset: int, section_index: int, warnings: list[str]) -> XrefSection:
    position = offset + 4
    entries: list[XrefEntry] = []
    section = XrefSection(offset, "table", entries)
    while position < len(data):
        position = _skip(data, position)
        if data.startswith(b"trailer", position):
            try:
                blob, section.end = _extract_dict(data, position + len(b"trailer"))
                _trailer(section, blob)
            except Exception as exc:
                warnings.append(f"Trailer da xref em {offset} ilegível: {exc}")
            break
        try:
            start, position = _read_int(data, position)
            count, position = _read_int(data, position)
        except ValueError:
            warnings.append(f"A tabela xref no deslocamento {offset} terminou de forma inesperada.")
            break
        if count < 0 or start < 0 or count > len(data) // 17:
            warnings.append(f"Subseção inválida em {offset}: {start} {count}.")
            break
        position = _skip(data, position)
        for number in range(start, start + count):
            chunk = data[position : position + 20]
            if len(chunk) < 18:
                warnings.append(f"A tabela xref no deslocamento {offset} acaba no meio de uma entrada.")
                position = len(data)
                break
            try:
                entry_offset = int(chunk[0:10])
                generation = int(chunk[11:16])
            except ValueError:
                warnings.append(
                    f"Entrada ilegível do objeto {number} na xref do deslocamento {offset}: {chunk!r}."
                )
                entry_offset = 0
                generation = 0
            kind = chr(chunk[17]) if chunk[17] in b"nf" else "?"
            if kind == "?":
                warnings.append(f"A entrada do objeto {number} não é 'n' nem 'f'.")
            entries.append(
                XrefEntry(number, generation, entry_offset, kind, section_index)
            )
            position += 18
            position = _skip(data, position)
    section.complete = bool(section.trailer) and all(e.kind in "nf" for e in entries)
    return section


def _parse_stream_xref(data, offset, section_index, warnings):
    header = HEADER.match(data, offset)
    if not header:
        raise ValueError("sem tabela ou objeto no deslocamento declarado")
    blob, pos = _extract_dict(data, header.end())
    section = XrefSection(offset, "stream")
    d = _trailer(section, blob)
    if d.get("/Type") != "/XRef":
        raise ValueError("objeto não é /XRef")
    start, stop, section.end = _stream_span(data, pos, d.raw_get("/Length"))
    try:
        _decode_entries(section, d, data[start:stop], section_index)
    except Exception as exc:
        section.complete = False
        warnings.append(f"XREF stream em {offset}: entradas incompletas ({exc}).")
    return section


def _decode_entries(section, d, payload, section_index):
    widths = [int(w) for w in d["/W"]]
    pairs = [int(n) for n in d.get("/Index", (0, d["/Size"]))]
    if len(widths) != 3 or min(widths) < 0 or max(widths) > 8 or not sum(widths):
        raise ValueError("/W inválido")
    if not pairs or len(pairs) % 2 or min(pairs) < 0:
        raise ValueError("/Index inválido")
    count = sum(pairs[1::2])
    if count > 1_000_000:
        raise ValueError("limite de 1 milhão de entradas por stream")
    decoded = generic.StreamObject(dict_data=d, encoded_data=payload).data
    if len(decoded) != sum(widths) * count:
        raise ValueError("tamanho decodificado diverge de /W e /Index")
    cursor = 0
    for base, size in zip(pairs[::2], pairs[1::2]):
        for number in range(base, base + size):
            fields = [1, 0, 0]
            for i, width in enumerate(widths):
                if width:
                    fields[i] = int.from_bytes(decoded[cursor:cursor + width], "big")
                    cursor += width
            kind, a, b = fields
            if kind == 2:
                entry = XrefEntry(number, 0, 0, "c", section_index, a, b)
            else:
                entry = XrefEntry(number, b, a, {0: "f", 1: "n"}.get(kind, "?"), section_index)
            section.entries.append(entry)
    if any(e.kind == "?" for e in section.entries):
        raise ValueError("tipo de entrada não reconhecido")


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    stream: tuple[int, int] | None = None


def _endobj(data, pos):
    pos = _skip(data, pos)
    if not data.startswith(b"endobj", pos):
        raise ValueError("fim endobj não confirmado")
    return pos + 6


def _stream_span(data, pos, length):
    token = re.compile(rb"stream[ \t]*(?:\r\n|\n)").match(data, _skip(data, pos))
    if not token or not isinstance(length, int) or length < 0:
        raise ValueError("stream ou /Length não confirmado")
    start = token.end()
    stop = start + int(length)
    marker = re.compile(rb"(?:\r\n?|\n)?endstream").match(data, stop)
    if not marker:
        raise ValueError("/Length não coincide com endstream")
    return start, stop, _endobj(data, marker.end())


def object_span(data, entry, entries):
    """Limites físicos validados, sem procurar endobj dentro de dados binários."""
    header = HEADER.match(data, entry.offset)
    if entry.kind != "n" or not header or (int(header[1]), int(header[2])) != (entry.number, entry.generation):
        raise ValueError("cabeçalho físico não corresponde à entrada")
    pos = _skip(data, header.end())
    if data.startswith(b"<<", pos):
        blob, pos = _extract_dict(data, pos)
        if data.startswith(b"stream", _skip(data, pos)):
            length = _dictionary(blob).raw_get("/Length")
            if isinstance(length, generic.IndirectObject):
                ref = entries.get(length.idnum)
                if not ref or ref.kind != "n" or ref.generation != length.generation:
                    raise ValueError("/Length indireto sem posição física")
                match = HEADER.match(data, ref.offset)
                if not match or (int(match[1]), int(match[2])) != (ref.number, ref.generation):
                    raise ValueError("referência /Length divergente")
                length, end = _read_int(data, match.end())
                _endobj(data, end)
            start, stop, end = _stream_span(data, pos, length)
            return Span(entry.offset, end, (start, stop))
    else:
        reader = io.BytesIO(data)
        reader.seek(pos)
        generic.read_object(reader, _REF)
        pos = reader.tell()
    return Span(entry.offset, _endobj(data, pos))


def _find_all(data: bytes, needle: bytes) -> list[int]:
    found = []
    start = 0
    while True:
        index = data.find(needle, start)
        if index < 0:
            return found
        found.append(index)
        start = index + 1


def _skip(data: bytes, index: int) -> int:
    while index < len(data) and data[index] in b" \t\r\n\x0c":
        index += 1
    return index


def _read_int(data: bytes, index: int) -> tuple[int, int]:
    index = _skip(data, index)
    start = index
    if index < len(data) and data[index] in b"+-":
        index += 1
    while index < len(data) and 48 <= data[index] <= 57:
        index += 1
    if index == start or data[start:index] in (b"+", b"-", b""):
        raise ValueError("inteiro ausente")
    return int(data[start:index]), index


def _extract_dict(data: bytes, index: int) -> tuple[bytes, int]:
    index = _skip(data, index)
    if data[index : index + 2] != b"<<":
        raise ValueError("dicionário ausente")
    start = index
    index += 2
    depth = 1
    while index < len(data) and depth:
        byte = data[index]
        if byte == 0x25:
            while index < len(data) and data[index] not in b"\r\n":
                index += 1
            continue
        if byte == 0x28:
            index = _skip_string(data, index)
            continue
        if data[index : index + 2] == b"<<":
            depth += 1
            index += 2
            continue
        if byte == 0x3C:
            end = data.find(b">", index + 1)
            if end < 0:
                raise ValueError("string hexadecimal sem fim")
            index = end + 1
            continue
        if data[index : index + 2] == b">>":
            depth -= 1
            index += 2
            continue
        index += 1
    if depth:
        raise ValueError("dicionário sem fim")
    return data[start:index], index


def _skip_string(data: bytes, index: int) -> int:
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
