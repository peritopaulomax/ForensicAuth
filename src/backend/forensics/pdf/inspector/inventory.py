"""Inventário estático dos objetos interpretados. Não abre destinos nem executa ações."""

from __future__ import annotations

import zlib
from collections import defaultdict
from hashlib import sha256

import pikepdf


_ACTIONS = {
    "/GoTo", "/GoToR", "/GoToE", "/Launch", "/Thread", "/URI", "/Sound",
    "/Movie", "/Hide", "/Named", "/SubmitForm", "/ResetForm", "/ImportData",
    "/JavaScript", "/SetOCGState", "/Rendition", "/Trans", "/GoTo3DView", "/RichMediaExecute",
}
_FONT_FILES = ("/FontFile", "/FontFile2", "/FontFile3")
_STREAM_LIMIT = 32 * 1024 * 1024
_TOTAL_LIMIT = 256 * 1024 * 1024


def _text(value) -> str:
    if not isinstance(value, (pikepdf.String, pikepdf.Name)):
        return ""
    text = str(value)
    return text if len(text) <= 2048 else text[:2048] + "… [texto abreviado]"


def _location(value, path: str) -> str:
    if isinstance(value, pikepdf.Object) and value.is_indirect:
        num, gen = value.objgen
        return f"{num} {gen} R"
    return path


def _children(value, path):
    """Não seguir referências: cada objeto indireto já tem sua vez em by_id."""
    if isinstance(value, pikepdf.Array):
        for index, child in enumerate(value):
            yield child, f"{path}[{index}]"
    elif isinstance(value, (pikepdf.Dictionary, pikepdf.Stream)):
        yield from ((child, path + key) for key, child in value.items())


def _digest(data: bytes, base: str) -> dict:
    return {"Bytes": len(data), "SHA-256": sha256(data).hexdigest(), "Base do hash": base}


def _repetitions(rows: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        if row.get("Bytes"):
            groups[row["Base do hash"], row["SHA-256"]].append(row)
    result = []
    for (base, digest), members in groups.items():
        streams = {row["Stream"] for row in members}
        occurrences = [place for row in members for place in row["Ocorrências"]]
        if len(members) > 1 or len(occurrences) > 1:
            result.append({
                "SHA-256": digest, "Base do hash": base, "Origens": sorted(streams),
                "Total de ocorrências": len(occurrences), "Ocorrências": occurrences,
                "Comparação": "Mesma origem reutilizada" if len(streams) == 1 else "Origens distintas",
            })
    return result


class _Inventory:
    def __init__(self, document):
        self.document = document
        self.warnings = []
        self.remaining = _TOTAL_LIMIT
        self.streams = {}
        self.attachments = []
        self.embedded = {}
        self.referenced = set()
        self.actions = {}
        self.expected_actions = set()
        self.sources = defaultdict(list)
        self.font_files = []
        self.fonts = defaultdict(list)
        self.parents = defaultdict(list)
        self.uses = defaultdict(list)
        self.images = {}

    def _stream(self, obj, path, script=False):
        if not isinstance(obj, pikepdf.Stream):
            self.warnings.append(f"{path}: era esperado um stream.")
            return {"Stream": _location(obj, path), "Falha": "Stream ausente ou inválido."}
        ref = _location(obj, path)
        if ref not in self.streams:
            info = {"Stream": ref}
            self.streams[ref] = info
            raw = None
            try:
                if "/F" in obj:
                    raise ValueError("Stream externo não acessado.")
                raw = obj.read_raw_bytes()
                filt = obj.get("/Filter")
                if isinstance(filt, pikepdf.Array) and len(filt) == 1:
                    filt = filt[0]
                if filt is None:
                    data = raw
                else:
                    info["Filtro"] = _text(filt) or "Filtros múltiplos ou inválidos"
                    # read_bytes() não oferece limite de saída para dados comprimidos.
                    if _text(filt) not in ("/FlateDecode", "/Fl") or "/DecodeParms" in obj:
                        raise ValueError("Filtro ou parâmetros sem decodificação limitada.")
                    limit = min(_STREAM_LIMIT, self.remaining)
                    inflater = zlib.decompressobj()
                    data = inflater.decompress(raw, limit + 1)
                    self.remaining = max(0, self.remaining - len(data))
                    if len(data) > limit:
                        raise ValueError("Limite de descompressão atingido.")
                    if not inflater.eof or inflater.unused_data:
                        raise ValueError("Flate incompleto ou com bytes excedentes.")
                    info["SHA-256 antes da decodificação"] = sha256(raw).hexdigest()
                info.update(_digest(data, "Conteúdo decodificado"))
                if script:
                    info["Trecho"] = _script_preview(data)
            except ValueError as exc:
                info["Falha"] = str(exc)
            except Exception as exc:
                info["Falha"] = f"Falha na leitura ou descompressão ({type(exc).__name__})."
            if "Falha" in info:
                self.warnings.append(f"{ref}: {info['Falha']}")
                if raw is not None:
                    info.update(_digest(raw, "Antes da decodificação"))
        return self.streams[ref]

    def _names(self, key, label):
        names = self.document.pdf.Root.get("/Names")
        if not isinstance(names, pikepdf.Dictionary) or key not in names:
            return
        root = _location(names, _location(self.document.pdf.Root, "Catálogo") + "/Names")
        stack = [(names[key], root + key)]
        seen = set()
        while stack:
            node, path = stack.pop()
            path = _location(node, path)
            if path in seen or not isinstance(node, pikepdf.Dictionary):
                self.warnings.append(f"{path}: nó inválido ou repetido na árvore {key}.")
                continue
            seen.add(path)
            kids = node.get("/Kids")
            if isinstance(kids, pikepdf.Array):
                stack.extend(_children(kids, _location(kids, path + "/Kids")))
            entries = node.get("/Names")
            if isinstance(entries, pikepdf.Array):
                base = _location(entries, path + "/Names")
                if len(entries) % 2:
                    self.warnings.append(f"{base}: nome sem valor na árvore {key}.")
                for i in range(1, len(entries), 2):
                    ref = _location(entries[i], f"{base}[{i}]")
                    self.sources[ref].append(f"{label}: {_text(entries[i - 1])} ({base}[{i}])")
                    if key == "/JavaScript":
                        self.expected_actions.add(ref)
                    elif not isinstance(entries[i], pikepdf.Dictionary) or "/EF" not in entries[i]:
                        self.warnings.append(f"{ref}: anexo nomeado sem especificação /EF.")

    def _action(self, obj, path):
        for key, label in (("/OpenAction", "Abertura automática"), ("/A", "Ativação")):
            action = obj.get(key)
            if isinstance(action, pikepdf.Dictionary):
                ref = _location(action, path + key)
                self.sources[ref].append(f"{label}: {path}{key}")
                if key == "/OpenAction":
                    self.expected_actions.add(ref)
            elif key == "/OpenAction" and action is not None and not isinstance(action, pikepdf.Array):
                self.warnings.append(f"{path}/OpenAction: ação ou destino inválido.")
        additional = obj.get("/AA")
        if isinstance(additional, pikepdf.Dictionary):
            base = _location(additional, path + "/AA")
            for event, action in additional.items():
                ref = _location(action, base + event)
                self.sources[ref].append(f"Evento: {path}/AA{event}")
                self.expected_actions.add(ref)
        elif additional is not None:
            self.warnings.append(f"{path}/AA: dicionário de eventos inválido.")

        kind = _text(obj.get("/S"))
        if kind not in _ACTIONS and _text(obj.get("/Type")) != "/Action" and "/JS" not in obj:
            return
        row = {"Objeto": path, "Tipo": kind or "Não declarado", "Gatilhos": self.sources[path]}
        self.actions[path] = row
        if "/JS" in obj or kind == "/JavaScript":
            js = obj.get("/JS")
            if isinstance(js, pikepdf.String):
                row["JavaScript"] = {**_digest(bytes(js), "String PDF"), "Trecho": _text(js)}
            else:
                row["JavaScript"] = self._stream(js, path + "/JS", script=True)
        if kind == "/URI":
            row["URL"] = _text(obj.get("/URI"))
            if not row["URL"]:
                self.warnings.append(f"{path}: ação /URI sem endereço legível.")
        if "/F" in obj:
            target = obj["/F"]
            if isinstance(target, pikepdf.Dictionary):
                target = target.get("/UF") or target.get("/F")
            row["Destino"] = _text(target)
        if "/Next" in obj:
            nxt = obj["/Next"]
            base = _location(nxt, path + "/Next")
            targets = _children(nxt, base) if isinstance(nxt, pikepdf.Array) else [(nxt, base)]
            row["A seguir"] = []
            for child, place in targets:
                ref = _location(child, place)
                row["A seguir"].append(ref)
                self.sources[ref].append(f"Encadeada: {path}/Next")
                self.expected_actions.add(ref)

    def _attachment(self, obj, path):
        if _text(obj.get("/Type")) == "/EmbeddedFile" and isinstance(obj, pikepdf.Stream):
            self.embedded[path] = obj
        if isinstance(obj.get("/FS"), pikepdf.Dictionary):
            self.sources[_location(obj.FS, path + "/FS")].append(path + "/FS")
        associated = obj.get("/AF")
        if isinstance(associated, pikepdf.Array):
            for item, place in _children(associated, _location(associated, path + "/AF")):
                self.sources[_location(item, place)].append(path + "/AF")
        if "/EF" not in obj:
            return
        files = obj["/EF"]
        if not isinstance(files, pikepdf.Dictionary) or not len(files):
            self.warnings.append(f"{path}/EF: dicionário de anexos ausente ou inválido.")
            return
        grouped = {}
        for key, stream in files.items():
            ref = _location(stream, path + "/EF" + key)
            if ref not in grouped:
                row = {
                    "Especificação": path, "Nome": _text(obj.get("/UF")) or _text(obj.get("/F")),
                    "Descrição": _text(obj.get("/Desc")), "Referências": self.sources[path],
                    "Entradas": [], **self._stream(stream, path + "/EF" + key),
                }
                if isinstance(stream, pikepdf.Stream):
                    row["Tipo MIME"] = _text(stream.get("/Subtype")).lstrip("/")
                    self.referenced.add(ref)
                grouped[ref] = row
                self.attachments.append(row)
            grouped[ref]["Entradas"].append(key)

    def _font(self, obj, path):
        descriptor = obj.get("/FontDescriptor")
        if isinstance(descriptor, pikepdf.Dictionary):
            self.fonts[_location(descriptor, path + "/FontDescriptor")].append(path)
        descendants = obj.get("/DescendantFonts")
        if isinstance(descendants, pikepdf.Array):
            for child, place in _children(descendants, _location(descendants, path + "/DescendantFonts")):
                self.parents[_location(child, place)].append(path)
        for key in _FONT_FILES:
            if key in obj:
                self.font_files.append({
                    "Nome": _text(obj.get("/FontName")), "Descritor": path, "Entrada": key,
                    **self._stream(obj[key], path + key),
                })

    def _scan(self, obj, path, depth=0):
        if depth > 100:
            self.warnings.append(f"{path}: limite de 100 níveis de objetos diretos.")
            return
        if isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream)):
            self._action(obj, path)
            self._attachment(obj, path)
            self._font(obj, path)
            if isinstance(obj, pikepdf.Stream) and _text(obj.get("/Subtype")) == "/Image":
                self.images[path] = {
                    **self._stream(obj, path), "Ocorrências": [],
                    "Largura": _dimension(obj.get("/Width")), "Altura": _dimension(obj.get("/Height")),
                }
        for child, place in _children(obj, path):
            if isinstance(child, (pikepdf.Dictionary, pikepdf.Array)) and not child.is_indirect:
                self._scan(child, place, depth + 1)

    def _occurrences(self):
        for font in self.document.fonts:
            if font["num"] is not None:
                self.uses[f"{font['num']} {font['gen']} R"].append(font["path"])
            elif font["path"] == f"Página {font['page']} {font['name']}":
                page = self.document.pdf.pages[font["page"] - 1].obj
                resources = page["/Resources"]
                base = _location(resources, _location(page, font["path"]) + "/Resources")
                fonts = _location(resources["/Font"], base + "/Font")
                self.uses[fonts + font["name"]].append(font["path"])
        for row in self.font_files:
            fonts = self.fonts[row["Descritor"]]
            refs = fonts + [parent for ref in fonts for parent in self.parents[ref]]
            row["Fontes"] = refs
            row["Ocorrências"] = [place for ref in refs for place in self.uses[ref]]
        for item in self.document.images:
            index = item["inline"]
            if index is None:
                ref = f"{item['num']} {item['gen']} R"
                if ref not in self.images:
                    self.warnings.append(f"{item['path']}: imagem {ref} sem stream indexado.")
                    continue
            else:
                ref = f"inline {index + 1}"
                image = self.document.inline_images[index]
                data = image["decoded"]
                if data is None:
                    info = _digest(image["stored"], "Antes da decodificação")
                    self.warnings.append(f"{ref}: comparação sem decodificar a imagem inline.")
                else:
                    info = _digest(data, "Conteúdo decodificado")
                if image["warning"]:
                    self.warnings.append(f"{ref}: {image['warning']}")
                self.images[ref] = {
                    "Stream": ref, "Ocorrências": [], "Largura": _dimension(item["width"]),
                    "Altura": _dimension(item["height"]), **info,
                }
            self.images[ref]["Ocorrências"].append(item["path"])

    def inspect(self):
        for key, label in (("/JavaScript", "JavaScript de abertura"), ("/EmbeddedFiles", "Anexo nomeado")):
            try:
                self._names(key, label)
            except Exception as exc:
                self.warnings.append(f"Leitura parcial da árvore {key} ({type(exc).__name__}).")
        for (num, gen), obj in self.document.by_id.items():
            try:
                self._scan(obj, f"{num} {gen} R")
            except Exception as exc:
                self.warnings.append(f"{num} {gen} R: leitura parcial ({type(exc).__name__}).")
        for ref in sorted(self.expected_actions.difference(self.actions)):
            self.warnings.append(f"{ref}: ação ausente ou não reconhecida ({', '.join(self.sources[ref])}).")
        for ref, stream in self.embedded.items():
            if ref not in self.referenced:
                self.attachments.append({"Nome": "Sem especificação /EF localizada", **self._stream(stream, ref)})
        self._occurrences()
        images = list(self.images.values())
        return {
            "SHA-256 do arquivo": sha256(self.document.data).hexdigest(),
            "Anexos": self.attachments,
            "Ações": list(self.actions.values()),
            "Fontes embutidas": self.font_files,
            "Fontes com mesmo hash": _repetitions(self.font_files),
            "Imagens": images,
            "Imagens repetidas": _repetitions(images),
            "Avisos": self.warnings,
            "Limitações": [
                "Objetos interpretados, inclusive os sem uso. Não recupera revisões antigas. Consulte os avisos de abertura.",
                "Ações declaradas, sem execução nem acesso à rede. Gatilhos não provam execução; não analisa código ou URLs no texto.",
                "Ocorrências indicam recursos indexados e imagens inline, não desenhos. Fontes diretas em formulários podem ficar sem página; Type 3 sem FontFile não entra.",
                "Decodificação de streams: sem filtro ou Flate simples (32 MiB por stream, 256 MiB no total de expansão). Demais filtros usam bytes antes da decodificação, após eventual descriptografia.",
                "Compara SHA-256 de bytes não vazios na mesma base, não aparência, metadados ou equivalência de fontes. Os limites de imagens inline podem ser estimados.",
            ],
        }


def _dimension(value):
    return value if isinstance(value, int) else None


def _script_preview(data):
    codec = "utf-16" if data.startswith((b"\xfe\xff", b"\xff\xfe")) else "utf-8-sig"
    return data[:2048].decode(codec, errors="replace") + ("… [trecho abreviado]" if len(data) > 2048 else "")


def inspect_inventory(document) -> dict:
    """Devolve somente valores JSON; nenhum objeto do leitor escapa da inspeção."""
    return _Inventory(document).inspect()
