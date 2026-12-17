"""Extracao forense de PDF: imagens, metadados, assinaturas e versoes incrementais."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import fitz
from pypdf import PdfReader

from forensics.pdf.pdf_signatures import analyze_pdf_signatures

ProgressFn = Optional[Callable[[int, str], None]]

EOF_MARKER = b"%%EOF"
JPEG2000_EXTS = frozenset({"jpx", "jp2", "jpx2"})
JPEG2000_FILTER = "JPXDecode"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _pdf_ref_label(obj: Any) -> str:
    """Rótulo estável de referência indireta: '4 0 R'."""
    return f"{getattr(obj, 'idnum', '?')} {getattr(obj, 'generation', 0)} R"


def _pdf_string_raw_bytes(obj: Any) -> Optional[bytes]:
    """Bytes crus de string PDF (preferindo original_bytes do pypdf)."""
    raw = getattr(obj, "original_bytes", None)
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj)
    return None


def _pdf_string_is_binary(data: bytes) -> bool:
    """Heurística: maioria de bytes de controle / não-texto → binário (ex.: /ID)."""
    if not data:
        return False
    weird = sum(
        1
        for b in data
        if (b < 0x20 and b not in (0x09, 0x0A, 0x0D)) or b == 0x7F
    )
    # Latin-1 (®, ©, acentos) é texto; só força hex se houver controles demais.
    return (weird / len(data)) >= 0.15


def _pdf_scalar_text(obj: Any, *, force_hex: bool = False) -> str:
    """Escalares PDF legíveis; strings opacas (force_hex ou muito binárias) em hex:…"""
    if obj is None:
        return "null"
    raw = _pdf_string_raw_bytes(obj)
    type_name = type(obj).__name__
    if raw is not None and (
        type_name in {"ByteStringObject", "TextStringObject"}
        or isinstance(obj, (bytes, bytearray))
    ):
        if force_hex or (
            type_name == "ByteStringObject" and _pdf_string_is_binary(raw)
        ):
            return f"hex:{raw.hex()}"
        if _pdf_string_is_binary(raw):
            return f"hex:{raw.hex()}"
        # Preferir unicode do pypdf (já decodifica PDFDocEncoding/UTF-16).
        try:
            text = str(obj)
            if text:
                return text
        except Exception:
            pass
        for enc in ("utf-8", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return f"hex:{raw.hex()}"
    text = str(obj)
    if text.startswith("b'") or text.startswith('b"'):
        return text
    return text


def _pdf_value_to_plain(
    obj: Any,
    *,
    depth: int = 0,
    max_depth: int = 2,
    in_array: bool = False,
) -> Any:
    """Converte objeto pypdf em dict/list/escalar para relatório.

    IndirectObject dentro de array permanece como 'n gen R' (não expande páginas).
    Dicionários expandem até max_depth.
    """
    type_name = type(obj).__name__

    if type_name == "IndirectObject" or (
        hasattr(obj, "idnum") and hasattr(obj, "get_object") and hasattr(obj, "generation")
    ):
        if in_array or depth >= max_depth:
            return _pdf_ref_label(obj)
        try:
            resolved = obj.get_object()
        except Exception:
            return _pdf_ref_label(obj)
        return _pdf_value_to_plain(
            resolved, depth=depth, max_depth=max_depth, in_array=False
        )

    if type_name == "NullObject" or obj is None:
        return None

    if type_name in {"BooleanObject", "FloatObject", "NumberObject", "NameObject"}:
        if type_name == "BooleanObject":
            return bool(obj)
        if type_name in {"FloatObject", "NumberObject"}:
            try:
                return int(obj) if float(obj) == int(obj) else float(obj)
            except Exception:
                return _pdf_scalar_text(obj)
        return str(obj)

    if type_name in {"ByteStringObject", "TextStringObject"} or isinstance(
        obj, (bytes, bytearray)
    ):
        return _pdf_scalar_text(obj)

    if type_name == "ArrayObject" or isinstance(obj, (list, tuple)):
        return [
            _pdf_value_to_plain(x, depth=depth, max_depth=max_depth, in_array=True)
            for x in obj
        ]

    if type_name in {"DictionaryObject", "StreamObject"} or (
        hasattr(obj, "items") and not isinstance(obj, (str, bytes))
    ):
        if depth >= max_depth:
            return "{…}"
        plain: Dict[str, Any] = {}
        try:
            items = list(obj.items())
        except Exception:
            return _pdf_scalar_text(obj)
        for key, value in sorted(items, key=lambda kv: str(kv[0]).lower()):
            plain[str(key)] = _pdf_value_to_plain(
                value, depth=depth + 1, max_depth=max_depth, in_array=False
            )
        if type_name == "StreamObject":
            try:
                plain["__stream_length__"] = len(obj.get_data())
            except Exception:
                plain["__stream__"] = True
        return plain

    return _pdf_scalar_text(obj)


def _append_plain_tree(
    lines: List[str],
    label: str,
    value: Any,
    *,
    indent: int = 0,
) -> None:
    """Anexa árvore indentada (dict/list/escalar) ao relatório texto."""
    pad = "  " * indent
    if isinstance(value, dict):
        lines.append(f"{pad}{label}:")
        for key, child in sorted(value.items(), key=lambda kv: str(kv[0]).lower()):
            _append_plain_tree(lines, str(key), child, indent=indent + 1)
        return
    if isinstance(value, list):
        if not value:
            lines.append(f"{pad}{label}: []")
            return
        if all(not isinstance(x, (dict, list)) for x in value):
            joined = ", ".join("null" if x is None else str(x) for x in value)
            lines.append(f"{pad}{label}: [{joined}]")
            return
        lines.append(f"{pad}{label}:")
        for i, child in enumerate(value):
            _append_plain_tree(lines, f"[{i}]", child, indent=indent + 1)
        return
    if value is None:
        lines.append(f"{pad}{label}: null")
    else:
        lines.append(f"{pad}{label}: {value}")


def _format_trailer_entry_lines(key: str, obj: Any) -> List[str]:
    """Linhas legíveis para uma chave do trailer (/Root, /ID, …)."""
    lines: List[str] = []
    if key == "/ID":
        # Sempre hex dos bytes crus (IDs de arquivo são opacos).
        try:
            items = list(obj) if hasattr(obj, "__iter__") and not isinstance(obj, (str, bytes)) else [obj]
        except Exception:
            items = [obj]
        hex_parts = [_pdf_scalar_text(item, force_hex=True) for item in items]
        lines.append(f"Trailer /ID: [{', '.join(hex_parts)}]")
        return lines

    if key in {"/Size", "/Prev"}:
        lines.append(f"Trailer {key}: {_pdf_scalar_text(obj)}")
        return lines

    if key == "/Info":
        plain = _pdf_value_to_plain(obj, depth=0, max_depth=1)
        if isinstance(plain, dict):
            lines.append("Trailer /Info → campos:")
            for ik, iv in sorted(plain.items(), key=lambda kv: kv[0].lower()):
                lines.append(f"  {ik}: {iv if iv not in (None, '') else '(vazio)'}")
            return lines

    # /Root, /Encrypt e demais: árvore rasa (Kids ficam como n gen R).
    plain = _pdf_value_to_plain(obj, depth=0, max_depth=2)
    if isinstance(plain, dict):
        lines.append(f"Trailer {key} → campos:")
        for ik, iv in sorted(plain.items(), key=lambda kv: kv[0].lower()):
            _append_plain_tree(lines, ik, iv, indent=1)
        return lines

    lines.append(f"Trailer {key}: {_pdf_scalar_text(plain)}")
    return lines


def is_linearized(pdf_bytes: bytes) -> bool:
    """Heuristica: dicionario /Linearized nos primeiros 64 KiB."""
    head = pdf_bytes[:65536]
    return b"/Linearized" in head and re.search(rb"/Linearized\s+\d", head) is not None


def find_eof_end_positions(pdf_bytes: bytes) -> List[int]:
    """Indices do fim de cada marcador %%EOF (posicao apos o marcador)."""
    ends: List[int] = []
    start = 0
    while True:
        idx = pdf_bytes.find(EOF_MARKER, start)
        if idx < 0:
            break
        ends.append(idx + len(EOF_MARKER))
        start = idx + len(EOF_MARKER)
    return ends


def analyze_incremental_versions(pdf_path: str) -> Dict[str, Any]:
    """
    Detecta versoes cumulativas por marcadores %%EOF.
    Retorna status, mensagem e lista de fatias (bytes) para salvar como PDF.
    """
    data = Path(pdf_path).read_bytes()
    linearized = is_linearized(data)
    eof_ends = find_eof_end_positions(data)

    def trailing_after(pos: int) -> bytes:
        return data[pos:].strip(b"\x00\r\n\t ")

    result: Dict[str, Any] = {
        "linearized": linearized,
        "eof_count": len(eof_ends),
        "version_count": 0,
        "versions": [],
        "message": "",
        "status": "ok",
    }

    if not eof_ends:
        result["status"] = "no_eof"
        result["message"] = "Nenhum marcador %%EOF encontrado no arquivo."
        return result

    if linearized:
        if len(eof_ends) < 2:
            after_first = trailing_after(eof_ends[0])
            if not after_first:
                result["status"] = "no_updates"
                result["message"] = (
                    "PDF linearizado: nao foram encontradas outras versoes apos o primeiro %%EOF."
                )
            else:
                result["status"] = "orphan_data"
                result["message"] = (
                    "PDF linearizado: dados encontrados apos o primeiro %%EOF, "
                    "mas sem estrutura de atualizacao incremental (sem segundo %%EOF)."
                )
            return result

        version_eof_indices = eof_ends[1:]
        labels_start = 1
    else:
        if len(eof_ends) == 1:
            after_first = trailing_after(eof_ends[0])
            if not after_first:
                result["status"] = "no_updates"
                result["message"] = "Nao foram encontradas outras versoes (nada apos o primeiro %%EOF)."
            else:
                result["status"] = "orphan_data"
                result["message"] = (
                    "Dados encontrados apos o primeiro %%EOF, "
                    "mas sem estrutura de atualizacao incremental (sem segundo %%EOF)."
                )
            return result

        version_eof_indices = eof_ends
        labels_start = 1

    for i, end_pos in enumerate(version_eof_indices, start=labels_start):
        slice_bytes = data[0:end_pos]
        result["versions"].append(
            {
                "version_index": i,
                "end_eof_index": i if not linearized else i + 1,
                "byte_length": len(slice_bytes),
                "sha256": _sha256_bytes(slice_bytes),
            }
        )

    result["version_count"] = len(result["versions"])
    result["message"] = (
        f"{result['version_count']} versao(oes) cumulativa(s) identificada(s)"
        f"{' (PDF linearizado; primeiro %%EOF ignorado)' if linearized else ''}."
    )
    return result


def save_incremental_version_files(
    pdf_path: str, out_dir: Path, analysis: Dict[str, Any]
) -> List[Dict[str, str]]:
    """Grava version_NNN.pdf para cada fatia cumulativa."""
    if not analysis.get("versions"):
        return []

    data = Path(pdf_path).read_bytes()
    eof_ends = find_eof_end_positions(data)
    linearized = analysis.get("linearized", False)
    version_eof_indices = eof_ends[1:] if linearized else eof_ends

    saved: List[Dict[str, str]] = []
    versions_dir = out_dir / "versions"
    versions_dir.mkdir(parents=True, exist_ok=True)

    for i, end_pos in enumerate(version_eof_indices, start=1):
        fname = f"version_{i:03d}.pdf"
        fpath = versions_dir / fname
        fpath.write_bytes(data[0:end_pos])
        saved.append(
            {
                "filename": f"versions/{fname}",
                "version_index": str(i),
                "sha256": _sha256_file(fpath),
                "byte_length": str(fpath.stat().st_size),
            }
        )
    return saved


def _normalize_filter_name(filters: Any) -> List[str]:
    if filters is None:
        return []
    if isinstance(filters, list):
        return [str(f).strip("/") for f in filters]
    return [str(filters).strip("/")]


def _is_valid_jpeg2000_stream(raw: bytes) -> bool:
    """True when raw bytes look like encapsulated JP2/JPX codestream or file format."""
    if len(raw) < 4:
        return False
    if len(raw) >= 8 and raw[4:8] in (b"jP  ", b"jPX "):
        return True
    return raw[:2] == b"\xff\x4f"


def _save_rendered_png(doc: fitz.Document, xref: int, out_path: Path) -> None:
    pix = fitz.Pixmap(doc, xref)
    if pix.n - pix.alpha > 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    pix.save(str(out_path))


def _collect_image_xrefs(doc: fitz.Document) -> List[int]:
    xrefs: List[int] = []
    seen: set[int] = set()
    for page in doc:
        for item in page.get_images(full=True):
            xref = int(item[0])
            if xref not in seen:
                seen.add(xref)
                xrefs.append(xref)
    return sorted(xrefs)


def extract_images(
    pdf_path: str, out_dir: Path, reporter: ProgressFn = None
) -> List[Dict[str, Any]]:
    """Extrai imagens: JPEG/JPX stream bruto via extract_image; demais como PNG."""
    images_dir = out_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    manifest: List[Dict[str, Any]] = []

    doc = fitz.open(pdf_path)
    try:
        xrefs = _collect_image_xrefs(doc)
        total = len(xrefs)
        for idx, xref in enumerate(xrefs):
            if reporter:
                pct = 10 + int(35 * idx / max(total, 1))
                reporter(pct, f"Imagem {idx + 1}/{total} (xref {xref})")

            out_path: Optional[Path] = None
            entry: Dict[str, Any] = {
                "xref": xref,
                "extraction": "unknown",
                "filter": None,
                "width": None,
                "height": None,
            }

            try:
                img_info = doc.extract_image(xref)
            except Exception as exc:
                entry["error"] = str(exc)
                manifest.append(entry)
                continue

            ext = (img_info.get("ext") or "png").lower()
            raw = img_info.get("image") or b""
            entry["width"] = img_info.get("width")
            entry["height"] = img_info.get("height")
            entry["colorspace"] = img_info.get("colorspace")
            entry["bpc"] = img_info.get("bpc")

            try:
                obj = doc.xref_object(xref)
                if "/Filter" in obj:
                    m = re.search(r"/Filter\s*/([^\s\]]+)", obj)
                    if m:
                        entry["filter"] = m.group(1)
            except Exception:
                pass

            if ext in ("jpeg", "jpg") or raw[:2] == b"\xff\xd8":
                fname = f"image_{xref:05d}.jpg"
                out_path = images_dir / fname
                out_path.write_bytes(raw)
                entry["extraction"] = "jpeg_raw_stream"
                entry["filename"] = f"images/{fname}"
                entry["mime"] = "image/jpeg"
            elif ext in JPEG2000_EXTS or entry.get("filter") == JPEG2000_FILTER:
                j2k_ext = ext if ext in JPEG2000_EXTS else "jp2"
                if _is_valid_jpeg2000_stream(raw):
                    fname = f"image_{xref:05d}.{j2k_ext}"
                    out_path = images_dir / fname
                    out_path.write_bytes(raw)
                    entry["extraction"] = "jpeg2000_raw_stream"
                    entry["filename"] = f"images/{fname}"
                    entry["mime"] = "image/jpx" if j2k_ext == "jpx" else f"image/{j2k_ext}"
                else:
                    fname = f"image_{xref:05d}.png"
                    out_path = images_dir / fname
                    try:
                        _save_rendered_png(doc, xref, out_path)
                        entry["extraction"] = "jpeg2000_rendered_png"
                        entry["filename"] = f"images/{fname}"
                        entry["mime"] = "image/png"
                    except Exception as exc:
                        entry["error"] = str(exc)
            elif ext == "png" and raw[:8] == b"\x89PNG\r\n\x1a\n":
                fname = f"image_{xref:05d}.png"
                out_path = images_dir / fname
                out_path.write_bytes(raw)
                entry["extraction"] = "png_native"
                entry["filename"] = f"images/{fname}"
                entry["mime"] = "image/png"
            else:
                fname = f"image_{xref:05d}.png"
                out_path = images_dir / fname
                try:
                    _save_rendered_png(doc, xref, out_path)
                    entry["extraction"] = "rendered_png"
                    entry["filename"] = f"images/{fname}"
                    entry["mime"] = "image/png"
                except Exception as exc:
                    if raw:
                        fname = f"image_{xref:05d}.{ext or 'bin'}"
                        out_path = images_dir / fname
                        out_path.write_bytes(raw)
                        entry["extraction"] = "raw_fallback"
                        entry["filename"] = f"images/{fname}"
                        entry["error_render"] = str(exc)
                    else:
                        entry["error"] = str(exc)

            if entry.get("filename") and out_path.exists():
                entry["sha256"] = _sha256_file(out_path)
                entry["size_bytes"] = out_path.stat().st_size
            manifest.append(entry)
    finally:
        doc.close()

    return manifest


def collect_metadata_text(pdf_path: str) -> Tuple[str, Dict[str, Any]]:
    """Coleta /Info, XMP, trailer e propriedades em texto + dict."""
    lines: List[str] = []
    structured: Dict[str, Any] = {"sources": []}
    lines.append("=" * 72)
    lines.append("RELATORIO DE METADADOS PDF")
    lines.append(f"Arquivo: {Path(pdf_path).name}")
    lines.append(f"Gerado em: {datetime.now(timezone.utc).isoformat()}")
    lines.append("=" * 72)

    doc = fitz.open(pdf_path)
    try:
        lines.append("\n--- Documento (PyMuPDF /Info) ---\n")
        meta = doc.metadata or {}
        structured["fitz_metadata"] = dict(meta)
        for k, v in sorted(meta.items(), key=lambda kv: str(kv[0]).lower()):
            lines.append(f"{k}: {v if v not in (None, '') else '(vazio)'}")

        lines.append("\n--- Contagem ---\n")
        lines.append(f"Paginas: {doc.page_count}")
        lines.append(f"Criptografado: {doc.is_encrypted}")
        lines.append(f"Requer senha: {doc.needs_pass}")
        structured["page_count"] = doc.page_count
        structured["is_encrypted"] = doc.is_encrypted

        xmp = doc.get_xml_metadata() or ""
        structured["has_xmp"] = bool(xmp.strip())
        lines.append("\n--- XMP (XML) ---\n")
        lines.append(xmp if xmp else "(vazio)")

        lines.append("\n--- Catalogo / trailer (pypdf) ---\n")
        try:
            reader = PdfReader(pdf_path)
            structured["pypdf_is_encrypted"] = reader.is_encrypted
            if reader.metadata:
                # Expande o dicionário /Info em linhas ordenadas (não dump cru).
                info_items = {
                    str(k): str(v) for k, v in reader.metadata.items() if v
                }
                structured["pypdf_metadata"] = info_items
                lines.append("Dicionario /Info (campos ordenados):")
                for k, v in sorted(info_items.items(), key=lambda kv: kv[0].lower()):
                    lines.append(f"  {k}: {v}")
            if reader.trailer:
                trailer_plain: Dict[str, Any] = {}
                for key in ("/Root", "/Info", "/ID", "/Size", "/Prev", "/Encrypt"):
                    if key not in reader.trailer:
                        continue
                    obj = reader.trailer[key]
                    lines.extend(_format_trailer_entry_lines(key, obj))
                    if key == "/ID":
                        try:
                            trailer_plain[key] = [
                                (
                                    f"hex:{_pdf_string_raw_bytes(x).hex()}"
                                    if _pdf_string_raw_bytes(x) is not None
                                    else _pdf_scalar_text(x)
                                )
                                for x in obj
                            ]
                        except Exception:
                            trailer_plain[key] = _pdf_scalar_text(obj)
                    elif key in {"/Size", "/Prev"}:
                        trailer_plain[key] = _pdf_value_to_plain(obj, depth=0, max_depth=0)
                    else:
                        trailer_plain[key] = _pdf_value_to_plain(
                            obj, depth=0, max_depth=2 if key != "/Info" else 1
                        )
                structured["trailer"] = trailer_plain
                structured["trailer_keys"] = [str(k) for k in reader.trailer.keys()]
            if reader.xmp_metadata:
                lines.append("\n--- XMP (pypdf) ---\n")
                try:
                    xmp_pypdf = reader.xmp_metadata
                    structured["pypdf_xmp"] = str(xmp_pypdf)
                    lines.append(str(xmp_pypdf))
                except Exception as exc:
                    lines.append(f"(erro ao ler XMP pypdf: {exc})")
        except Exception as exc:
            lines.append(f"Erro pypdf: {exc}")

        lines.append("\n--- Objetos embutidos (nomes) ---\n")
        try:
            names = doc.pdf_catalog()
            lines.append(str(names)[:8000])
        except Exception:
            lines.append("(nao disponivel)")
    finally:
        doc.close()

    text = "\n".join(lines)
    return text, structured


def run_pdf_forensic_extract(
    pdf_path: str,
    out_dir: Path,
    reporter: ProgressFn = None,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    if reporter:
        reporter(5, "Extraindo imagens")

    images = extract_images(pdf_path, out_dir, reporter=reporter)

    if reporter:
        reporter(50, "Coletando metadados")

    meta_text, meta_struct = collect_metadata_text(pdf_path)
    meta_txt_path = out_dir / "metadata_report.txt"
    meta_txt_path.write_text(meta_text, encoding="utf-8")
    meta_json_path = out_dir / "metadata.json"
    meta_json_path.write_text(
        json.dumps(meta_struct, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    if reporter:
        reporter(60, "Analisando assinaturas digitais")

    try:
        signatures_analysis = analyze_pdf_signatures(pdf_path, out_dir)
    except Exception as exc:
        signatures_analysis = {
            "signed": False,
            "signature_count": 0,
            "status": "error",
            "message": f"Falha na analise de assinaturas (extracao continua): {exc}",
            "signatures": [],
            "errors": [str(exc)],
        }

    signatures_json_path = out_dir / "signatures.json"
    signatures_report_path = out_dir / "signatures_report.txt"

    if reporter:
        reporter(72, "Analisando versoes incrementais")

    inc_analysis = analyze_incremental_versions(pdf_path)
    inc_report_path = out_dir / "incremental_report.txt"
    inc_lines = [
        "RELATORIO — VERSOES INCREMENTAIS (%%EOF)",
        f"Linearizado: {inc_analysis.get('linearized')}",
        f"Marcadores %%EOF: {inc_analysis.get('eof_count')}",
        f"Status: {inc_analysis.get('status')}",
        f"Mensagem: {inc_analysis.get('message')}",
        "",
    ]
    for v in inc_analysis.get("versions") or []:
        inc_lines.append(
            f"Versao {v.get('version_index')}: {v.get('byte_length')} bytes, "
            f"SHA-256 {v.get('sha256', '')[:16]}…"
        )
    inc_report_path.write_text("\n".join(inc_lines), encoding="utf-8")

    version_files: List[Dict[str, str]] = []
    if inc_analysis.get("versions"):
        version_files = save_incremental_version_files(pdf_path, out_dir, inc_analysis)

    manifest = {
        "images": images,
        "incremental": inc_analysis,
        "signatures": {
            "signed": signatures_analysis.get("signed"),
            "signature_count": signatures_analysis.get("signature_count"),
            "status": signatures_analysis.get("status"),
            "message": signatures_analysis.get("message"),
        },
        "version_files": version_files,
        "metadata_txt": "metadata_report.txt",
        "signatures_json": "signatures.json",
        "signatures_report": "signatures_report.txt",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path = out_dir / "extract_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    if reporter:
        reporter(90, "Extracao concluida")

    return {
        "image_count": len([i for i in images if i.get("filename")]),
        "images_manifest": images,
        "metadata_report_path": str(meta_txt_path),
        "metadata_json_path": str(meta_json_path),
        "incremental_report_path": str(inc_report_path),
        "incremental_analysis": inc_analysis,
        "signatures_analysis": signatures_analysis,
        "signatures_json_path": str(signatures_json_path),
        "signatures_report_path": str(signatures_report_path),
        "signature_count": int(signatures_analysis.get("signature_count") or 0),
        "pdf_signed": bool(signatures_analysis.get("signed")),
        "version_files": version_files,
        "extract_manifest_path": str(manifest_path),
        "extract_bundle_dir": str(out_dir),
    }
