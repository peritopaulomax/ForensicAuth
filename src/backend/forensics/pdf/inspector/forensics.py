"""Análises sob demanda. Deslocamentos são absolutos; fins são exclusivos."""

import hashlib
import io
from datetime import datetime, timezone
from importlib.metadata import version

import pikepdf

from .document import PdfOpenError, _hexdump, _kind, _refs_in, demo_pdf
from .inventory import inspect_inventory
from .rawfile import HEADER, TERMINATOR, object_span
from .signatures import inspect_signatures
from .visual import inspect_visual


def demo_incremental():
    """Acrescenta uma segunda definição de /Info à amostra, sem alterar o prefixo."""
    base = demo_pdf()
    with pikepdf.open(io.BytesIO(base)) as pdf:
        num, gen = pdf.docinfo.objgen
        root, root_gen = pdf.Root.objgen
        size = pdf.trailer.Size
    previous = int(base.rsplit(b"startxref", 1)[1].split()[0])
    obj = f"{num} {gen} obj\n<< /Title (Titulo revisado) /Author (Controle) >>\nendobj\n".encode()
    tail = (f"xref\n{num} 1\n{len(base):010d} {gen:05d} n \ntrailer\n"
            f"<< /Root {root} {root_gen} R /Info {num} {gen} R /Size {size} /Prev {previous} >>\n"
            f"startxref\n{len(base)+len(obj)}\n%%EOF\n")
    return base + obj + tail.encode()


def hashes(data):
    return {"SHA-256": hashlib.sha256(data).hexdigest(), "SHA-512": hashlib.sha512(data).hexdigest()}


def identity(doc):
    return {"Arquivo": doc.filename, "Bytes": len(doc.data), **hashes(doc.data),
            "Exportações nesta sessão": doc.exports}


def revision(doc, rev):
    end = doc.raw.ends.get(rev)
    if not end:
        raise PdfOpenError("Não há limite de revisão confirmado para este número.")
    return doc.data[:end]


def hex_page(doc, offset):
    if not 0 <= offset < len(doc.data):
        raise PdfOpenError("Deslocamento fora do arquivo.")
    stop = min(offset + 4096, len(doc.data))
    return {"start": offset, "stop": stop, "size": len(doc.data),
            "hex": _hexdump(doc.data[offset:stop], offset)}


def _compressed(doc, section, entry):
    """O índice identifica a posição dentro do ObjStm, não no arquivo."""
    if section.revision is None:
        raise PdfOpenError("ObjStm fora da cadeia de revisões.")
    entries = doc.raw.at_revision(section.revision)
    parent = entries.get(entry.container)
    if not parent or parent.kind != "n":
        raise PdfOpenError("Contêiner não confirmado nesta revisão.")
    span = object_span(doc.data, parent, entries)
    with pikepdf.open(io.BytesIO(revision(doc, section.revision)), password=doc.password,
                      attempt_recovery=False) as pdf:
        stream = pdf.get_object(parent.number, parent.generation)
        if not span.stream or str(stream.get("/Type")) != "/ObjStm":
            raise PdfOpenError("Contêiner não é um /ObjStm.")
        start, stop = span.stream
        if not pdf.is_encrypted and stream.read_raw_bytes() != doc.data[start:stop]:
            raise PdfOpenError("Divergência na identificação do contêiner.")
        decoded = stream.read_bytes()
        first, count = int(stream.First), int(stream.N)
        header = decoded[:first].split()
        if not 0 <= entry.index < count or len(header) != count * 2:
            raise PdfOpenError("Índice /ObjStm inconsistente.")
        i = 2 * entry.index
        begin = first + int(header[i + 1])
        end = first + int(header[i + 3]) if i + 3 < len(header) else len(decoded)
        if int(header[i]) != entry.number or not first <= begin < end <= len(decoded):
            raise PdfOpenError("O /ObjStm não confirma a entrada.")
        return decoded[begin:end], span.start, pdf.get_warnings()


def entry_view(doc, section_id, slot):
    if not 0 <= section_id < len(doc.raw.sections):
        raise KeyError(section_id)
    section = doc.raw.sections[section_id]
    if not 0 <= slot < len(section.entries):
        raise KeyError(slot)
    entry = section.entries[slot]
    notes = []
    result = {"num": entry.number, "gen": entry.generation, "revision": section.revision,
              "xref": section.offset, "offset": None, "notes": notes, "physical": False,
              "has_stream": False, "status": entry.change, "section": section_id}
    if entry.kind == "f":
        notes.append(f"Entrada livre. Próximo número livre: {entry.offset}. Não é um deslocamento.")
        return result
    if entry.kind == "c":
        notes.append(f"ObjStm {entry.container}, índice {entry.index}. Objeto derivado, sem posição física individual.")
        try:
            data, result["offset"], warnings = _compressed(doc, section, entry)
            notes.extend(warnings)
        except Exception as exc:
            notes.append(f"Conteúdo não confirmado: {exc}")
            return result
    elif entry.kind == "n":
        result["offset"] = entry.offset
        span = doc.span(entry.number, entry.generation, section_id)
        if not span:
            notes.append("Limites físicos não confirmados. Consulte o HEX. Não foi usada outra versão.")
            return result
        result["physical"] = True
        result["has_stream"] = bool(span.stream)
        data = doc.data[span.start:span.end]
        if span.stream:
            result["stream_range"] = span.stream
    else:
        notes.append("Tipo de entrada não reconhecido.")
        return result
    result.update({"size": len(data), "hashes": hashes(data),
                   "text": data[:65536].decode("latin1"),
                   "hex": _hexdump(data, entry.offset)})
    if len(data) > 65536:
        notes.append("Prévia limitada a 64 KiB; hashes do conteúdo inteiro.")
    return result


def physical_map(doc):
    zones, problems, seen = [], [], set()
    data = doc.data

    def add(start, end, label):
        if 0 <= start < end <= len(data):
            zones.append((start, end, label))

    if doc.raw.header_offset is not None:
        pos = doc.raw.header_offset
        add(pos, pos + 5 + len(doc.raw.version), "Cabeçalho")
    for section in doc.raw.sections:
        add(section.offset, section.end, f"XREF {section.kind} e trailer")
        entries = doc.raw.at_revision(section.revision) if section.revision else {}
        for e in section.entries:
            if e.kind != "n" or e.offset in seen:
                continue
            try:
                span = object_span(data, e, entries)
            except Exception as exc:
                problems.append(f"{e.number} {e.generation} em {e.offset}: {exc}")
                continue
            seen.add(e.offset)
            label = f"Objeto {e.number} {e.generation}"
            if span.stream:
                start, stop = span.stream
                add(span.start, start, label)
                add(start, stop, f"Stream {e.number} {e.generation}")
                add(stop, span.end, f"Fim de {label}")
            else:
                add(span.start, span.end, label)
    last = 0
    for match in TERMINATOR.finditer(data):
        add(match.start(), match.end(), "startxref / %%EOF")
        last = match.end()
    if last:
        add(last, len(data), "Após o último %%EOF")
    result, unlisted = [], []

    def gap(start, end):
        if end <= start:
            return
        label = "Não classificado" if data[start:end].strip() else "Espaçamento"
        result.append([start, end, label])
        for m in HEADER.finditer(data, start, end):
            unlisted.append({"Byte": m.start(), "Objeto possível": f"{int(m[1])} {int(m[2])}"})

    cursor = 0
    for start, end, label in sorted(zones):
        gap(cursor, start)
        result.append([start, end, label])
        cursor = max(cursor, end)
    gap(cursor, len(data))

    # Separar candidatos sem entrada de objetos indexados, mas não alcançáveis.
    roots = _refs_in(doc.pdf.trailer)
    reachable = set()
    while roots:
        key = roots.pop()
        if key not in reachable:
            reachable.add(key)
            roots.update(doc.outgoing.get(key, ()))
    detached = []
    for key in sorted(set(doc.by_id) - reachable):
        obj = doc.by_id[key]
        if isinstance(obj, pikepdf.Stream) and str(obj.get("/Type")) in ("/XRef", "/ObjStm"):
            continue
        detached.append(f"{key[0]} {key[1]} · {_kind(obj)}")
    return {"Faixas [início, fim exclusivo, tipo]": result,
            "Bytes posteriores ao último EOF": len(data) - last if last else None,
            "Possíveis objetos sem XREF": unlisted,
            "Sem caminho a partir do trailer interpretado": detached, "Avisos": problems,
            "Critério": "Índices físicos e referências da revisão ativa. Sobreposições são possíveis. "
                        "Marcadores e objetos não alcançados são indícios, inclusive em arquivos linearizados."}


def _snapshot(data, password, objects=True):
    """Abre o prefixo isoladamente, sem recorrer à versão final nem reparar."""
    with pikepdf.open(io.BytesIO(data), password=password, attempt_recovery=False,
                      inherit_page_attributes=False) as pdf:
        info = pdf.trailer.get("/Info")
        xmp = pdf.Root.get("/Metadata")
        meta = {"Páginas": len(pdf.pages), "Info": {str(k): str(v) for k, v in info.items()} if info else {},
                "ID": [bytes(value).hex() for value in pdf.trailer.get("/ID", [])]}
        if isinstance(xmp, pikepdf.Stream):
            try:
                blob = xmp.read_bytes()
                meta["XMP"] = blob.decode("utf-8-sig", "replace")
                meta["XMP SHA-256"] = hashlib.sha256(blob).hexdigest()
            except Exception as exc:
                meta["Erro XMP"] = str(exc)
        index = {}
        if objects:
            for obj in pdf.objects:
                if not isinstance(obj, pikepdf.Object) or not obj.is_indirect:
                    continue
                number, gen = obj.objgen
                row = {"Tipo": _kind(obj)}
                index[f"{number} {gen}"] = row
                try:
                    source = obj.stream_dict if isinstance(obj, pikepdf.Stream) else obj
                    body = source.unparse(resolved=True)
                    row["Objeto ou dicionário"] = body[:4096].decode("latin1")
                    row["SHA-256 da representação"] = hashlib.sha256(body).hexdigest()
                    if isinstance(obj, pikepdf.Stream):
                        row["SHA-256 antes dos filtros"] = hashlib.sha256(obj.read_raw_bytes()).hexdigest()
                        try:
                            blob = obj.read_bytes()
                            row["SHA-256 decodificado"] = hashlib.sha256(blob).hexdigest()
                            if str(obj.get("/Subtype")) != "/Image" and b"\0" not in blob[:2048]:
                                row["Conteúdo (prévia)"] = blob[:2048].decode("latin1")
                        except Exception:
                            row["Decodificação"] = "Indisponível; comparação antes dos filtros."
                except Exception as exc:
                    row["Erro"] = str(exc)
        meta["Avisos do leitor"] = pdf.get_warnings()
        return meta, index


def compare(a, b):
    """a e b: (rótulo, bytes, senha). A senha nunca integra o relatório."""
    left, right = [], []
    for target, (label, data, password) in zip((left, right), (a, b)):
        try:
            meta, index = _snapshot(data, password)
        except Exception as exc:
            raise PdfOpenError(f"{label}: leitura estrita indisponível ({exc}).") from exc
        target.extend([{"Nome": label, **hashes(data), **meta}, index])
    before, after = left[1], right[1]
    changes = {}
    for key in sorted(before.keys() | after.keys(), key=lambda s: tuple(map(int, s.split()))):
        if before.get(key) != after.get(key):
            changes[key] = {"Antes": before.get(key), "Depois": after.get(key)}
    return {"Antes": left[0], "Depois": right[0], "Alterações por objeto": changes,
            "Método": "Comparação lógica por número/geração. Dicionários normalizados (prévia 4096 bytes), "
                      "streams após eventual descriptografia (prévia textual 2048 bytes). Hashes integrais. "
                      "Renumeração pode produzir diferenças sem mudança visual."}


def compare_revisions(doc, a, b):
    def side(rev):
        return f"Revisão {rev}", revision(doc, rev), doc.password
    return compare(side(a), side(b))


def timeline(doc):
    history = {}
    for rev, end in doc.raw.ends.items():
        prefix = doc.data[:end]
        record = {"Fim exclusivo": end, **hashes(prefix)}
        try:
            record.update(_snapshot(prefix, doc.password, objects=False)[0])
        except Exception as exc:
            record["Leitura estrita incompleta"] = str(exc)
        history[f"Revisão {rev}"] = record
    return {"Metadados por revisão": history, "Critério": "Prefixos até %%EOF e a quebra de linha, "
            "não datas de edição comprovadas. XMP apresentado como texto UTF-8."}


ANALYSES = {
    "identity": ("Integridade", identity),
    "map": ("Mapa físico", physical_map),
    "timeline": ("Revisões", timeline),
    "signatures": ("Assinaturas digitais", inspect_signatures),
    "inventory": ("Inventário", inspect_inventory),
    "visual": ("Indícios visuais e motores", inspect_visual),
}


def report(doc):
    result = {"Gerado em UTC": datetime.now(timezone.utc).isoformat(),
              "Versões": {name: version(name) for name in ("pikepdf", "pyHanko", "PyMuPDF", "Pillow")},
              "Método": "Leitura local. XREFs físicas por /Prev e /XRefStm; prefixos sem regravação. "
                        "Análises lógicas na versão ativa. Indícios não comprovam adulteração.",
              "Reconstrução pelo qpdf": doc.recovered, "XREF": doc.stored_report()}
    for title, analyze in ANALYSES.values():
        try:
            result[title] = analyze(doc)
        except Exception as exc:
            result[title] = {"Análise incompleta": str(exc)}
    result["Avisos de interpretação"] = doc.warnings + doc.pdf.get_warnings()
    return result
