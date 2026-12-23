"""Identificação por assinatura, sem confiar na extensão."""

from __future__ import annotations

from forensics.binary_map.source import ByteSource

EXT_BY_FORMAT = {
    "ogg_opus": {".opus", ".ogg", ".oga"},
    "mp3": {".mp3"},
    "isobmff": {".mp4", ".mov", ".m4a", ".m4v", ".heic", ".heif"},
    "heic": {".heic", ".heif"},
    "jpeg": {".jpg", ".jpeg"},
    "png": {".png"},
    "tiff": {".tif", ".tiff"},
    "bmp": {".bmp"},
    "aac": {".aac"},
    "mpegts": {".ts", ".mts", ".m2ts"},
    "jp2": {".jp2", ".jpx", ".j2k"},
    "jbig2": {".jb2", ".jbig2"},
    "pdf": {".pdf"},
    "zip": {".zip", ".docx", ".xlsx"},
    "xml": {".xml", ".xmp", ".svg", ".plist", ".kml", ".gpx", ".xsd", ".xsl", ".rss"},
    "json": {".json", ".geojson"},
}


def identify(src: ByteSource, filename: str = "") -> dict:
    head = src.read(0, min(64, src.size))
    fmt = "unknown"
    marked = _marked_text(head)
    if marked:
        fmt = marked
    elif head.startswith(b"OggS"):
        fmt = "ogg_opus"
    elif head.startswith(b"ID3") or _mp3_sync(head):
        fmt = "mp3"
    elif len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        fmt = "heic" if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc") else "isobmff"
    elif head.startswith(b"\xff\xd8\xff"):
        fmt = "jpeg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt = "png"
    elif head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        fmt = "tiff"
    elif head.startswith(b"BM"):
        fmt = "bmp"
    elif head.startswith(b"%PDF"):
        fmt = "pdf"
    elif head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        fmt = "zip"
    elif head.startswith(b"\x00\x00\x00\x0cjP  ") or head.startswith(b"\xff\x4f\xff\x51"):
        fmt = "jp2"
    elif head.startswith(b"\x97JB2\r\n\x1a\n"):
        fmt = "jbig2"
    elif _looks_ts(src):
        fmt = "mpegts"
    elif _aac_sync(head):
        fmt = "aac"
    elif head.lstrip().startswith(b"<"):
        fmt = "xml"
    elif head.lstrip()[:1] in (b"{", b"["):
        fmt = "json"
    ext = ""
    if filename and "." in filename:
        ext = "." + filename.rsplit(".", 1)[-1].lower()
    mismatch = bool(ext and fmt != "unknown" and ext not in EXT_BY_FORMAT.get(fmt, set()) and not _ext_ok(fmt, ext))
    return {"format": fmt, "extension": ext, "extension_mismatch": mismatch}


def _marked_text(head: bytes) -> str | None:
    """XML ou JSON que começa com BOM. Antes do MP3: FF FE também parece sincronismo de áudio."""
    for mark, encoding in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if head.startswith(mark):
            text = head[len(mark) :].decode(encoding, "ignore").lstrip()
            return {"<": "xml", "{": "json", "[": "json"}.get(text[:1])
    return None


def _ext_ok(fmt: str, ext: str) -> bool:
    if fmt == "isobmff" and ext in {".mp4", ".mov", ".m4a", ".m4v"}:
        return True
    if fmt == "heic" and ext in {".heic", ".heif", ".hif"}:
        return True
    return ext in EXT_BY_FORMAT.get(fmt, set())


def _mp3_sync(head: bytes) -> bool:
    return len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0


def _aac_sync(head: bytes) -> bool:
    return len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xF6) == 0xF0


def _looks_ts(src: ByteSource) -> bool:
    if src.size < 188 * 3:
        return False
    hits = 0
    for i in range(3):
        if src.read(i * 188, 1) == b"\x47":
            hits += 1
    return hits == 3
