"""Leitor de ZIP e dos documentos que usam ZIP (DOCX, XLSX, PPTX, ODF, EPUB, APK).

Percorre as entradas na ordem física, confere cada uma com o diretório central e com o CRC-32.
Do documento, mostra autor, datas e programa, lidos das propriedades descomprimidas.
"""

from __future__ import annotations

import struct
import zlib
from xml.parsers import expat

from forensics.binary_map import fmt
from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.readers.base import MAX_REGIONS, Box, Walker, flags, moment, opened, plural, size_text, text_of
from forensics.binary_map.source import ByteSource

CRC_BUDGET = 256 * 1024 * 1024
PROPS_LIMIT = 1024 * 1024
MAX_ENTRIES = 200_000

METHODS = {0: "sem compressão", 1: "Shrink", 6: "Implode", 8: "Deflate", 9: "Deflate64", 12: "BZIP2", 14: "LZMA", 93: "Zstandard", 95: "XZ", 96: "JPEG", 98: "PPMd", 99: "AES"}
_SYSTEMS = {0: "MS-DOS/Windows", 3: "Unix", 7: "Macintosh", 10: "Windows NTFS", 11: "MVS", 14: "VFAT", 19: "macOS"}
_FLAGS = ((1, "cifrado"), (8, "tamanhos depois dos dados"), (0x40, "cifra forte"), (0x800, "nome em UTF-8"), (0x2000, "cabeçalho mascarado"))
_EXTRA = {0x0001: "ZIP64", 0x000A: "Datas NTFS", 0x5455: "Datas Unix", 0x5855: "Datas Info-ZIP", 0x7875: "Dono Unix", 0x7075: "Nome em UTF-8", 0x6375: "Comentário em UTF-8",
          0x9901: "Cifra AES", 0xCAFE: "Marca JAR", 0xA220: "Reserva da Microsoft", 0xD935: "Alinhamento do Android", 0x7855: "Dono Info-ZIP"}
_PROPS = {
    "creator": "Autor", "lastModifiedBy": "Salvo por último por", "created": "Criado em", "modified": "Modificado em", "lastPrinted": "Impresso em", "revision": "Revisão",
    "title": "Título", "subject": "Assunto", "description": "Comentários", "keywords": "Palavras-chave", "category": "Categoria", "language": "Idioma",
    "Application": "Programa", "AppVersion": "Versão do programa", "Company": "Empresa", "Manager": "Gerente", "Template": "Modelo", "TotalTime": "Minutos de edição",
    "Pages": "Páginas", "Words": "Palavras", "Slides": "Slides", "generator": "Programa", "initial-creator": "Autor", "creation-date": "Criado em", "date": "Modificado em",
    "editing-cycles": "Revisão", "editing-duration": "Tempo de edição", "printed-by": "Impresso por",
}
_PARTS = {"docProps/core.xml", "docProps/app.xml", "meta.xml"}


def dos_time(date: int, time: int) -> str:
    if not date:
        return "não informada"
    return f"{date & 31:02d}/{(date >> 5) & 15:02d}/{(date >> 9) + 1980} {time >> 11:02d}:{(time >> 5) & 63:02d}:{(time & 31) * 2:02d}"


def document_kind(found: set[str], mime: str) -> str:
    if "[Content_Types].xml" in found:
        for lead, name in (("word/", "DOCX"), ("xl/", "XLSX"), ("ppt/", "PPTX"), ("visio/", "VSDX")):
            if any(item.startswith(lead) for item in found):
                return name
        return "OOXML"
    for lead, name in (("application/vnd.oasis.opendocument.text", "ODT"), ("application/vnd.oasis.opendocument.spreadsheet", "ODS"),
                       ("application/vnd.oasis.opendocument.presentation", "ODP"), ("application/epub+zip", "EPUB")):
        if mime.startswith(lead):
            return name
    if "AndroidManifest.xml" in found:
        return "APK"
    return "JAR" if "META-INF/MANIFEST.MF" in found else "ZIP"


def read_zip(src: ByteSource, builder: MapBuilder) -> None:
    with opened(src) as data:
        _Zip(data, src.size, builder, "ZIP", "PKWARE APPNOTE").run()


class _Zip(Walker):
    def run(self) -> None:
        root = self.root
        self.central: dict[int, dict] = {}
        self.locals: dict[int, dict] = {}
        self.names: set[str] = set()
        self.mime = ""
        self.props: list[tuple[str, str, str]] = []
        self.checked = 0
        self.unchecked = 0
        self.bad: list[tuple[int, int]] = []
        self.plan()
        self.document()
        end_seen = False
        while root.pos < self.size:
            sign = self.d[root.pos : root.pos + 4]
            if sign == b"PK\x03\x04" and root.pos + 30 <= self.size:
                self.local(root)
            elif sign == b"PK\x01\x02" and root.pos + 46 <= self.size:
                self.directory(root)
            elif sign == b"PK\x05\x06" and root.pos + 22 <= self.size:
                self.ending(root)
                end_seen = True
                if self.d.find(b"PK\x03\x04", root.pos) < 0 and self.d.find(b"PK\x05\x06", root.pos) < 0:
                    break
            elif sign == b"PK\x06\x06" and root.pos + 56 <= self.size:
                self.ending64(root)
            elif sign == b"PK\x06\x07" and root.pos + 20 <= self.size:
                box = root.box("locator64", "Localizador ZIP64", root.pos + 20)
                box.tag("sign", "Assinatura", 4, lambda raw: raw.hex(" ").upper())
                box.num("disk", "Disco", "I")
                box.num("where", "Posição do fim ZIP64", "Q")
                box.num("disks", "Discos", "I")
                box.close()
            else:
                stop = self.next(root.pos + 1)
                first = not self.locals and root.pos == 0
                self.stray(root, stop, "antes da primeira entrada ZIP" if first else "entre as entradas do ZIP", "GEN_UNREFERENCED",
                           causes=["programa de autoextração", "dados anexados no começo"] if first else ["resto de entrada retirada", "dados escondidos entre entradas", "alinhamento de outro programa"])
        if end_seen:
            self.tail("do ZIP")
        else:
            root.note("GEN_SIZE", "medium", "ZIP sem o registro de fim", max(0, self.size - 22), self.size, ["arquivo cortado", "cópia interrompida"])
        self.report()

    def next(self, pos: int) -> int:
        found = [at for at in (self.d.find(sign, pos) for sign in (b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06", b"PK\x06\x06")) if at >= 0]
        return min(found, default=self.size)

    def plan(self) -> None:
        """Lê o diretório central antes, para saber o tamanho das entradas que só o informam depois dos dados."""
        end = self.d.rfind(b"PK\x05\x06")
        if end < 0 or end + 22 > self.size:
            return
        size, where = struct.unpack("<II", self.d[end + 12 : end + 20])
        locator = end - 20
        stop = end
        if locator >= 0 and self.d[locator : locator + 4] == b"PK\x06\x07":
            place = self.d.rfind(b"PK\x06\x06", 0, locator)
            if place >= 0 and place + 56 <= self.size:
                size, where = struct.unpack("<QQ", self.d[place + 40 : place + 56])
                stop = place
        pos = stop - size
        # Bytes no começo do arquivo, como em autoextraível, deslocam todas as posições.
        self.shift = pos - where if pos >= 0 else 0
        while 0 <= pos <= stop - 46 and self.d[pos : pos + 4] == b"PK\x01\x02" and len(self.central) < MAX_ENTRIES:
            entry = self.central_fields(pos)
            self.central[entry["where"] + self.shift] = entry
            pos = entry["end"]

    shift = 0

    def document(self) -> None:
        """Propriedades do documento no topo da árvore, antes das entradas."""
        for at, entry in self.central.items():
            name = self.name(entry["raw"], entry["flags"])
            if (name in _PARTS or name == "mimetype") and not entry["flags"] & 1 and entry["method"] in (0, 8) and 0 <= at and self.d[at : at + 4] == b"PK\x03\x04" and at + 30 <= self.size:
                names, extra = struct.unpack("<2H", self.d[at + 26 : at + 30])
                start = at + 30 + names + extra
                raw = self.d[start : min(self.size, start + min(entry["packed"], PROPS_LIMIT))]
                if entry["method"] == 8:
                    try:
                        raw = zlib.decompressobj(-15).decompress(raw, PROPS_LIMIT)
                    except zlib.error:
                        continue
                if name == "mimetype":
                    self.mime = raw.decode("ascii", "replace").strip()
                else:
                    self.properties(name, raw)
        if self.props:
            group = self.b.add(self.root.id, "properties", "Propriedades do documento", "bin_list", [], view="derived", category="metadata", display=plural(len(self.props), "campo", "campos"),
                               spec_ref="ECMA-376", help="Lidas do conteúdo descomprimido. Por isso não têm posição própria nos bytes do arquivo.")
            for part, label, value in self.props:
                self.b.add(group, "property", label, "bin_text", [], view="derived", category="metadata", display=value, help=f"De {part}.", spec_ref="ECMA-376")
            self.b.summary["document"] = {label: value for _part, label, value in self.props}

    def central_fields(self, pos: int) -> dict:
        v = struct.unpack("<4s6H3I5H2I", self.d[pos : pos + 46])
        names, extra, note = v[10:13]
        raw = self.d[pos + 46 : pos + 46 + names]
        entry = {"at": pos, "flags": v[3], "method": v[4], "time": v[5], "date": v[6], "crc": v[7], "packed": v[8], "size": v[9], "where": v[16],
                 "raw": raw, "end": pos + 46 + names + extra + note, "seen": False}
        big = self.zip64(self.d[pos + 46 + names : pos + 46 + names + extra], [entry["size"], entry["packed"], entry["where"]])
        entry["size"], entry["packed"], entry["where"] = big
        return entry

    @staticmethod
    def zip64(extra: bytes, values: list[int]) -> list[int]:
        pos = 0
        while pos + 4 <= len(extra):
            code, size = struct.unpack_from("<HH", extra, pos)
            if code == 1:
                at = pos + 4
                for i, value in enumerate(values):
                    if value == 0xFFFFFFFF and at + 8 <= min(len(extra), pos + 4 + size):
                        values[i] = struct.unpack_from("<Q", extra, at)[0]
                        at += 8
            pos += 4 + size
        return values

    @staticmethod
    def name(raw: bytes, bits: int) -> str:
        if bits & 0x800:
            return raw.decode("utf-8", "replace")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("cp437", "replace")

    def common(self, box: Box) -> None:
        box.num("need", "Versão mínima", "H", lambda v: fmt.dec((v & 255) / 10))
        box.num("flags", "Opções", "H", flags(_FLAGS, 4))
        box.num("method", "Compressão", "H", lambda v: f"{v} · {METHODS.get(v, 'não catalogada')}")
        box.text("time", "Data e hora", 4, lambda v: dos_time(*reversed(struct.unpack("<HH", v))), "Hora local do computador que compactou, em passos de 2 segundos.", category="metadata")
        box.num("crc", "CRC-32", "I", lambda v: f"{v:08X}", category="crc")
        box.num("packed", "Tamanho comprimido", "I", lambda v: "no campo ZIP64" if v == 0xFFFFFFFF else size_text(v))
        box.num("size", "Tamanho original", "I", lambda v: "no campo ZIP64" if v == 0xFFFFFFFF else size_text(v))
        box.num("names", "Tamanho do nome", "H", size_text)
        box.num("extra", "Tamanho dos extras", "H", size_text)

    def extras(self, box: Box, end: int, central: bool) -> None:
        while box.pos + 4 <= end:
            code, size = struct.unpack("<HH", self.d[box.pos : box.pos + 4])
            stop = box.pos + 4 + size
            if stop > end:
                break
            body = self.d[box.pos + 4 : stop]
            box.text("extra", _EXTRA.get(code, f"Extra {code:04X}"), 4 + size, lambda _raw, c=code, b=body: self.extra(c, b, central), category="metadata")
        box.data("Extras", end, "field", category="metadata")

    @staticmethod
    def extra(code: int, raw: bytes, central: bool) -> str:
        if code == 0x5455 and raw:
            found, at = [], 1
            for bit, word in ((1, "modificado"), (2, "acessado"), (4, "criado")):
                if raw[0] & bit and at + 4 <= len(raw) and (bit == 1 or not central):
                    found.append(f"{word} {moment(struct.unpack_from('<i', raw, at)[0])}")
                    at += 4
            return ", ".join(found) or size_text(len(raw))
        if code == 0x000A and len(raw) >= 32 and struct.unpack_from("<HH", raw, 4) == (1, 24):
            return ", ".join(f"{word} {moment(value / 1e7, 1601)}" for word, value in zip(("modificado", "acessado", "criado"), struct.unpack_from("<QQQ", raw, 8)))
        if code == 0x7875 and len(raw) >= 3:
            owner = int.from_bytes(raw[2 : 2 + raw[1]], "little")
            at = 2 + raw[1]
            return f"usuário {owner}, grupo {int.from_bytes(raw[at + 1 : at + 1 + raw[at]], 'little') if at < len(raw) else '?'}"
        if code == 1:
            return ", ".join(fmt.num(v[0]) for v in struct.iter_unpack("<Q", raw[: len(raw) // 8 * 8]))
        if code == 0x9901 and len(raw) >= 7:
            return f"AES de {({1: 128, 2: 192, 3: 256}).get(raw[4], '?')} bits, {METHODS.get(raw[5] | raw[6] << 8, 'compressão não catalogada')}"
        return size_text(len(raw))

    def local(self, root: Box) -> None:
        d, start = self.d, root.pos
        v = struct.unpack("<4s5H3I2H", d[start : start + 30])
        bits, method, time, date, crc, packed, size, names, extra = v[2:11]
        raw = d[start + 30 : start + 30 + names]
        name = self.name(raw, bits)
        size, packed = self.zip64(d[start + 30 + names : start + 30 + names + extra], [size, packed])
        body = min(self.size, start + 30 + names + extra)
        listed = self.central.get(start)
        late = bool(bits & 8) and not packed
        if late:
            packed = listed["packed"] if listed else self.unlisted(body)
        stop = body + packed
        short = stop > self.size
        stop = min(stop, self.size)
        tail = 0
        if bits & 8 and not short:
            tail = self.descriptor(stop, packed, listed)
        box = root.box("entry", name or "(sem nome)", stop + tail, "bin_block")
        kept = {"flags": bits, "method": method, "time": time, "date": date, "crc": crc, "packed": packed, "size": size, "raw": raw, "id": box.id, "late": bool(bits & 8)}
        self.locals[start] = kept
        self.names.add(name)
        many = len(self.locals) > MAX_REGIONS
        before, self.quiet = self.quiet, self.quiet or many
        kind = "pasta" if name.endswith("/") else METHODS.get(method, f"método {method}")
        original = listed["size"] if listed else size
        shown = f"{size_text(original)} · {kind}" + (", cifrado" if bits & 1 else "") + ("" if listed else " · fora do diretório central")
        if self.detailed():
            box.tag("sign", "Assinatura", 4, lambda v: v.hex(" ").upper())
            self.common(box)
            box.text("name", "Nome", names, lambda v: self.name(v, bits))
            self.extras(box, body, False)
            box.data("Dados comprimidos" if method else "Dados", stop)
            if tail:
                foot = box.box("descriptor", "Tamanhos depois dos dados", stop + tail)
                if d[stop : stop + 4] == b"PK\x07\x08":
                    foot.tag("sign", "Assinatura", 4, lambda v: v.hex(" ").upper())
                wide = "Q" if foot.end - foot.pos >= 20 else "I"
                foot.num("crc", "CRC-32", "I", lambda v: f"{v:08X}", category="crc")
                foot.num("packed", "Tamanho comprimido", wide, size_text)
                foot.num("size", "Tamanho original", wide, size_text)
                foot.close()
            box.close(shown)
        else:
            self.b.update(box.id, display=shown, status="opaque")
            self.paint(start, stop + tail, "opaque")
        self.quiet = before
        if many:
            self.paint(start, stop + tail, "opaque")
        if short:
            box.note("GEN_SIZE", "high", f"Entrada passa do fim do arquivo: faltam {size_text(body + packed - self.size)}", causes=["arquivo cortado", "tamanho alterado"])
        elif not bits & 1:
            self.verify(box, method, body, stop, listed["crc"] if listed else crc, original, bits & 8 and not listed)

    def unlisted(self, pos: int) -> int:
        """Entrada sem tamanho e fora do diretório: vai até a marca seguinte."""
        marks = [at for at in (self.d.find(s, pos) for s in (b"PK\x07\x08", b"PK\x03\x04", b"PK\x01\x02")) if at >= 0]
        return min(marks, default=self.size) - pos

    def descriptor(self, pos: int, packed: int, listed: dict | None) -> int:
        lead = 4 if self.d[pos : pos + 4] == b"PK\x07\x08" else 0
        for size, code in ((20, "<Q"), (12, "<I")):
            at = pos + lead + 4
            if pos + lead + size <= self.size and struct.unpack(code, self.d[at : at + struct.calcsize(code)])[0] == packed and (lead or listed):
                if size == 20 and self.d[pos + lead + 12 : pos + lead + 14] == b"PK":
                    continue
                return lead + size
        return 0

    def verify(self, box: Box, method: int, start: int, stop: int, crc: int, size: int, unknown: bool) -> None:
        """Confere o CRC-32 do conteúdo. O total descomprimido tem limite, contra arquivo-bomba."""
        if method not in (0, 8) or unknown or self.checked + min(size, CRC_BUDGET + 1) > CRC_BUDGET:
            self.unchecked += 1
            return
        engine = zlib.decompressobj(-15) if method == 8 else None
        value = total = 0
        failed = False
        try:
            for pos in range(start, stop, 1 << 20):
                piece = self.d[pos : min(stop, pos + (1 << 20))]
                while piece:
                    out = engine.decompress(piece, 1 << 22) if engine else piece
                    piece = engine.unconsumed_tail if engine else b""
                    value = zlib.crc32(out, value)
                    total += len(out)
                    if total > size:
                        break
                if total > size:
                    break
        except zlib.error:
            failed = True
        self.checked += total
        if failed or total != size or value != crc:
            self.bad.append((start, max(1, stop - start)))
            self.b.update(box.id, has_finding=True)

    def properties(self, part: str, raw: bytes) -> None:
        """Propriedades do documento. Entidades não são aceitas: o conteúdo é de terceiros."""
        stack: list[str] = []
        text: list[str] = []
        parser = expat.ParserCreate(namespace_separator=" ")

        def start(name, _attrs):
            stack.append(name.rsplit(" ", 1)[-1])
            text.clear()

        def end(_name):
            key = stack.pop()
            value = text_of("".join(text).encode())
            text.clear()
            if key in _PROPS and value and len(self.props) < 100:
                self.props.append((part, _PROPS[key], value))

        def entity(*_args):
            raise ValueError("entidade")

        parser.StartElementHandler, parser.EndElementHandler = start, end
        parser.CharacterDataHandler = text.append
        parser.EntityDeclHandler = entity
        try:
            parser.Parse(raw, True)
        except (expat.ExpatError, ValueError):
            return

    def directory(self, root: Box) -> None:
        """Diretório central inteiro num item."""
        start = root.pos
        box = Box(self, self.add(root.id, "directory", "Diretório central", "bin_list", start, self.size, category="page",
                                 help="Lista oficial das entradas. É por ela que os programas abrem o arquivo."), start, self.size)
        count = 0
        while box.pos + 46 <= self.size and self.d[box.pos : box.pos + 4] == b"PK\x01\x02":
            entry = self.central_fields(box.pos)
            stop = entry["end"]
            if stop > self.size:
                break
            count += 1
            name = self.name(entry["raw"], entry["flags"])
            item = box.box("central", name or "(sem nome)", stop, category="crc")
            shown = f"posição {fmt.num(entry['where'])} · {size_text(entry['size'])}"
            known = self.central.get(entry["where"] + self.shift)
            if known:
                known["id"] = item.id
            if self.detailed():
                names, extra, note = struct.unpack("<3H", self.d[item.pos + 28 : item.pos + 34])
                item.tag("sign", "Assinatura", 4, lambda v: v.hex(" ").upper())
                item.num("made", "Feito por", "H", lambda v: f"versão {fmt.dec((v & 255) / 10)}, {_SYSTEMS.get(v >> 8, f'sistema {v >> 8}')}")
                self.common(item)
                item.num("note", "Tamanho do comentário", "H", size_text)
                item.num("disk", "Disco", "H")
                item.num("internal", "Atributos internos", "H", lambda v: f"0x{v:04X}")
                item.num("external", "Atributos externos", "I", lambda v: f"0x{v:08X}")
                item.num("where", "Posição da entrada", "I", lambda v: f"{fmt.num(v)} (0x{v:X})")
                item.text("name", "Nome", names, lambda v, e=entry: self.name(v, e["flags"]))
                self.extras(item, item.pos + extra, True)
                item.text("comment", "Comentário", note)
                item.close(shown)
            else:
                self.b.update(item.id, display=shown)
                self.paint(item.start, stop)
        if not count:
            box.pos = start + 4
        root.kids.append((start, box.pos))
        root.pos = box.pos
        box.close(plural(count, "entrada", "entradas"), box.pos)

    def ending(self, root: Box) -> None:
        size = struct.unpack("<H", self.d[root.pos + 20 : root.pos + 22])[0]
        box = root.box("end", "Fim do ZIP", min(self.size, root.pos + 22 + size), help="Registro final: diz onde está o diretório central.")
        box.tag("sign", "Assinatura", 4, lambda v: v.hex(" ").upper())
        box.num("disk", "Disco", "H")
        box.num("start", "Disco do diretório", "H")
        box.num("here", "Entradas neste disco", "H")
        self.declared = box.num("total", "Total de entradas", "H")
        box.num("size", "Tamanho do diretório", "I", size_text)
        box.num("where", "Posição do diretório", "I", lambda v: f"{fmt.num(v)} (0x{v:X})")
        box.num("note", "Tamanho do comentário", "H", size_text)
        box.text("comment", "Comentário", box.end - box.pos)
        box.close(plural(self.declared or 0, "entrada", "entradas"))

    declared: int | None = None

    def ending64(self, root: Box) -> None:
        size = struct.unpack("<Q", self.d[root.pos + 4 : root.pos + 12])[0]
        box = root.box("end64", "Fim ZIP64", min(self.size, root.pos + 12 + max(44, size)))
        box.tag("sign", "Assinatura", 4, lambda v: v.hex(" ").upper())
        for key, label, code in (("size", "Tamanho", "Q"), ("made", "Feito por", "H"), ("need", "Versão mínima", "H"), ("disk", "Disco", "I"), ("start", "Disco do diretório", "I"),
                                 ("here", "Entradas neste disco", "Q"), ("total", "Total de entradas", "Q"), ("bytes", "Tamanho do diretório", "Q"), ("where", "Posição do diretório", "Q")):
            box.num(key, label, code)
        box.data("Extensão")
        box.close()

    def report(self) -> None:
        b = self.b
        if self.bad:
            b.finding("GEN_CHECKSUM", "high", f"Conteúdo de {plural(len(self.bad), 'entrada', 'entradas')} não confere com o CRC-32 ou o tamanho declarado", [list(x) for x in self.bad[:200]],
                      causes=["conteúdo alterado depois de compactado", "erro de cópia"])
        missing = [at for at in self.locals if at not in self.central]
        if missing and self.central:
            b.finding("GEN_UNREFERENCED", "medium", f"{plural(len(missing), 'entrada não consta', 'entradas não constam')} no diretório central",
                      [[at, 30] for at in missing[:200]], causes=["entrada retirada ou substituída sem refazer o arquivo", "junção de arquivos"])
            for at in missing[:200]:
                b.update(self.locals[at]["id"], has_finding=True)
        lost = [e for at, e in self.central.items() if at not in self.locals]
        if lost:
            b.finding("GEN_POINTER", "medium", f"{plural(len(lost), 'entrada', 'entradas')} do diretório central não {'aponta' if len(lost) == 1 else 'apontam'} para uma entrada do arquivo",
                      [[e["at"], 46] for e in lost[:200]], causes=["bytes inseridos ou removidos", "arquivo cortado no começo"])
        labels = {"raw": "nome", "method": "compressão", "date": "data", "time": "hora", "crc": "CRC-32", "size": "tamanho original", "packed": "tamanho comprimido"}
        odd: dict[str, list[int]] = {}
        for at, here in self.locals.items():
            there = self.central.get(at)
            for key, label in labels.items():
                if there and here[key] != there[key] and not (here["late"] and key in ("crc", "size", "packed")):
                    odd.setdefault(label, []).append(at)
        if odd:
            places = sorted({at for found in odd.values() for at in found})
            b.finding("GEN_FIELD", "medium", f"{plural(len(places), 'entrada difere', 'entradas diferem')} do diretório central em: {', '.join(odd)}",
                      [[at, 30] for at in places[:200]], causes=["edição só de um dos cabeçalhos", "programa gerador com defeito"])
        kind = document_kind(self.names, self.mime)
        b.summary.update(format_label=kind, entries=len(self.locals), crc_unchecked=self.unchecked)
        b.update(self.root.id, label=kind)
        about = {label: value for _part, label, value in self.props}
        extra = [about[key] for key in ("Autor", "Programa") if key in about]
        self.finish(" · ".join([plural(len(self.locals), "entrada", "entradas"), *extra]))
