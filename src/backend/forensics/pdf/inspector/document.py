"""Leitura estrutural de PDF.

O modelo segue a especificação pública do PDF (catálogo, páginas, fontes,
imagens, streams e referências). Não reproduz o programa Windows.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field

import pikepdf
from PIL import Image

from forensics.pdf.inspector.images import render_png
from forensics.pdf.inspector.inline import parse_inline_images
from forensics.pdf.inspector.rawfile import RawPdf, inspect_raw, object_span

GLOSSARY = {
    "/Type": "Tipo do objeto",
    "/Subtype": "Subtipo",
    "/Filter": "Filtro aplicado ao stream",
    "/Length": "Tamanho do stream, em bytes",
    "/Root": "Catálogo do documento",
    "/Info": "Informações do documento",
    "/Encrypt": "Dicionário de criptografia",
    "/Size": "Próximo número de objeto",
    "/Pages": "Raiz da árvore de páginas",
    "/Kids": "Filhos na árvore",
    "/Count": "Quantidade",
    "/Parent": "Pai na árvore",
    "/Contents": "Stream de conteúdo da página",
    "/Resources": "Recursos da página",
    "/MediaBox": "Caixa da página, em pontos",
    "/CropBox": "Caixa visível da página",
    "/Font": "Fontes",
    "/XObject": "Objetos externos, inclusive imagens",
    "/Width": "Largura",
    "/Height": "Altura",
    "/ColorSpace": "Espaço de cor",
    "/BitsPerComponent": "Bits por componente",
    "/BaseFont": "Nome da fonte",
    "/Annots": "Anotações",
    "/Outlines": "Sumário",
    "/Metadata": "Metadados",
}

HEX_LIMIT = 65536
TEXT_LIMIT = 100000
INHERIT_NOTE = (
    "Leitura: atributos de página herdados (Resources, MediaBox, CropBox, Rotate) "
    "aparecem na página mesmo quando, no arquivo, estão só no pai. "
    "O trecho gravado do objeto não recebe essa herança."
)

# Nomes e efeitos publicados na especificação do PDF. Não vêm do texto de ajuda do programa original.
OPERATORS = {
    "q": "Salva o estado gráfico",
    "Q": "Restaura o estado gráfico",
    "cm": "Concatena a matriz de transformação",
    "m": "Começa um subcaminho",
    "l": "Acrescenta um segmento de reta",
    "c": "Acrescenta uma curva de Bézier",
    "v": "Acrescenta uma curva com o ponto atual como primeiro controle",
    "y": "Acrescenta uma curva com o ponto final como segundo controle",
    "h": "Fecha o subcaminho",
    "re": "Acrescenta um retângulo",
    "S": "Traça o caminho",
    "s": "Fecha e traça o caminho",
    "f": "Preenche o caminho",
    "F": "Preenche o caminho",
    "f*": "Preenche o caminho pela regra par-ímpar",
    "B": "Preenche e traça",
    "B*": "Preenche pela regra par-ímpar e traça",
    "b": "Fecha, preenche e traça",
    "b*": "Fecha, preenche pela regra par-ímpar e traça",
    "n": "Encerra o caminho sem pintar",
    "W": "Define o caminho como recorte",
    "W*": "Define o caminho como recorte par-ímpar",
    "BT": "Começa um objeto de texto",
    "ET": "Termina um objeto de texto",
    "Tc": "Define o espaçamento entre caracteres",
    "Tw": "Define o espaçamento entre palavras",
    "Tz": "Define a escala horizontal do texto",
    "TL": "Define a entrelinha",
    "Tf": "Define a fonte e o tamanho",
    "Tr": "Define o modo de renderização do texto",
    "Ts": "Define a subida ou descida do texto",
    "Td": "Move o ponto de texto",
    "TD": "Move o ponto de texto e define a entrelinha",
    "Tm": "Define a matriz de texto",
    "T*": "Vai para a linha seguinte",
    "Tj": "Mostra uma string",
    "TJ": "Mostra um array de strings",
    "'": "Vai para a linha seguinte e mostra uma string",
    '"': "Define espaçamentos, vai para a linha seguinte e mostra uma string",
    "Do": "Desenha um XObject",
    "rg": "Define a cor de preenchimento RGB",
    "RG": "Define a cor de traço RGB",
    "g": "Define a cor de preenchimento cinza",
    "G": "Define a cor de traço cinza",
    "k": "Define a cor de preenchimento CMYK",
    "K": "Define a cor de traço CMYK",
    "w": "Define a espessura do traço",
    "J": "Define o acabamento das pontas",
    "j": "Define a junção dos cantos",
    "M": "Define o limite de mitra",
    "d": "Define o padrão tracejado",
    "gs": "Aplica um estado gráfico nomeado",
    "cs": "Define o espaço de cor de preenchimento",
    "CS": "Define o espaço de cor de traço",
    "sc": "Define a cor de preenchimento",
    "SC": "Define a cor de traço",
    "scn": "Define a cor de preenchimento, inclusive padrão",
    "SCN": "Define a cor de traço, inclusive padrão",
}


class PdfOpenError(Exception):
    pass


def _key(objgen) -> tuple[int, int]:
    return int(objgen[0]), int(objgen[1])


def _children(obj):
    if isinstance(obj, pikepdf.Array):
        return list(obj)
    if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
        try:
            return list(obj.values())
        except Exception:
            return []
    return []


def _refs_in(obj) -> set[tuple[int, int]]:
    found: set[tuple[int, int]] = set()
    # Referências indiretas são folhas aqui. Objetos diretos formam uma
    # árvore; os wrappers temporários do pikepdf podem reutilizar id().
    stack = [obj]
    while stack:
        current = stack.pop()
        for child in _children(current):
            if isinstance(child, pikepdf.Object) and child.is_indirect:
                found.add(_key(child.objgen))
            else:
                stack.append(child)
    return found


def _kind(obj) -> str:
    if isinstance(obj, pikepdf.Stream):
        subtype = obj.get("/Subtype") or obj.get("/Type")
        if str(subtype) == "/Image":
            return "imagem"
        if str(obj.get("/Type")) == "/Page":
            return "página"
        return "stream"
    if isinstance(obj, pikepdf.Dictionary):
        kind = obj.get("/Type")
        return str(kind)[1:].lower() if kind else "dicionário"
    if isinstance(obj, pikepdf.Array):
        return "array"
    if isinstance(obj, pikepdf.String):
        return "string"
    if isinstance(obj, pikepdf.Name):
        return "nome"
    if isinstance(obj, bool):
        return "bool"
    if isinstance(obj, int):
        return "inteiro"
    if isinstance(obj, float):
        return "real"
    return type(obj).__name__


def _brief(value, depth: int = 0) -> str:
    if isinstance(value, pikepdf.Object) and value.is_indirect:
        num, gen = _key(value.objgen)
        return f"{num} {gen} R"
    if isinstance(value, pikepdf.Name):
        return str(value)
    if isinstance(value, pikepdf.String):
        text = str(value)
        return text if len(text) <= 180 else text[:180] + "…"
    if isinstance(value, pikepdf.Array):
        if depth >= 2:
            return f"[array {len(value)}]"
        inner = " ".join(_brief(item, depth + 1) for item in list(value)[:12])
        if len(value) > 12:
            inner += " …"
        return f"[{inner}]"
    if isinstance(value, pikepdf.Dictionary) and not isinstance(value, pikepdf.Stream):
        if depth >= 1:
            return f"<<dicionário {len(value)}>>"
        return _dictionary_text(value, depth + 1)
    if isinstance(value, pikepdf.Stream):
        return f"<<stream {value.get('/Type', '')}>>".replace("  ", " ")
    return str(value)


def _dictionary_text(obj, depth: int = 0) -> str:
    lines = ["<<"]
    for key, value in obj.items():
        if isinstance(obj, pikepdf.Stream) and str(key) == "/Length":
            continue
        rendered = _brief(value, depth)
        note = GLOSSARY.get(str(key))
        suffix = f"    % {note}" if note else ""
        lines.append(f"  {key} {rendered}{suffix}")
    lines.append(">>")
    if isinstance(obj, pikepdf.Stream):
        lines.append("stream")
        lines.append("…")
        lines.append("endstream")
    return "\n".join(lines)


def _hexdump(data: bytes, base=0) -> str:
    chunk = data[:HEX_LIMIT]
    lines = []
    for offset in range(0, len(chunk), 16):
        part = chunk[offset : offset + 16]
        hexpart = " ".join(f"{byte:02x}" for byte in part)
        ascii_part = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in part)
        lines.append(f"{base + offset:08x}  {hexpart:<47}  {ascii_part}")
    if len(data) > HEX_LIMIT:
        lines.append(
            f"… a vista mostra {HEX_LIMIT} de {len(data)} bytes. Salvar grava o trecho inteiro."
        )
    return "\n".join(lines)


def _encryption_method(encrypt) -> str:
    try:
        version = int(encrypt.get("/V", 0) or 0)
    except (TypeError, ValueError):
        version = 0
    length = encrypt.get("/Length")
    if version <= 1:
        return "RC4 40 bit"
    if version == 2:
        return f"RC4 {length or 128} bit"
    if version >= 5:
        return "AES 256 bit"
    stream_filter = encrypt.get("/StmF")
    filters = encrypt.get("/CF")
    if filters is not None and stream_filter is not None and stream_filter in filters:
        method = str(filters[stream_filter].get("/CFM", ""))
        if method == "/AESV2":
            return "AES 128 bit"
        if method == "/AESV3":
            return "AES 256 bit"
        if method == "/V2":
            return f"RC4 {length or 128} bit"
        if method:
            return method[1:]
    return f"criptografia V={version}"


def _png_from_samples(width: int, height: int, colorspace: str, bits: int, raw: bytes, image_mask: bool) -> bytes:
    channels = 1 if image_mask else {"/DeviceGray": 1, "/DeviceRGB": 3, "/DeviceCMYK": 4}.get(colorspace)
    if channels is None or width <= 0 or height <= 0 or bits not in {1, 8}:
        raise PdfOpenError(
            f"Sem pré-visualização para {width}×{height}, {bits} bits, espaço {colorspace or 'desconhecido'}."
        )
    if bits == 1:
        row_bytes = (width * channels + 7) // 8
        expected = row_bytes * height
        if len(raw) < expected:
            raise PdfOpenError("Os bytes da imagem estão incompletos.")
        rows = []
        for row in range(height):
            piece = raw[row * row_bytes : (row + 1) * row_bytes]
            bits_row = "".join(f"{byte:08b}" for byte in piece)
            rows.append(bytes(255 if bit == "1" else 0 for bit in bits_row[: width * channels]))
        mode = "L"
        raw = b"".join(rows)
        channels = 1
    else:
        expected = width * height * channels
        if len(raw) < expected:
            raise PdfOpenError("Os bytes da imagem estão incompletos.")
        mode = {1: "L", 3: "RGB", 4: "CMYK"}[channels]
    pil = Image.frombytes(mode, (width, height), raw[: width * height * channels])
    if pil.mode == "CMYK":
        pil = pil.convert("RGB")
    output = io.BytesIO()
    pil.save(output, format="PNG")
    return output.getvalue()


@dataclass
class Document:
    pdf: pikepdf.Pdf
    filename: str
    file_size: int
    data: bytes
    raw: RawPdf
    warnings: list[str]
    recovered: bool
    password: str = field(default="", repr=False)
    exports: list[dict] = field(default_factory=list)
    by_id: dict[tuple[int, int], pikepdf.Object] = field(default_factory=dict)
    outgoing: dict[tuple[int, int], set[tuple[int, int]]] = field(default_factory=dict)
    incoming: dict[tuple[int, int], set[tuple[int, int]]] = field(default_factory=dict)
    pages: list[tuple[int, tuple[int, int] | None]] = field(default_factory=list)
    fonts: list[dict] = field(default_factory=list)
    images: list[dict] = field(default_factory=list)
    offsets: dict[tuple[int, int], int] = field(default_factory=dict)
    inline_images: list[dict] = field(default_factory=list)
    structure: list[dict] = field(default_factory=list)
    page_notes: dict[int, list[dict]] = field(default_factory=dict)

    @classmethod
    def open_bytes(cls, data: bytes, filename: str, password: str = "") -> "Document":
        raw = inspect_raw(data)
        warnings = list(raw.warnings)
        warnings.append(INHERIT_NOTE)
        pdf, recovered, prefix_cut, failure = _open_pdf(data, raw.header_offset, password)
        if pdf is None:
            raise PdfOpenError(f"Não foi possível abrir o PDF: {failure}")
        if prefix_cut:
            warnings.append(
                f"A leitura começou no cabeçalho, no deslocamento {raw.header_offset}, "
                "porque o arquivo inteiro não abriu. A vista Gravada inclui o prefixo."
            )
        if recovered:
            reason = re.sub(r"stream <_io\.BytesIO object at 0x[0-9a-fA-F]+>", "arquivo", failure)
            warnings.append(
                "A abertura sem reparo falhou"
                + (f" ({reason})" if reason else "")
                + ". A árvore e a xref interpretada usam a reconstrução do qpdf. "
                "Nada foi gravado de volta no arquivo. A vista Gravada mostra a tabela como ela está."
            )
        _collect_reader_warnings(pdf, warnings)
        document = cls(
            pdf=pdf,
            filename=filename,
            file_size=len(data),
            data=data,
            raw=raw,
            warnings=warnings,
            recovered=recovered,
            password=password,
        )
        document._index()
        return document

    def close(self) -> None:
        self.password = ""
        self.pdf.close()

    def _index(self) -> None:
        for obj in self.pdf.objects:
            try:
                key = _key(obj.objgen)
            except Exception:
                continue
            self.by_id[key] = obj
            refs = _refs_in(obj)
            refs.discard(key)
            self.outgoing[key] = refs
        incoming: dict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
        for source, targets in self.outgoing.items():
            for target in targets:
                incoming[target].add(source)
        self.incoming = incoming

        for index, page in enumerate(self.pdf.pages):
            key = _key(page.objgen) if page.is_indirect else None
            self.pages.append((index, key))
            self._collect_page(index, page)
        self._collect_structure()
        self._compare_xref()
        self.offsets = self.raw.active_offsets()
        for (num, gen), offset in sorted(self.offsets.items()):
            if offset >= len(self.data):
                self.warnings.append(
                    f"Objeto {num} {gen} aponta para o deslocamento {offset}, fora do arquivo de {len(self.data)} bytes."
                )

    def _collect_page(self, index: int, page) -> None:
        seen: set[tuple[int, int]] = set()
        self._walk_resources(page.get("/Resources"), index, f"Página {index + 1}", seen)
        for stream in _page_streams(page):
            self._inline_from_stream(stream, index, f"Página {index + 1}")
        notes = []
        annots = page.get("/Annots")
        if isinstance(annots, pikepdf.Array):
            for annot in annots:
                label = _annot_label(annot)
                notes.append(self._ref_node(annot, label, "annotation"))
        if notes:
            self.page_notes[index] = notes

    def _walk_resources(self, resources, index: int, path: str, seen: set[tuple[int, int]]) -> None:
        if not isinstance(resources, pikepdf.Dictionary):
            return
        fonts = resources.get("/Font") or {}
        for name, font in fonts.items():
            key = _key(font.objgen) if isinstance(font, pikepdf.Object) and font.is_indirect else None
            base = ""
            try:
                base = str(font.get("/BaseFont", ""))
            except Exception:
                base = ""
            self.fonts.append(
                {
                    "page": index + 1,
                    "name": str(name),
                    "base": base[1:] if base.startswith("/") else base,
                    "num": None if key is None else key[0],
                    "gen": None if key is None else key[1],
                    "path": f"{path} {name}",
                }
            )
        xobjects = resources.get("/XObject") or {}
        for name, obj in xobjects.items():
            key = _key(obj.objgen) if isinstance(obj, pikepdf.Object) and obj.is_indirect else None
            try:
                subtype = str(obj.get("/Subtype", ""))
            except Exception:
                subtype = ""
            if subtype == "/Form" and key is not None and key in seen:
                self.warnings.append(f"{path} {name} repete um formulário já visitado; a descida parou para não entrar em ciclo.")
                continue
            if subtype == "/Form" and key is not None:
                seen.add(key)
            if subtype == "/Image":
                self._add_image(obj, index, f"{path} {name}", str(name), "imagem")
                self._add_mask(obj, index, f"{path} {name}")
            elif subtype == "/Form":
                self._walk_resources(obj.get("/Resources"), index, f"{path} {name}", seen)
                self._inline_from_stream(obj, index, f"{path} {name}")

    def _add_image(self, obj, index: int, path: str, name: str, role: str) -> None:
        key = _key(obj.objgen) if isinstance(obj, pikepdf.Object) and obj.is_indirect else None
        self.images.append(
            {
                "page": index + 1,
                "name": name,
                "path": path,
                "role": role,
                "width": _int_or_none(obj.get("/Width")),
                "height": _int_or_none(obj.get("/Height")),
                "num": None if key is None else key[0],
                "gen": None if key is None else key[1],
                "inline": None,
            }
        )

    def _add_mask(self, obj, index: int, path: str) -> None:
        for key_name in ("/SMask", "/Mask"):
            mask = obj.get(key_name)
            if isinstance(mask, pikepdf.Stream) and str(mask.get("/Subtype", "")) == "/Image":
                self._add_image(mask, index, f"{path} {key_name}", key_name, "máscara")
            elif key_name == "/Mask" and isinstance(mask, pikepdf.Array):
                self.warnings.append(f"{path} tem máscara por chave de cor. A miniatura tenta aplicá-la; o stream gravado não muda.")

    def _inline_from_stream(self, stream, index: int, path: str) -> None:
        if not isinstance(stream, pikepdf.Stream):
            return
        try:
            data = stream.read_bytes()
        except Exception as exc:
            self.warnings.append(f"{path}: o stream não pôde ser decodificado para procurar imagens inline ({exc}).")
            return
        for found in parse_inline_images(data):
            if found.warning:
                self.warnings.append(f"{path}, imagem inline {len(self.inline_images) + 1}: {found.warning}")
            item = {
                "page": index + 1,
                "name": f"inline {len(self.inline_images) + 1}",
                "path": f"{path} inline {len(self.inline_images) + 1}",
                "role": "inline",
                "width": found.entries.get("Width"),
                "height": found.entries.get("Height"),
                "num": None,
                "gen": None,
                "inline": len(self.inline_images),
            }
            self.inline_images.append(
                {
                    "entries": found.entries,
                    "stored": found.stored,
                    "decoded": found.decoded,
                    "warning": found.warning,
                }
            )
            self.images.append(item)

    def _collect_structure(self) -> None:
        root = self.pdf.trailer.get("/Root")
        if not isinstance(root, pikepdf.Dictionary):
            return
        outlines = root.get("/Outlines")
        if outlines is not None:
            nodes = self._outline_nodes(outlines, set(), 0)
            self.structure.append({"label": "Sumário", "kind": "group", "children": nodes or [self._ref_node(outlines, "Outlines", "object")]})
        form = root.get("/AcroForm")
        if isinstance(form, pikepdf.Dictionary):
            fields = self._field_nodes(form.get("/Fields"), set(), 0, "")
            self.structure.append({"label": "Formulário", "kind": "group", "children": fields or [self._ref_node(form, "AcroForm", "object")]})
        layers = root.get("/OCProperties")
        if isinstance(layers, pikepdf.Dictionary):
            self.structure.append({"label": "Camadas", "kind": "group", "children": self._layer_nodes(layers)})
        for name, label in (("/Metadata", "Metadata"), ("/StructTreeRoot", "Structure"), ("/Names", "Names")):
            child = root.get(name)
            if child is not None:
                self.structure.append(self._ref_node(child, label, "object"))

    def _outline_nodes(self, obj, seen: set[tuple[int, int]], depth: int) -> list[dict]:
        if depth > 200:
            self.warnings.append("O sumário passou de 200 níveis e a vista parou nesse ponto.")
            return []
        first = obj.get("/First") if isinstance(obj, pikepdf.Dictionary) and "/Title" not in obj else obj
        nodes = []
        while isinstance(first, pikepdf.Dictionary):
            if first.is_indirect:
                key = _key(first.objgen)
                if key in seen:
                    self.warnings.append(f"O sumário repete o objeto {key[0]} {key[1]}. A descida parou.")
                    break
                seen.add(key)
            title = str(first.get("/Title", "(sem título)"))
            dest = _destination_text(first)
            label = f"Sumário: {title}" + (f" → {dest}" if dest else "")
            children = []
            if first.get("/First") is not None:
                children = self._outline_nodes(first, seen, depth + 1)
            nodes.append(self._ref_node(first, label, "outline", children=children))
            first = first.get("/Next")
        return nodes

    def _field_nodes(self, fields, seen: set[tuple[int, int]], depth: int, parent: str) -> list[dict]:
        if fields is None:
            return []
        if depth > 200:
            self.warnings.append("O formulário passou de 200 níveis e a vista parou nesse ponto.")
            return []
        nodes = []
        for field in fields:
            if not isinstance(field, pikepdf.Dictionary):
                continue
            if field.is_indirect:
                key = _key(field.objgen)
                if key in seen:
                    self.warnings.append(f"O formulário repete o objeto {key[0]} {key[1]}. A descida parou.")
                    continue
                seen.add(key)
            name = str(field.get("/T", "")) or "(sem nome)"
            full = f"{parent}.{name}" if parent else name
            kind = str(field.get("/FT", "") or "")
            value = field.get("/V")
            shown = "" if value is None else " = " + _brief(value)
            kids = field.get("/Kids")
            children = self._field_nodes(kids, seen, depth + 1, full) if isinstance(kids, pikepdf.Array) else []
            nodes.append(self._ref_node(field, f"Campo {full} {kind}{shown}".rstrip(), "field", children=children))
        return nodes

    def _layer_nodes(self, layers) -> list[dict]:
        default = layers.get("/D") if isinstance(layers, pikepdf.Dictionary) else None
        on_ids = set()
        off_ids = set()
        if isinstance(default, pikepdf.Dictionary):
            for group in default.get("/ON") or []:
                if isinstance(group, pikepdf.Object) and group.is_indirect:
                    on_ids.add(_key(group.objgen))
            for group in default.get("/OFF") or []:
                if isinstance(group, pikepdf.Object) and group.is_indirect:
                    off_ids.add(_key(group.objgen))
        order = default.get("/Order") if isinstance(default, pikepdf.Dictionary) else None
        if isinstance(order, pikepdf.Array):
            return self._layer_order(order, on_ids, off_ids, set(), 0)
        nodes = []
        for group in layers.get("/OCGs") or []:
            nodes.append(self._layer_node(group, on_ids, off_ids))
        return nodes

    def _layer_order(self, order, on_ids, off_ids, seen, depth: int) -> list[dict]:
        if depth > 200:
            self.warnings.append("A ordem das camadas passou de 200 níveis e a vista parou nesse ponto.")
            return []
        nodes = []
        for item in order:
            if isinstance(item, pikepdf.Array):
                nodes.append({"label": "Grupo de camadas", "kind": "group", "children": self._layer_order(item, on_ids, off_ids, seen, depth + 1)})
            else:
                if isinstance(item, pikepdf.Object) and item.is_indirect:
                    key = _key(item.objgen)
                    if key in seen:
                        self.warnings.append(f"A camada {key[0]} {key[1]} se repete na ordem.")
                        continue
                    seen.add(key)
                nodes.append(self._layer_node(item, on_ids, off_ids))
        return nodes

    def _layer_node(self, group, on_ids, off_ids) -> dict:
        name = str(group.get("/Name", "(sem nome)")) if isinstance(group, pikepdf.Dictionary) else str(group)
        state = ""
        if isinstance(group, pikepdf.Object) and group.is_indirect:
            key = _key(group.objgen)
            if key in on_ids:
                state = " ligada"
            elif key in off_ids:
                state = " desligada"
        return self._ref_node(group, f"Camada {name}{state}", "layer")

    def _compare_xref(self) -> None:
        sections = self.raw.sections
        if not sections or any(not s.complete for s in sections):
            return
        stored = {(e.number, e.generation) for e in self.raw.active.values() if e.kind in ("n", "c")}
        interpreted = set(self.by_id)
        for num, gen in sorted(interpreted - stored):
            self.warnings.append(f"Objeto {num} {gen} está na leitura e não está na cadeia XREF física ativa.")
        for num, gen in sorted(stored - interpreted):
            self.warnings.append(f"Objeto {num} {gen} está na cadeia XREF física ativa e a leitura não o abriu.")

    def summary(self) -> dict:
        info = {}
        try:
            for key, value in self.pdf.docinfo.items():
                info[str(key)[1:]] = str(value)
        except Exception:
            info = {}
        return {
            "filename": self.filename,
            "file_size": self.file_size,
            "pdf_version": str(self.pdf.pdf_version),
            "pages": len(self.pages),
            "objects": len(self.by_id),
            "encrypted": bool(self.pdf.is_encrypted),
            "info": info,
        }

    def security(self) -> dict:
        encrypt = self.pdf.trailer.get("/Encrypt")
        if encrypt is None and not self.pdf.is_encrypted:
            return {"encrypted": False, "method": "Sem segurança"}
        method = "Criptografado"
        key_bits = None
        if encrypt is not None:
            method = _encryption_method(encrypt)
            length = encrypt.get("/Length")
            if length is not None:
                try:
                    key_bits = int(length)
                except (TypeError, ValueError):
                    key_bits = None
            elif "40" in method:
                key_bits = 40
            elif "256" in method:
                key_bits = 256
            elif "128" in method:
                key_bits = 128
        return {
            "encrypted": True,
            "method": method,
            "key_bits": key_bits,
        }

    def tree(self) -> dict:
        page_nodes = [
            {
                "id": f"page:{index}",
                "label": f"Página {index + 1}",
                "kind": "page",
                "page": index,
            }
            for index, _key in self.pages
        ]
        font_nodes = [
            {
                "id": f"font:{item['page']}:{item['path']}",
                "label": f"{item['path']} {item['base']}".strip(),
                "kind": "font",
                "num": item["num"],
                "gen": item["gen"],
            }
            for item in self.fonts
        ]
        image_nodes = [
            {
                "id": f"image:{item['path']}:{item['inline']}",
                "label": f"{item['path']} {item['role']} {item['width']}×{item['height']}",
                "kind": "image",
                "num": item["num"],
                "gen": item["gen"],
                "inline": item["inline"],
                "page": item["page"] - 1,
            }
            for item in self.images
        ]
        return {
            "id": "root",
            "label": self.filename,
            "children": [
                {"id": "properties", "label": "Propriedades", "kind": "properties"},
                {"id": "security", "label": "Segurança", "kind": "security"},
                {"id": "pages", "label": f"Páginas ({len(self.pages)})", "kind": "group", "children": page_nodes},
                {"id": "fonts", "label": f"Fontes ({len(self.fonts)})", "kind": "group", "children": font_nodes},
                {"id": "images", "label": f"Imagens ({len(self.images)})", "kind": "group", "children": image_nodes},
                {"id": "xref", "label": f"Objetos ({len(self.by_id)})", "kind": "xref"},
            ],
        }

    def xref(self) -> list[dict]:
        rows = []
        for key in sorted(self.by_id):
            obj = self.by_id[key]
            rows.append(
                {
                    "num": key[0],
                    "gen": key[1],
                    "kind": _kind(obj),
                    "used_by": len(self.incoming.get(key, ())),
                }
            )
        return rows

    def object_view(self, num: int, gen: int) -> dict:
        key = (num, gen)
        obj = self.by_id.get(key)
        stored = self.stored_bytes(num, gen)
        notes = []
        if obj is None:
            if stored is None:
                raise KeyError(key)
            notes.append("Este objeto está na xref gravada e a leitura não o reconstruiu. Abaixo está o trecho do arquivo.")
            return {
                "num": num,
                "gen": gen,
                "kind": "só no arquivo",
                "text": "A leitura não reconstruiu este objeto.",
                "described": "",
                "stream": None,
                "hex": None,
                "content": None,
                "tokens": [],
                "is_image": False,
                "refs_to": [],
                "refs_from": [],
                "notes": notes,
                "file_offset": self.offsets.get(key),
                "stored_hex": _hexdump(stored, self.offsets[key]),
                "stored_length": len(stored),
            }
        text = _dictionary_text(obj) if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)) else str(obj)
        if len(text) > TEXT_LIMIT:
            text = text[:TEXT_LIMIT] + f"\n… a vista mostra {TEXT_LIMIT} caracteres. O objeto continua inteiro na leitura."
        described = _with_glossary(text)
        stream_info = None
        content = None
        hex_text = None
        is_image = isinstance(obj, pikepdf.Stream) and str(obj.get("/Subtype", "")) == "/Image"
        if isinstance(obj, pikepdf.Stream):
            try:
                raw_stream = self.raw_stream_bytes(num, gen)
            except Exception as exc:
                raw_stream = None
                notes.append(f"Os bytes gravados do stream não puderam ser lidos: {exc}")
            try:
                decoded = obj.read_bytes()
            except Exception as exc:
                decoded = b""
                stream_info = f"Não foi possível decodificar o stream: {exc}"
            physical_size = len(raw_stream) if raw_stream is not None else "indisponível"
            stream_info = stream_info or (
                f"Stream decodificado: {len(decoded)} bytes. Físico: {physical_size}. Filtro: {obj.get('/Filter', 'nenhum')}."
            )
            if raw_stream is not None and raw_stream != decoded:
                notes.append(
                    "HEX mostra a interpretação do leitor, não os bytes físicos (filtros ou cifra). "
                    "Salvar stream gravado entrega os bytes do arquivo; salvar stream decodificado entrega a interpretação."
                )
            hex_text = _hexdump(decoded)
            if not is_image:
                content = decoded[:TEXT_LIMIT].decode("latin1", errors="replace")
                if len(decoded) > TEXT_LIMIT:
                    content += f"\n… a vista mostra {TEXT_LIMIT} de {len(decoded)} bytes."
                if decoded and not _looks_textual(decoded):
                    notes.append("Este stream tem bytes binários. A marcação dos comandos vale para a parte textual.")
            if is_image:
                try:
                    _png, image_notes = self._cached_png(num, gen)
                    notes.extend(image_notes)
                except Exception as exc:
                    notes.append(f"A miniatura não foi gerada: {exc}")
        if stored is None:
            notes.append(
                "A xref gravada não informa um deslocamento solto para este objeto. "
                "Ele pode estar comprimido numa xref em stream ou num stream de objetos. "
                "O que aparece aqui é a leitura."
            )
        return {
            "num": num,
            "gen": gen,
            "kind": _kind(obj),
            "text": text,
            "described": described,
            "stream": stream_info,
            "hex": hex_text,
            "content": content,
            "tokens": tokenize_content(content) if content else [],
            "is_image": is_image,
            "refs_to": [_ref_row(item, self) for item in sorted(self.outgoing.get(key, ()))],
            "refs_from": [_ref_row(item, self) for item in sorted(self.incoming.get(key, ()))],
            "notes": notes,
            "file_offset": self.offsets.get(key),
            "stored_hex": None if stored is None else _hexdump(stored, self.offsets[key]),
            "stored_length": None if stored is None else len(stored),
        }

    def hierarchy(self) -> dict:
        root = self.pdf.trailer.get("/Root")
        pages = [self._page_node(index, key, self.pdf.pages[index]) for index, key in self.pages]
        catalog_children = [{"label": "Pages", "kind": "group", "children": pages}, *self.structure]
        info = self.pdf.trailer.get("/Info")
        encrypt = self.pdf.trailer.get("/Encrypt")
        trailer_children = [self._ref_node(root, "Catalog", "object", children=catalog_children)]
        if info is not None:
            trailer_children.append(self._ref_node(info, "Info", "object"))
        if encrypt is not None:
            trailer_children.append(self._ref_node(encrypt, "Encrypt", "object"))
        return {"label": "Trailer", "kind": "trailer", "children": trailer_children}

    def _page_node(self, index: int, key, page) -> dict:
        children = []
        for stream in _page_streams(page):
            children.append(self._ref_node(stream, "Contents", "page", page=index))
        resource_children = self._resource_tree(page.get("/Resources"), f"Página {index + 1}", set())
        if resource_children:
            children.append({"label": "Resources", "kind": "group", "children": resource_children})
        children.extend(self._inline_nodes(f"Página {index + 1}"))
        children.extend(self.page_notes.get(index, []))
        node = self._ref_node(page, f"Page {index + 1}", "page", page=index)
        node["children"] = children
        if key is not None:
            node["num"], node["gen"] = key
        return node

    def _resource_tree(self, resources, path: str, seen: set[tuple[int, int]]) -> list[dict]:
        if not isinstance(resources, pikepdf.Dictionary):
            return []
        nodes = []
        for name, font in (resources.get("/Font") or {}).items():
            nodes.append(self._ref_node(font, f"Font {name}", "font"))
        for name, obj in (resources.get("/XObject") or {}).items():
            key = _key(obj.objgen) if isinstance(obj, pikepdf.Object) and obj.is_indirect else None
            try:
                subtype = str(obj.get("/Subtype", ""))
            except Exception:
                subtype = ""
            if subtype == "/Form" and key is not None and key in seen:
                nodes.append({"label": f"XObject {name} (ciclo)", "kind": "object"})
                continue
            if subtype == "/Form" and key is not None:
                seen.add(key)
            kind = "image" if subtype == "/Image" else "object"
            node = self._ref_node(obj, f"XObject {name}", kind)
            nested = []
            if subtype == "/Form":
                nested.extend(self._resource_tree(obj.get("/Resources"), f"{path} {name}", seen))
                nested.extend(self._inline_nodes(f"{path} {name}"))
            if subtype == "/Image":
                for mask_name in ("/SMask", "/Mask"):
                    mask = obj.get(mask_name)
                    if isinstance(mask, pikepdf.Stream) and str(mask.get("/Subtype", "")) == "/Image":
                        nested.append(self._ref_node(mask, f"Máscara {mask_name}", "image"))
            if nested:
                node["children"] = nested
            nodes.append(node)
        return nodes

    def _inline_nodes(self, path: str) -> list[dict]:
        prefix = path + " inline "
        nodes = []
        for item in self.images:
            if item["inline"] is None or not item["path"].startswith(prefix):
                continue
            if " inline " in item["path"][len(prefix) :]:
                continue
            nodes.append(
                {
                    "label": item["path"],
                    "kind": "image",
                    "inline": item["inline"],
                    "page": item["page"] - 1,
                }
            )
        return nodes

    def _ref_node(self, obj, label: str, kind: str, **extra) -> dict:
        node = {"label": label, "kind": kind, **extra}
        if isinstance(obj, pikepdf.Object) and obj.is_indirect:
            num, gen = _key(obj.objgen)
            node["num"] = num
            node["gen"] = gen
            node["label"] = f"{label}    {num} {gen} obj"
        return node

    def page_detail(self, index: int) -> dict:
        text = self.page_content(index)
        tokens = [] if text.startswith("00000000") or text.startswith("Não") or text.startswith("Página sem") else tokenize_content(text)
        return {"content": text, "tokens": tokens}

    def page_content(self, index: int) -> str:
        if index < 0 or index >= len(self.pages):
            raise KeyError(index)
        page = self.pdf.pages[index]
        contents = page.get("/Contents")
        if contents is None:
            return "Página sem stream de conteúdo."
        streams = contents if isinstance(contents, pikepdf.Array) else [contents]
        chunks = []
        for stream in streams:
            try:
                chunks.append(stream.read_bytes())
            except Exception as exc:
                return f"Não foi possível ler o conteúdo da página: {exc}"
        data = b"\n".join(chunks)
        note = ""
        if data and not _looks_textual(data):
            note = "Aviso: este stream tem bytes binários. A marcação dos comandos vale para a parte textual.\n"
        text = data[:TEXT_LIMIT].decode("latin1", errors="replace")
        if len(data) > TEXT_LIMIT:
            text += f"\n… a vista mostra {TEXT_LIMIT} de {len(data)} bytes. A busca percorre o stream inteiro."
        return note + text

    def search(self, query: str) -> list[dict]:
        text_needle = query.casefold().strip()
        if not text_needle:
            return []
        byte_needles = _byte_needles(query)
        hits = []
        for key in sorted(self.by_id):
            obj = self.by_id[key]
            layers: list[tuple[str, bytes]] = []
            text = _dictionary_text(obj) if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)) else str(obj)
            layers.append(("dicionário", text.encode("utf-8", errors="replace")))
            if isinstance(obj, pikepdf.Stream):
                try:
                    layers.append(("stream decodificado", obj.read_bytes()))
                except Exception:
                    pass
                try:
                    layers.append(("stream gravado", self.raw_stream_bytes(*key)))
                except Exception:
                    pass
            for where, blob in layers:
                found = _match_offsets(blob, text_needle, byte_needles)
                if not found:
                    continue
                offset = found[0]
                snippet = blob[max(0, offset - 24) : offset + 80].decode("latin1", errors="replace").replace("\n", " ")
                hits.append(
                    {
                        "num": key[0],
                        "gen": key[1],
                        "kind": _kind(obj),
                        "where": where,
                        "count": len(found),
                        "snippet": snippet,
                    }
                )
        file_hits = _match_offsets(self.data, text_needle, byte_needles)
        if file_hits:
            offset = file_hits[0]
            snippet = self.data[max(0, offset - 24) : offset + 80].decode("latin1", errors="replace").replace("\n", " ")
            hits.append(
                {
                    "num": None,
                    "gen": None,
                    "kind": "arquivo gravado",
                    "where": f"deslocamento {offset}",
                    "count": len(file_hits),
                    "snippet": snippet,
                }
            )
        return hits

    def stored_report(self) -> dict:
        rows = []
        groups = []
        for index, section in enumerate(self.raw.sections):
            groups.append({
                "id": index, "offset": section.offset, "revision": section.revision,
                "kind": "stream" if section.kind == "stream" else "tabela",
                "role": section.role, "prev": section.prev, "supplement": section.supplement,
                "trailer": section.trailer, "complete": section.complete,
                "count": len(section.entries), "start": len(rows),
            })
            for slot, entry in enumerate(section.entries):
                rows.append(
                    {
                        "number": entry.number,
                        "generation": entry.generation,
                        "offset": entry.offset if entry.kind == "n" else None,
                        "next_free": entry.offset if entry.kind == "f" else None,
                        "kind": {"n": "em uso", "f": "livre", "c": "comprimido"}.get(entry.kind, entry.kind),
                        "section": index, "slot": slot, "container": entry.container,
                        "index": entry.index, "change": entry.change,
                        "active": self.raw.active.get(entry.number) is entry,
                    }
                )
        return {
            "header_offset": self.raw.header_offset,
            "version": self.raw.version,
            "startxrefs": self.raw.startxrefs,
            "eof": self.raw.eof_offsets,
            "recovered": self.recovered,
            "sections": groups,
            "ends": self.raw.ends,
            "linearized": self.raw.linearized,
            "rows": rows,
        }

    def span(self, num, gen, section=None):
        if section is None:
            entry = self.raw.active.get(num)
            entries = self.raw.active
        else:
            if not 0 <= section < len(self.raw.sections):
                raise KeyError(section)
            group = self.raw.sections[section]
            matches = [e for e in group.entries if (e.number, e.generation) == (num, gen)]
            if len(matches) != 1:
                raise PdfOpenError("Entrada ausente ou ambígua nesta XREF.")
            entry = matches[0]
            entries = self.raw.at_revision(group.revision) if group.revision else {}
        if not entry or entry.generation != gen or entry.kind != "n":
            return None
        try:
            span = object_span(self.data, entry, entries)
            rev = self.raw.sections[entry.section].revision
            if span.end > self.raw.ends.get(rev, len(self.data)):
                raise ValueError("objeto além do fim da revisão")
            return span
        except Exception as exc:
            warning = f"Objeto {num} {gen}, byte {entry.offset}: limites não confirmados ({exc})."
            if warning not in self.warnings:
                self.warnings.append(warning)
            return None

    def stored_bytes(self, num: int, gen: int, section=None) -> bytes | None:
        span = self.span(num, gen, section)
        return self.data[span.start:span.end] if span else None

    def raw_stream_bytes(self, num: int, gen: int, section=None) -> bytes:
        span = self.span(num, gen, section)
        if not span or not span.stream:
            raise PdfOpenError("Stream físico não confirmado. Examine o HEX do arquivo.")
        start, end = span.stream
        return self.data[start:end]

    def decoded_stream_bytes(self, num: int, gen: int) -> bytes:
        obj = self.by_id.get((num, gen))
        if not isinstance(obj, pikepdf.Stream):
            raise PdfOpenError("Este objeto não é um stream.")
        return obj.read_bytes()

    def object_text(self, num: int, gen: int) -> str:
        return self.object_view(num, gen).get("text") or ""

    def image_bytes(self, num: int, gen: int) -> tuple[bytes, str]:
        png, _notes = self._cached_png(num, gen)
        return png, "image/png"

    def _cached_png(self, num: int, gen: int) -> tuple[bytes, list[str]]:
        key = (num, gen)
        cached = getattr(self, "_png_cache", None)
        if cached is None:
            self._png_cache = {}
            cached = self._png_cache
        if key not in cached:
            obj = self.by_id.get(key)
            if not isinstance(obj, pikepdf.Stream):
                raise KeyError(key)
            try:
                cached[key] = render_png(obj)
            except Exception as exc:
                space = str(obj.get("/ColorSpace", ""))
                bits = int(obj.get("/BitsPerComponent", 8) or 8)
                cached[key] = (
                    _png_from_samples(
                        int(obj.get("/Width", 0) or 0),
                        int(obj.get("/Height", 0) or 0),
                        space,
                        bits,
                        obj.read_bytes(),
                        bool(obj.get("/ImageMask", False)),
                    ),
                    [f"O decodificador principal falhou ({exc}). A miniatura usa as amostras declaradas."],
                )
        return cached[key]

    def inline_view(self, index: int) -> dict:
        if index < 0 or index >= len(self.inline_images):
            raise KeyError(index)
        item = self.inline_images[index]
        notes = ["Imagem inline extraída do conteúdo decodificado. Seus bytes são derivados, não um intervalo físico do PDF."]
        if item.get("warning"):
            notes.append(item["warning"])
        try:
            self.inline_png(index)
            notes.extend(item.get("notes") or [])
        except Exception as exc:
            notes.append(f"A miniatura da imagem inline não foi gerada: {exc}")
        stored = item.get("stored") or b""
        return {
            "inline": index,
            "kind": "imagem inline",
            "width": item["entries"].get("Width"),
            "height": item["entries"].get("Height"),
            "entries": {str(key): str(value) for key, value in item["entries"].items()},
            "notes": notes,
            "stored_hex": _hexdump(stored),
            "stored_length": len(stored),
            "is_image": True,
        }

    def inline_png(self, index: int) -> bytes:
        item = self.inline_images[index]
        if "png" in item:
            return item["png"]
        temp = pikepdf.Pdf.new()
        stream = _inline_stream(temp, item)
        try:
            png, notes = render_png(stream)
        except Exception as exc:
            raw = item["decoded"] if item["decoded"] is not None else item["stored"]
            space = str(item["entries"].get("ColorSpace") or "DeviceGray")
            if not space.startswith("/"):
                space = "/" + space
            png = _png_from_samples(
                int(item["entries"].get("Width") or 0),
                int(item["entries"].get("Height") or 0),
                space,
                int(item["entries"].get("BitsPerComponent") or (1 if item["entries"].get("ImageMask") else 8)),
                raw,
                bool(item["entries"].get("ImageMask")),
            )
            notes = [f"O decodificador principal falhou ({exc}). A miniatura usa as amostras declaradas."]
        item["png"] = png
        item["notes"] = notes
        return png

    def inline_stored(self, index: int) -> bytes:
        if index < 0 or index >= len(self.inline_images):
            raise KeyError(index)
        return self.inline_images[index].get("stored") or b""

    def images_zip(self) -> bytes:
        buffer = io.BytesIO()
        skipped = []
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            seen = set()
            for item in self.images:
                identity = ("inline", item["inline"]) if item["inline"] is not None else ("obj", item["num"], item["gen"])
                if identity in seen:
                    continue
                seen.add(identity)
                try:
                    if item["inline"] is not None:
                        data = self.inline_png(item["inline"])
                    else:
                        data, _content_type = self.image_bytes(item["num"], item["gen"])
                except Exception as exc:
                    skipped.append(f"{item['path']}: {exc}")
                    continue
                name = f"pagina-{item['page']}-{item['name'].replace('/', '_')}.png"
                archive.writestr(name, data)
            if skipped:
                archive.writestr(
                    "avisos.txt",
                    "Estas imagens não tiveram miniatura. O objeto continua no PDF.\n" + "\n".join(skipped),
                )
        return buffer.getvalue()


def _ref_row(key: tuple[int, int], document: Document) -> dict:
    obj = document.by_id.get(key)
    return {
        "num": key[0],
        "gen": key[1],
        "kind": _kind(obj) if obj is not None else "ausente neste arquivo",
    }


def _with_glossary(text: str) -> str:
    lines = []
    for line in text.splitlines():
        note = ""
        for token, meaning in GLOSSARY.items():
            if line.startswith(f"  {token} ") and meaning not in line:
                note = f"    % {meaning}"
                break
        lines.append(line + note if note and "%" not in line else line)
    return "\n".join(lines)


def tokenize_content(text: str) -> list[dict]:
    pattern = re.compile(
        r"\((?:\\.|[^\\)])*\)|<[^>]*>|/[^\s\[\]()<>/%]+|[-+]?(?:\d+\.\d*|\.\d+|\d+)|[A-Za-z*]{1,3}"
    )
    tokens = []
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() > cursor:
            tokens.append({"t": "raw", "v": text[cursor:match.start()]})
        value = match.group(0)
        if value in OPERATORS:
            tokens.append({"t": "op", "v": value, "d": OPERATORS[value]})
        else:
            tokens.append({"t": "raw", "v": value})
        cursor = match.end()
    if cursor < len(text):
        tokens.append({"t": "raw", "v": text[cursor:]})
    return tokens


def _looks_textual(data: bytes) -> bool:
    if not data:
        return False
    sample = data[:2000]
    printable = sum(byte in b"\t\r\n" or 32 <= byte < 127 for byte in sample)
    return printable / len(sample) > 0.85


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _open_pdf(data: bytes, header_offset: int | None, password: str):
    candidates = [data]
    if header_offset not in (None, 0):
        candidates.append(data[header_offset:])
    failure = ""
    for recover in (False, True):
        for index, blob in enumerate(candidates):
            try:
                pdf = pikepdf.open(
                    io.BytesIO(blob),
                    password=password or "",
                    attempt_recovery=recover,
                    suppress_warnings=True,
                )
                return pdf, recover, index == 1, failure
            except pikepdf.PasswordError as exc:
                raise PdfOpenError("O PDF pede senha. Informe a senha de abertura.") from exc
            except pikepdf.PdfError as exc:
                failure = str(exc)
    return None, False, False, failure


def _collect_reader_warnings(pdf, warnings: list[str]) -> None:
    try:
        found = pdf.check_pdf_syntax()
    except Exception as exc:
        found = [f"A verificação da sintaxe não terminou: {exc}"]
    try:
        found = list(found) + list(pdf.get_warnings())
    except Exception as exc:
        found = list(found) + [f"Os avisos do leitor não puderam ser coletados: {exc}"]
    for item in found:
        text = re.sub(r"stream <_io\.BytesIO object at 0x[0-9a-fA-F]+>", "arquivo", str(item).strip())
        if text and text not in warnings:
            warnings.append(text)


def _page_streams(page):
    contents = page.get("/Contents") if page is not None else None
    if contents is None:
        return []
    if isinstance(contents, pikepdf.Array):
        return [item for item in contents if isinstance(item, pikepdf.Stream)]
    if isinstance(contents, pikepdf.Stream):
        return [contents]
    return []


def _annot_label(annot) -> str:
    if not isinstance(annot, pikepdf.Dictionary):
        return "Anotação"
    subtype = str(annot.get("/Subtype", ""))
    contents = annot.get("/Contents")
    text = f" {contents}" if contents is not None else ""
    dest = _destination_text(annot)
    if dest:
        text += f" → {dest}"
    return f"Anotação {subtype}{text}".strip()


def _destination_text(obj) -> str:
    if not isinstance(obj, pikepdf.Dictionary):
        return ""
    dest = obj.get("/Dest")
    if dest is None:
        action = obj.get("/A")
        if isinstance(action, pikepdf.Dictionary):
            dest = action.get("/D")
            kind = action.get("/S")
            if dest is None and kind is not None:
                return str(kind)
    if dest is None:
        return ""
    return _brief(dest)


def _byte_needles(query: str) -> list[bytes]:
    needles = []
    stripped = query.strip()
    try:
        needles.append(stripped.encode("latin1"))
    except UnicodeEncodeError:
        needles.append(stripped.encode("utf-8"))
    needles.append(stripped.encode("utf-16-be"))
    compact = re.sub(r"\s+", "", stripped)
    if re.fullmatch(r"[0-9a-fA-F]{2,}", compact) and len(compact) % 2 == 0:
        needles.append(bytes.fromhex(compact))
    return [needle for needle in needles if needle]


def _match_offsets(blob: bytes, text_needle: str, byte_needles: list[bytes]) -> list[int]:
    found: set[int] = set()
    decoded = blob.decode("latin1", errors="replace")
    folded = decoded.casefold()
    if len(folded) == len(decoded):
        start = 0
        while text_needle:
            at = folded.find(text_needle, start)
            if at < 0:
                break
            found.add(at)
            start = at + max(1, len(text_needle))
    for needle in byte_needles:
        start = 0
        while True:
            at = blob.find(needle, start)
            if at < 0:
                break
            found.add(at)
            start = at + max(1, len(needle))
    return sorted(found)


def _inline_stream(temp, item: dict):
    raw = item["decoded"] if item["decoded"] is not None else item["stored"]
    stream = pikepdf.Stream(temp, raw)
    stream["/Type"] = pikepdf.Name.XObject
    stream["/Subtype"] = pikepdf.Name.Image
    entries = item["entries"]
    if entries.get("Width") is not None:
        stream["/Width"] = int(entries["Width"])
    if entries.get("Height") is not None:
        stream["/Height"] = int(entries["Height"])
    if entries.get("BitsPerComponent") is not None:
        stream["/BitsPerComponent"] = int(entries["BitsPerComponent"])
    space = entries.get("ColorSpace")
    if isinstance(space, str) and space:
        stream["/ColorSpace"] = pikepdf.Name("/" + space if not str(space).startswith("/") else space)
    if entries.get("ImageMask"):
        stream["/ImageMask"] = True
    filt = entries.get("Filter")
    if item["decoded"] is None and isinstance(filt, str) and filt:
        stream["/Filter"] = pikepdf.Name(filt if filt.startswith("/") else "/" + filt)
    return stream


def _xobject_image(pdf, data: bytes, width: int, height: int, space: str, bits: int):
    image = pikepdf.Stream(pdf, data)
    image["/Type"] = pikepdf.Name.XObject
    image["/Subtype"] = pikepdf.Name.Image
    image["/Width"] = width
    image["/Height"] = height
    image["/ColorSpace"] = pikepdf.Name(space)
    image["/BitsPerComponent"] = bits
    return image


def demo_pdf() -> bytes:
    pdf = pikepdf.Pdf.new()
    pdf.docinfo["/Title"] = "Documento de exemplo"
    pdf.docinfo["/Author"] = "Estrutura PDF"
    pdf.docinfo["/Subject"] = "Página com texto e uma imagem"
    page = pdf.add_blank_page(page_size=(300, 200))
    pixels = bytes([255, 0, 0, 0, 180, 0, 0, 0, 180, 180, 180, 180] * 4)[:48]
    image = _xobject_image(pdf, pixels, 4, 4, "/DeviceRGB", 8)
    mask = _xobject_image(pdf, bytes([0, 255, 128, 64] * 4)[:16], 4, 4, "/DeviceGray", 8)
    image["/SMask"] = mask
    bit = _xobject_image(pdf, b"\xA5", 8, 1, "/DeviceGray", 1)
    cmyk = _xobject_image(
        pdf,
        bytes([0, 0, 0, 0, 0, 255, 255, 0, 255, 0, 255, 0, 0, 0, 0, 255]),
        2,
        2,
        "/DeviceCMYK",
        8,
    )
    inner = _xobject_image(pdf, bytes([0, 0, 255]), 1, 1, "/DeviceRGB", 8)
    fax_image = Image.new("1", (16, 8), 0)
    fax_image.putpixel((1, 1), 1)
    fax_file = io.BytesIO()
    fax_image.save(fax_file, format="TIFF", compression="group4")
    fax = pikepdf.Stream(pdf, fax_file.getvalue()[8:14])
    fax["/Type"] = pikepdf.Name.XObject
    fax["/Subtype"] = pikepdf.Name.Image
    fax["/Width"] = 16
    fax["/Height"] = 8
    fax["/BitsPerComponent"] = 1
    fax["/ColorSpace"] = pikepdf.Name.DeviceGray
    fax["/Filter"] = pikepdf.Name.CCITTFaxDecode
    fax["/DecodeParms"] = pikepdf.Dictionary(K=-1, Columns=16, Rows=8)
    form = pikepdf.Stream(pdf, b"q /ImInner Do Q")
    form["/Type"] = pikepdf.Name.XObject
    form["/Subtype"] = pikepdf.Name.Form
    form["/BBox"] = pikepdf.Array([0, 0, 1, 1])
    form["/Resources"] = pikepdf.Dictionary(XObject=pikepdf.Dictionary(ImInner=inner))
    xobjects = pikepdf.Dictionary(Im1=image, ImBit=bit, ImCmyk=cmyk, ImFax=fax, Fm1=form)
    try:
        encoded = io.BytesIO()
        Image.new("RGB", (2, 2), (10, 20, 30)).save(encoded, format="JPEG2000")
        jpeg2000 = pikepdf.Stream(pdf, encoded.getvalue())
        jpeg2000["/Type"] = pikepdf.Name.XObject
        jpeg2000["/Subtype"] = pikepdf.Name.Image
        jpeg2000["/Filter"] = pikepdf.Name.JPXDecode
        jpeg2000["/Width"] = 2
        jpeg2000["/Height"] = 2
        jpeg2000["/ColorSpace"] = pikepdf.Name.DeviceRGB
        jpeg2000["/BitsPerComponent"] = 8
        xobjects["/ImJp2"] = jpeg2000
    except Exception:
        pass
    page["/Resources"] = pikepdf.Dictionary(
        XObject=xobjects,
        Font=pikepdf.Dictionary(
            F1=pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1,
                BaseFont=pikepdf.Name.Helvetica,
            )
        ),
    )
    inline = b"BT /F1 18 Tf 40 120 Td (Hello PDF) Tj ET\nBI /W 1 /H 1 /CS /RGB /BPC 8 ID\n\xff\x00\x00\nEI\n"
    page["/Contents"] = pikepdf.Stream(pdf, inline)
    marker = pikepdf.Stream(pdf, b"\x00\x01MARCA_BINARIA\xff")
    pdf.Root["/PieceInfo"] = pikepdf.Dictionary(Marca=marker)
    field = pdf.make_indirect(
        pikepdf.Dictionary(
            FT=pikepdf.Name.Tx,
            T="Nome",
            V="Ana",
            Rect=pikepdf.Array([10, 10, 120, 30]),
            Subtype=pikepdf.Name.Widget,
            Type=pikepdf.Name.Annot,
        )
    )
    note = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Annot,
            Subtype=pikepdf.Name.Text,
            Contents="Nota de exemplo",
            Rect=pikepdf.Array([0, 0, 20, 20]),
        )
    )
    page["/Annots"] = pikepdf.Array([field, note])
    pdf.Root["/AcroForm"] = pikepdf.Dictionary(Fields=pikepdf.Array([field]))
    with pdf.open_outline() as outline:
        outline.root.append(pikepdf.OutlineItem("Capítulo", 0))
    layer = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.OCG, Name="Camada 1"))
    pdf.Root["/OCProperties"] = pikepdf.Dictionary(
        OCGs=pikepdf.Array([layer]),
        D=pikepdf.Dictionary(Order=pikepdf.Array([layer]), ON=pikepdf.Array([layer])),
    )
    output = io.BytesIO()
    pdf.save(output)
    return output.getvalue()
