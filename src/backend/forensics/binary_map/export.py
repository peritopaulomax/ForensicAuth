"""Exporta do painel o que o perito manda para os derivados.

Explorar não passa por aqui. Cada tipo de exportação grava seus arquivos na pasta do job, e o
serviço de derivados os promove, com registro na custódia.
"""

from __future__ import annotations

import csv
import json
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from forensics.binary_map import READER_BUNDLE_VERSION
from forensics.binary_map.compare import compare_structure, first_difference
from forensics.binary_map.identify import identify
from forensics.binary_map.index_store import get_node, meta, open_index, overlay_fields
from forensics.binary_map.proof import (
    FIGURE_BYTES,
    TEXT_BYTES,
    proof_text,
    write_entropy,
    write_figure,
    write_histogram,
)
from forensics.binary_map.source import ByteSource
from forensics.binary_map.stats import file_profile

KINDS = ("quadro", "bytes", "campo", "entropia", "histograma", "achados", "estrutura", "comparacao")
MAX_TEMPLATE = 64 * 1024
MAX_COPY = 512 * 1024 * 1024
MAX_ROWS = 200_000
_BLOCK = 4 * 1024 * 1024

# Extensões que o conteúdo extraído pode manter. As demais, como .html, .svg e .js, saem como .bin:
# o conteúdo vem de terceiros e não deve ser aberto pelo navegador.
KEEP_EXTENSION = frozenset(
    ".jpg .jpeg .png .gif .webp .bmp .tif .tiff .jp2 .heic .pdf .txt .xml .json .csv .zip .docx .xlsx .pptx "
    ".mp3 .wav .ogg .opus .m4a .aac .flac .amr .wma .mp4 .mov .avi .mkv .webm .wmv".split()
)
_EXTENSION = {
    "jpeg": ".jpg", "png": ".png", "gif": ".gif", "bmp": ".bmp", "tiff": ".tif", "jp2": ".jp2", "heic": ".heic",
    "pdf": ".pdf", "wav": ".wav", "avi": ".avi", "flac": ".flac", "zip": ".zip", "xml": ".xml", "ogg_opus": ".opus", "matroska": ".mkv",
}
_PICTURES = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")


# Cor pela posição do campo no registro, como na tela (templateModel.ts, FIELD_CATEGORIES).
_TEMPLATE_COLORS = ("header", "metadata", "codec", "crc", "segment", "page")


class ExportError(ValueError):
    """Pedido que não pode ser atendido; a mensagem vai para a tela."""


@dataclass
class Target:
    path: str
    filename: str
    sha256: str
    index: Path


@dataclass
class Exported:
    artifacts: list[dict] = field(default_factory=list)
    summary: str = ""
    details: dict = field(default_factory=dict)

    def add(self, filename: str, label: str) -> str:
        self.artifacts.append({"filename": filename, "label": label})
        return filename


def export(kind: str, target: Target, params: dict, out_dir: Path, reference: Target | None = None) -> Exported:
    if kind not in KINDS:
        raise ExportError(f"tipo de exportação desconhecido: {kind}")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = Exported()
    with ByteSource(target.path) as src:
        if kind == "comparacao":
            if reference is None:
                raise ExportError("escolha a evidência de referência")
            _comparison(out, src, target, reference, out_dir)
        else:
            _WRITERS[kind](out, src, target, params, out_dir)
    for item in out.artifacts:
        with ByteSource(out_dir / item["filename"]) as made:
            item["sha256"] = made.sha256()
    return out


def _span(src: ByteSource, params: dict) -> tuple[int, int]:
    offset, length = int(params.get("offset") or 0), int(params.get("length") or 0)
    if offset < 0 or length < 1 or offset >= src.size:
        raise ExportError("trecho fora do arquivo")
    return offset, min(length, src.size - offset)


def _info(src: ByteSource, target: Target, params: dict | None = None) -> dict:
    out = {"filename": target.filename, "sha256": target.sha256, "format": identify(src, target.filename)["format"],
           "reader_version": READER_BUNDLE_VERSION}
    template = (params or {}).get("template")
    if template:
        out["template"] = {"name": template["name"], "version": template["version"], "sha256": template["sha256"],
                           "approved": template["status"] == "approved"}
    return out


def _quadro(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    offset, length = _span(src, params)
    data = src.read(offset, min(length, TEXT_BYTES))
    info = _info(src, target, params)
    conn = open_index(target.index)
    try:
        fields, _cut = overlay_fields(conn, offset, offset + len(data))
    finally:
        conn.close()
    template = info.get("template")
    if template:
        mine = _template_fields(target.path, params["template"]["source"], offset, offset + len(data))
        # Onde o template lê, vale o campo dele; no resto, o da leitura automática.
        covered = [r for f in mine for r in f["ranges"]]
        fields = mine + [f for f in fields if not any(a < s + n and s < a + b for a, b in f["ranges"] for s, n in covered)]
    stem = f"quadro-0x{offset:X}-{length}"
    write_figure(out_dir / out.add(f"{stem}.png", f"Quadro de prova 0x{offset:X}"), info, offset, data[:FIGURE_BYTES], length, fields)
    text = proof_text(
        filename=target.filename, sha256=target.sha256, offset=offset, data=data, selected=length, reader_version=READER_BUNDLE_VERSION,
        template_name=f"{template['name']} ({'aprovado' if template['approved'] else 'NÃO APROVADO'})" if template else "nenhum",
        template_version=f"{template['version']} · sha256 {template['sha256']}" if template else "nenhum",
        fields=sorted(fields, key=lambda f: f["ranges"][0][0] if f["ranges"] else 0),
    )
    (out_dir / out.add(f"{stem}.txt", f"Quadro de prova 0x{offset:X}")).write_text(text, encoding="utf-8")
    out.summary = f"Quadro de prova · 0x{offset:X} · {length} bytes"


def _template_fields(path: str, source: str, start: int, end: int) -> list[dict]:
    """Em processo separado e com limite de tempo, como na tela: o texto do template é do usuário."""
    from forensics.binary_map.templates.isolated import apply_template_isolated

    nodes = apply_template_isolated(path, source)["nodes"]
    parents = {node["parent_id"] for node in nodes}
    out = []
    position: dict[int, int] = {}
    for node in nodes:
        if node["parent_id"] is None:
            continue
        index = position[node["parent_id"]] = position.get(node["parent_id"], -1) + 1
        if node["id"] in parents or not any(a < end and a + n > start for a, n in node["ranges"]):
            continue
        out.append({"name": node["label"], "display": node["display"], "ranges": node["ranges"], "category": _TEMPLATE_COLORS[index % 6], "status": node["status"]})
    return out


def _copy(src: ByteSource, offset: int, length: int, dest: Path) -> None:
    if length > MAX_COPY:
        raise ExportError(f"trecho acima de {MAX_COPY // 1024 // 1024} MB")
    with open(dest, "wb") as handle:
        for at in range(offset, offset + length, _BLOCK):
            handle.write(src.read(at, min(_BLOCK, offset + length - at)))


def _bytes(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    offset, length = _span(src, params)
    _copy(src, offset, length, out_dir / out.add(f"bytes-0x{offset:X}-{length}.bin", f"Bytes 0x{offset:X} {length}"))
    out.summary = f"Bytes selecionados · 0x{offset:X} · {length} bytes"


def _campo(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    """Conteúdo de um item da árvore. Entrada de ZIP sai descomprimida; imagem dentro de etiqueta sai limpa."""
    conn = open_index(target.index)
    try:
        node = get_node(conn, int(params.get("node_id") or 0))
    finally:
        conn.close()
    if node is None or not node["ranges"]:
        raise ExportError("este item não tem bytes próprios no arquivo")
    offset, length = max(node["ranges"], key=lambda r: r[1])
    stem = f"conteudo-0x{offset:X}"
    entry = _zip_entry(target.path, node["ranges"][0][0]) if src.read(node["ranges"][0][0], 4) == b"PK\x03\x04" else None
    if entry is not None:
        archive_name = entry.filename
        suffix = Path(archive_name).suffix.lower()
        name = out.add(f"{stem}{suffix if suffix in KEEP_EXTENSION else '.bin'}", _short(archive_name))
        _inflate(target.path, entry, out_dir / name)
        out.details = {"entry": archive_name, "header_offset": entry.header_offset, "size": entry.file_size}
        out.summary = f"Arquivo dentro do ZIP · {_short(archive_name)}"
        return
    head = src.read(offset, min(length, 1024))
    skip = min((at for at in (head.find(mark) for mark in _PICTURES) if at > 0), default=0)
    offset, length = offset + skip, length - skip
    name = out.add(f"{stem}{_guess(src.read(offset, min(length, 64)))}", _short(node["label"]))
    _copy(src, offset, length, out_dir / name)
    out.details = {"field": node["label"], "offset": offset, "length": length}
    out.summary = f"Conteúdo de campo · {_short(node['label'])} · 0x{offset:X} · {length} bytes"


def _short(text: str) -> str:
    return re.sub(r"[^\w .()-]+", "_", text).strip()[-80:] or "campo"


def _guess(head: bytes) -> str:
    class Head:
        size = len(head)

        @staticmethod
        def read(offset: int, length: int) -> bytes:
            return head[offset : offset + length]

    # Texto que começa com "<" pode ser HTML ou SVG: fica como .bin.
    if head.lstrip()[:1] in (b"<", b"{", b"["):
        return ".xml" if head.lstrip().startswith(b"<?xpacket") or head.lstrip().startswith(b"<x:xmpmeta") else ".bin"
    return _EXTENSION.get(identify(Head())["format"], ".bin")


def _zip_entry(path: str, start: int) -> zipfile.ZipInfo | None:
    try:
        with zipfile.ZipFile(path) as archive:
            return next((i for i in archive.infolist() if i.header_offset == start), None)
    except (zipfile.BadZipFile, OSError, ValueError):
        return None


def _inflate(path: str, entry: zipfile.ZipInfo, dest: Path) -> None:
    if entry.flag_bits & 1:
        raise ExportError("a entrada do ZIP está cifrada")
    written = 0
    try:
        with zipfile.ZipFile(path) as archive, archive.open(entry) as handle, open(dest, "wb") as out:
            while chunk := handle.read(_BLOCK):
                written += len(chunk)
                if written > MAX_COPY:
                    raise ExportError(f"o conteúdo descomprimido passa de {MAX_COPY // 1024 // 1024} MB")
                out.write(chunk)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as exc:
        raise ExportError(f"não foi possível descomprimir a entrada: {exc}") from exc


def _entropia(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    write_entropy(out_dir / out.add("entropia.png", "Entropia"), _info(src, target), file_profile(src))
    out.summary = "Entropia do arquivo inteiro"


def _histograma(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    profile = file_profile(src)
    write_histogram(out_dir / out.add("histograma.png", "Histograma"), _info(src, target), profile)
    rows = [[f"{v:02X}", v, c] for v, c in enumerate(profile["histogram"]["counts"])]
    _table(out_dir / out.add("histograma.csv", "Histograma em tabela"), ["byte", "decimal", "quantidade"], rows)
    out.summary = "Histograma do arquivo inteiro"


def _table(path: Path, header: list[str], rows) -> None:
    """CSV que abre direto no Excel em português: ponto e vírgula e UTF-8 com BOM."""
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\r\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow([_cell(value) for value in row])


def _cell(value) -> object:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    # Texto da evidência que começa assim seria executado como fórmula pela planilha.
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


_SEVERITY = {"high": "alta", "medium": "média", "low": "baixa", "info": "informativo"}
_NATURE = {"fact": "fato", "interpretation": "interpretação", "hypothesis": "hipótese"}


def _achados(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    conn = open_index(target.index)
    try:
        items = [json.loads(row["payload"]) for row in conn.execute("SELECT payload FROM findings ORDER BY idx")]
    finally:
        conn.close()
    rows = [
        [item["code"], _SEVERITY.get(item["severity"], item["severity"]), _NATURE.get(item["nature"], item["nature"]), item["message"],
         "; ".join(item["possible_causes"]), f"0x{item['anchor']:X}", item["anchor"], sum(size for _, size in item["ranges"])]
        for item in items
    ]
    _table(out_dir / out.add("achados.csv", "Achados"),
           ["codigo", "gravidade", "natureza", "descricao", "causas_possiveis", "posicao_hex", "posicao", "bytes"], rows)
    out.summary = f"Achados · {len(rows)}"


_STATUS = {"field": "interpretado", "opaque": "não detalhado", "padding": "preenchimento", "unreferenced": "sem referência",
           "unknown": "não identificado", "invalid": "valor inválido"}


def _estrutura(out: Exported, src: ByteSource, target: Target, params: dict, out_dir: Path) -> None:
    conn = open_index(target.index)
    try:
        kids: dict[int | None, list] = {}
        total = conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        for row in conn.execute("SELECT id, parent_id, label, display, ranges, status, spec_ref, help FROM nodes ORDER BY id LIMIT ?", (MAX_ROWS,)):
            kids.setdefault(row["parent_id"], []).append(row)
    finally:
        conn.close()

    def rows():
        stack = [(row, 0, "") for row in reversed(kids.get(None, []))]
        while stack:
            row, depth, above = stack.pop()
            path = f"{above} › {row['label']}" if above else row["label"]
            ranges = json.loads(row["ranges"])
            start = ranges[0][0] if ranges else None
            yield [depth, path, row["display"], f"0x{start:X}" if start is not None else "", start, sum(n for _, n in ranges),
                   _STATUS.get(row["status"], row["status"]), row["spec_ref"], row["help"]]
            stack.extend((kid, depth + 1, path) for kid in reversed(kids.get(row["id"], [])))
        if total > MAX_ROWS:
            yield ["", f"Tabela cortada: a estrutura tem {total} itens e aqui estão os primeiros {MAX_ROWS}", "", "", "", "", "", "", ""]

    _table(out_dir / out.add("estrutura.csv", "Estrutura"),
           ["nivel", "campo", "valor", "posicao_hex", "posicao", "bytes", "situacao", "norma", "explicacao"], rows())
    out.summary = f"Estrutura · {total} itens"


_OPERATION = {"inserted": "só no examinado", "removed": "só na referência", "changed": "alterada", "shifted": "deslocada"}


def _comparison(out: Exported, src: ByteSource, target: Target, reference: Target, out_dir: Path) -> None:
    with ByteSource(reference.path) as other:
        a_conn, b_conn = open_index(target.index), open_index(reference.index)
        try:
            result = compare_structure(a_conn, meta(a_conn), b_conn, meta(b_conn), src, other)
        finally:
            a_conn.close()
            b_conn.close()
        first = first_difference(src, other)

    def place(value) -> str:
        return "" if value is None else f"0x{value:X}"

    rows = [["arquivo", "Nome", target.filename, reference.filename, "", ""], ["arquivo", "SHA-256", target.sha256, reference.sha256, "", ""],
            ["arquivo", "Primeiro byte diferente", place(first) or "nenhum", place(first) or "nenhum", "", ""]]
    rows += [["resumo", r["label"], r["a"], r["b"], "", ""] for r in result["summary_rows"]]
    rows += [["unidade " + _OPERATION.get(c["op"], c["op"]), c["a_label"] or c["b_label"], c["a_label"], c["b_label"], place(c["a_offset"]), place(c["b_offset"])]
             for c in result.get("unit_changes") or []]
    rows += [["campo, consequência" if d.get("consequence") else "campo", d["path"], d["a"], d["b"], place(d.get("a_offset")), place(d.get("b_offset"))]
             for d in result["field_differences"]]
    if result["partial"]:
        rows.append(["aviso", "A comparação parou no limite de diferenças; a lista não está completa", "", "", "", ""])
    _table(out_dir / out.add("comparacao.csv", "Comparação"),
           ["tipo", "item", "examinado", "referencia", "posicao_examinado", "posicao_referencia"], rows)
    out.summary = f"Comparação de estrutura com {_short(reference.filename)}"
    out.details = {"reference_sha256": reference.sha256, "field_counts": result["field_counts"], "partial": result["partial"]}


_WRITERS = {
    "quadro": _quadro, "bytes": _bytes, "campo": _campo, "entropia": _entropia,
    "histograma": _histograma, "achados": _achados, "estrutura": _estrutura,
}
