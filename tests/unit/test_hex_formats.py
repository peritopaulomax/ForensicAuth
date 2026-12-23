"""Leitores de imagem, áudio, vídeo e ZIP: resumo, campos na posição certa e sinais de adulteração.

As amostras são sintéticas, em tests/fixtures/containers/estrutura.*.
"""

from __future__ import annotations

import io
import random
import struct
import zipfile
import zlib
from pathlib import Path

import pytest
from forensics.binary_map.engine import build_map
from forensics.binary_map.index_store import open_index, overlay_fields, write_index

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "containers"

SAMPLES = {
    "estrutura.aac": ("aac", "LC · 16.000 Hz · mono"),
    "estrutura.amr": ("amr", "8.000 Hz · 12,2 kbit/s · 21 quadros · 0:00,42"),
    "estrutura.docx": ("zip", "3 entradas · Perito Exemplo"),
    "estrutura.flac": ("flac", "16.000 Hz · 16 bits · mono · 16 quadros · 0:01,00"),
    "estrutura.gif": ("gif", "64 × 48 · 5 imagens · 0:01,00"),
    "estrutura.jp2": ("jp2", "64 × 48 · 3 componentes"),
    "estrutura.tif": ("tiff", "64 × 48 · LZW"),
    "estrutura.ts": ("mpegts", "vídeo H.264 · áudio AAC · 62 pacotes"),
    "estrutura.webm": ("matroska", "V_VP8 64 × 48 · A_OPUS · 10 quadros"),
    "estrutura.webp": ("riff", "64 × 48"),
    "estrutura.wmv": ("asf", "WMV2 · 64 × 48 · WMA 2"),
}


def _map(tmp_path: Path, data: bytes, name: str) -> dict:
    path = tmp_path / name
    path.write_bytes(data)
    payload = build_map(path, name)
    assert sum(r["length"] for r in payload["coverage"]) == len(data)
    return payload


def _sample(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _find(payload: dict, *path: str) -> dict:
    parent = 1
    node = None
    for label in path:
        node = next(n for n in payload["nodes"] if n["parent_id"] == parent and n["label"] == label)
        parent = node["id"]
    return node


def _codes(payload: dict) -> list[str]:
    return [f["code"] for f in payload["findings"]]


def _raw(data: bytes, node: dict, part: int = 0) -> bytes:
    start, length = node["ranges"][part]
    return data[start : start + length]


@pytest.mark.parametrize("name", SAMPLES)
def test_sample_reads_clean_and_every_byte_has_an_item(tmp_path, name):
    kind, display = SAMPLES[name]
    data = _sample(name)
    payload = _map(tmp_path, data, name)
    assert payload["format"] == kind
    assert payload["nodes"][0]["display"].startswith(display)
    assert not payload["partial"]
    # Ao receber o manifesto C2PA, a amostra TIFF ganhou outro IFD no fim; o antigo ficou sem referência.
    assert _codes(payload) == (["GEN_UNREFERENCED"] if name == "estrutura.tif" else [])
    index = tmp_path / "e" / "h" / "i.sqlite"
    write_index(index, payload)
    conn = open_index(index)
    try:
        fields, _truncated = overlay_fields(conn, 0, len(data))
    finally:
        conn.close()
    seen = [0] * len(data)
    for field in fields:
        for start, length in field["ranges"]:
            for i in range(start, start + length):
                seen[i] += 1
    assert set(seen) == {1}


@pytest.mark.parametrize("name", SAMPLES)
def test_damage_never_breaks_the_reader(tmp_path, name):
    rng = random.Random(name)
    data = _sample(name)
    for turn in range(25):
        broken = bytearray(data)
        at = rng.randrange(len(broken))
        if turn % 4 == 0:
            broken = broken[: max(16, at)]
        elif turn % 4 == 1:
            del broken[at : at + rng.randrange(1, 300)]
        elif turn % 4 == 2:
            broken[at:at] = rng.randbytes(rng.randrange(1, 300))
        else:
            for _ in range(4):
                broken[rng.randrange(len(broken))] = rng.randrange(256)
        payload = _map(tmp_path, bytes(broken), name)
        assert all(0 <= a and a + n <= len(broken) for node in payload["nodes"] for a, n in node["ranges"])


@pytest.mark.parametrize("name", [n for n in SAMPLES if n not in ("estrutura.webp",)])
def test_appended_bytes_are_reported(tmp_path, name):
    payload = _map(tmp_path, _sample(name) + b"\xaa\xbb\xcc" * 20, name)
    expected = "GEN_UNREFERENCED" if name.endswith(".tif") else "GEN_TRAILING"
    assert expected in _codes(payload)


# Áudio


def test_aac_is_not_taken_for_mp3_and_config_change_is_reported(tmp_path):
    data = _sample("estrutura.aac")
    payload = _map(tmp_path, data, "a.aac")
    frame = _find(payload, "Quadro 0")
    size = frame["ranges"][0][1]
    other = bytearray(data[:size])
    other[3] = (other[3] & 0x3F) | 0x80  # mono para estéreo
    payload = _map(tmp_path, data + bytes(other), "a.aac")
    assert _codes(payload) == ["GEN_FIELD"]
    assert payload["findings"][0]["ranges"][0][0] == len(data)


def test_amr_modes_and_inserted_bytes(tmp_path):
    data = _sample("estrutura.amr")
    payload = _map(tmp_path, data, "a.amr")
    assert payload["summary"]["modes"] == {"12,2 kbit/s": 19, "silêncio": 1, "sem dados": 1}
    assert [round(u["time"], 2) for u in payload["units"][:3]] == [0, 0.02, 0.04]
    at = 6 + 32 * 8
    payload = _map(tmp_path, data[:at] + b"\xff" * 9 + data[at:], "a.amr")
    assert _codes(payload) == ["GEN_UNKNOWN"]
    assert payload["findings"][0]["ranges"] == [[at, 9]]
    assert payload["summary"]["frames"] == 21


def test_flac_changed_byte_fails_the_frame_crc(tmp_path):
    data = bytearray(_sample("estrutura.flac"))
    start, length = _find(_map(tmp_path, bytes(data), "a.flac"), "Quadro 5")["ranges"][0]
    data[start + length // 2] ^= 1
    payload = _map(tmp_path, bytes(data), "a.flac")
    assert _codes(payload) == ["GEN_CHECKSUM"]
    assert payload["findings"][0]["ranges"] == [[start, length]]


def test_flac_removed_frame_breaks_numbering_and_total(tmp_path):
    data = _sample("estrutura.flac")
    start, length = _find(_map(tmp_path, data, "a.flac"), "Quadro 5")["ranges"][0]
    payload = _map(tmp_path, data[:start] + data[start + length :], "a.flac")
    assert _codes(payload) == ["GEN_FIELD", "GEN_FIELD"]
    assert "salta de 5 para 6" in payload["findings"][1]["message"]


def test_id3_before_flac_and_aac_does_not_turn_them_into_mp3(tmp_path):
    flac = _sample("estrutura.flac")
    payload = _map(tmp_path, flac, "a.flac")
    assert payload["format"] == "flac"
    assert _find(payload, "ID3v2", "GEOB")["display"].startswith("Manifesto C2PA")
    plain = _map(tmp_path, flac[flac.index(b"fLaC") :], "b.flac")
    assert plain["format"] == "flac" and plain["findings"] == []
    title = b"TIT2" + (6).to_bytes(4, "big") + b"\0\0" + b"\x03Teste"
    tag = b"ID3\x04\0\0" + bytes([0, 0, 0, len(title) + 20]) + title + bytes(20)
    payload = _map(tmp_path, tag + _sample("estrutura.aac"), "c.aac")
    assert payload["format"] == "aac" and payload["findings"] == []
    assert _find(payload, "ID3v2", "TIT2")["display"] == "Teste"


def test_mp3_tag_cut_by_the_end_stays_inside_the_file(tmp_path):
    payload = _map(tmp_path, b"ID3\x03\0\0\0\0\x7f\x7f" + bytes(300), "a.mp3")
    assert payload["format"] == "mp3" and "GEN_SIZE" in _codes(payload)
    assert all(a + n <= 310 for node in payload["nodes"] for a, n in node["ranges"])


def test_flac_crc_functions():
    from forensics.binary_map.readers.audio_frames import crc8, crc16

    def slow(raw: bytes, poly: int, bits: int) -> int:
        crc = 0
        for byte in raw:
            crc ^= byte << (bits - 8)
            for _ in range(8):
                crc = ((crc << 1) ^ poly if crc >> (bits - 1) else crc << 1) & ((1 << bits) - 1)
        return crc

    for size in (0, 1, 2, 7, 100, 101):
        raw = random.Random(size).randbytes(size)
        assert crc8(raw) == slow(raw, 0x07, 8)
        assert crc16(raw) == slow(raw, 0x8005, 16)


# Vídeo


def test_ts_lost_packet_is_a_continuity_jump(tmp_path):
    data = _sample("estrutura.ts")
    payload = _map(tmp_path, data, "a.ts")
    assert payload["summary"]["packets"] == len(data) // 188
    assert _find(payload, "Pacotes antes do primeiro quadro", "PID 0", "Tabela PAT", "Programa 1")["display"] == "PID 4096"
    video = [i for i in range(0, len(data), 188) if (data[i + 1] & 31) << 8 | data[i + 2] == 256 and data[i + 3] & 0x10]
    payload = _map(tmp_path, data[: video[3]] + data[video[3] + 188 :], "a.ts")
    assert _codes(payload) == ["TS_CONTINUITY"]
    assert payload["findings"][0]["data"]["first"][0]["pid"] == 256


def test_ts_with_arrival_time_and_lost_sync(tmp_path):
    data = _sample("estrutura.ts")
    camera = b"".join(struct.pack(">I", i) + data[i : i + 188] for i in range(0, len(data), 188))
    payload = _map(tmp_path, camera, "a.m2ts")
    assert payload["format"] == "mpegts" and payload["summary"]["packet_size"] == 192 and payload["findings"] == []
    at = 188 * 20
    payload = _map(tmp_path, data[:at] + b"\x11" * 50 + data[at:], "a.ts")
    assert _codes(payload) == ["GEN_UNKNOWN"]
    assert payload["findings"][0]["ranges"] == [[at, 50]]


def test_matroska_blocks_have_time_and_index_is_checked(tmp_path):
    data = _sample("estrutura.webm")
    payload = _map(tmp_path, data, "a.webm")
    assert payload["summary"]["format_label"] == "WebM"
    assert [round(u["time"], 1) for u in payload["units"]] == [i / 10 for i in range(10)]
    unit = payload["units"][3]
    node = next(n for n in payload["nodes"] if n["id"] == unit["node_id"])
    assert node["label"] == "Dados" and node["ranges"] == [[unit["offset"], unit["size"]]]
    cluster = next(n for n in payload["nodes"] if n["label"] == "Grupo (Cluster)")["ranges"][0][0]
    # Um elemento Void a mais antes do primeiro grupo desloca tudo o que o índice aponta.
    size = data.index(b"\x18\x53\x80\x67") + 4
    total = struct.pack(">Q", struct.unpack(">Q", data[size : size + 8])[0] + 7)
    payload = _map(tmp_path, data[:size] + total + data[size + 8 : cluster] + b"\xec\x85" + bytes(5) + data[cluster:], "a.webm")
    assert _codes(payload) == ["GEN_POINTER"]
    assert _codes(_map(tmp_path, data[:-20], "a.webm")) == ["GEN_SIZE"]


def test_asf_header_disagrees_with_a_cut_file(tmp_path):
    data = _sample("estrutura.wmv")
    payload = _map(tmp_path, data, "a.wmv")
    assert payload["summary"]["format_label"] == "WMV"
    packet = _find(payload, "Dados", "Pacote 0")["ranges"][0][1]
    payload = _map(tmp_path, data[: _find(payload, "Dados", "Pacote 1")["ranges"][0][0]], "a.wmv")
    assert packet > 0 and payload["summary"]["frames"] == 1
    assert {"GEN_SIZE", "GEN_FIELD"} == set(_codes(payload))


def test_cut_matroska_element_is_not_a_checksum_error(tmp_path):
    from zlib import crc32

    tags = b"\xec\x84\0\0\0\0"
    body = b"\xbf\x84" + struct.pack("<I", crc32(tags)) + tags
    ebml = b"\x1a\x45\xdf\xa3" + bytes([0x80 | 12]) + body
    assert _codes(_map(tmp_path, ebml, "a.mkv")) == []
    assert _codes(_map(tmp_path, ebml[:-1] + b"\1", "a.mkv")) == ["GEN_CHECKSUM"]
    assert _codes(_map(tmp_path, ebml[:-2], "a.mkv")) == ["GEN_SIZE"]


# Imagem


def test_tiff_value_outside_the_entry_marks_both_places(tmp_path):
    data = _sample("estrutura.tif")
    payload = _map(tmp_path, data, "a.tif")
    model = _find(payload, "IFD 0", "Modelo")
    assert model["display"] == "Modelo X" and len(model["ranges"]) == 2
    assert _raw(data, model, 1) == b"Modelo X\0"


def test_exif_inside_webp(tmp_path):
    payload = _map(tmp_path, _sample("estrutura.webp"), "a.webp")
    inner = ("RIFF WEBP", "EXIF", "TIFF interno")
    assert _find(payload, *inner, "IFD 0", "Fabricante")["display"] == "Fabrica"
    assert _find(payload, *inner, "IFD Exif", "Data original")["display"] == "2026:12:23 09:00:00"
    assert _find(payload, *inner, "IFD Exif", "Tempo de exposição")["display"] == "1/125 s"
    assert _find(payload, *inner, "IFD GPS", "Latitude")["display"] == "23° 33′ 1,5″"


def test_tiff_loop_and_pointer_outside(tmp_path):
    entry = struct.pack("<HHII", 271, 2, 50, 9999)
    data = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", 1) + entry + struct.pack("<I", 8)
    payload = _map(tmp_path, data, "a.tif")
    assert _codes(payload) == ["GEN_SIZE", "GEN_SIZE"]


def test_gif_time_and_cut(tmp_path):
    data = _sample("estrutura.gif")
    payload = _map(tmp_path, data, "a.gif")
    assert [round(u["time"], 1) for u in payload["units"]] == [0, 0.2, 0.4, 0.6, 0.8]
    assert set(_codes(_map(tmp_path, data[:-40], "a.gif"))) == {"GEN_SIZE"}


def test_jpeg2000_markers(tmp_path):
    data = _sample("estrutura.jp2")
    payload = _map(tmp_path, data, "a.jp2")
    assert _find(payload, "jp2h", "ihdr", "Largura")["display"] == "64 px"
    assert _find(payload, "jp2c", "SIZ")["display"] == "64 × 48 · 3 componentes"
    assert _raw(data, _find(payload, "jp2c", "EOC")) == b"\xff\xd9"


# ZIP


def _zip(*items: tuple[str, bytes], method=zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as z:
        for name, body in items:
            z.writestr(zipfile.ZipInfo(name, (2026, 12, 23, 10, 0, 0)), body, method)
    return out.getvalue()


def test_docx_shows_properties_without_a_position(tmp_path):
    payload = _map(tmp_path, _sample("estrutura.docx"), "a.docx")
    assert payload["summary"]["format_label"] == "DOCX"
    author = _find(payload, "Propriedades do documento", "Salvo por último por")
    assert author["display"] == "Outra Pessoa" and author["ranges"] == [] and author["view"] == "derived"
    assert _find(payload, "word/document.xml", "Data e hora")["display"] == "23/12/2026 10:00:00"


def test_zip_entry_checks(tmp_path):
    good = _zip(("a.txt", b"conteudo " * 9), ("b.txt", b"outro"), method=zipfile.ZIP_STORED)
    assert _codes(_map(tmp_path, good, "a.zip")) == []

    changed = good.replace(b"conteudo conteudo", b"conteudo CONTEUDO", 1)
    assert _codes(_map(tmp_path, changed, "a.zip")) == ["GEN_CHECKSUM"]

    dated = bytearray(good)
    dated[12] ^= 1  # dia, só no cabeçalho local
    payload = _map(tmp_path, bytes(dated), "a.zip")
    assert _codes(payload) == ["GEN_FIELD"] and "data" in payload["findings"][0]["message"]


def test_zip_entry_missing_from_directory_and_hidden_bytes(tmp_path):
    whole = _zip(("a.txt", b"primeiro"), ("b.txt", b"segundo"), method=zipfile.ZIP_STORED)
    second = whole.index(b"PK\x03\x04", 4)
    directory = whole.index(b"PK\x01\x02")
    following = whole.index(b"PK\x01\x02", directory + 4)
    end = whole.index(b"PK\x05\x06")
    # Tira a segunda entrada do diretório, mas deixa o conteúdo no arquivo.
    kept = whole[:following]
    tail = bytearray(whole[end:])
    struct.pack_into("<HHI", tail, 8, 1, 1, following - directory)
    payload = _map(tmp_path, kept + bytes(tail), "a.zip")
    assert _codes(payload) == ["GEN_UNREFERENCED"]
    assert payload["findings"][0]["ranges"][0][0] == second

    secret = b"dados escondidos aqui"
    moved = bytearray(whole[:directory] + secret + whole[directory:])
    struct.pack_into("<I", moved, end + len(secret) + 16, directory + len(secret))
    payload = _map(tmp_path, bytes(moved), "a.zip")
    assert _codes(payload) == ["GEN_UNREFERENCED"]
    assert payload["findings"][0]["ranges"] == [[directory, len(secret)]]


def test_zip_bomb_is_not_inflated(tmp_path, monkeypatch):
    monkeypatch.setattr("forensics.binary_map.readers.ziparchive.CRC_BUDGET", 100_000)
    payload = _map(tmp_path, _zip(("grande.bin", bytes(5_000_000))), "a.zip")
    assert payload["summary"]["crc_unchecked"] == 1 and payload["findings"] == []


def test_document_properties_reject_entities(tmp_path):
    bomb = b'<!DOCTYPE a [<!ENTITY x "xxxxxxxx">]><a><creator>&x;</creator></a>'
    payload = _map(tmp_path, _zip(("[Content_Types].xml", b"<a/>"), ("word/document.xml", b"<a/>"), ("docProps/core.xml", bomb)), "a.docx")
    assert "document" not in payload["summary"]


@pytest.mark.parametrize("name", ["estrutura.aac", "estrutura.amr", "estrutura.flac", "estrutura.webm", "estrutura.wmv", "estrutura.ts"])
def test_item_limit_is_declared_and_not_counted_as_read(tmp_path, monkeypatch, name):
    # No WebM, o cabeçalho com as faixas já ocupa mais de 200 itens.
    limit = 400 if name.endswith(".webm") else 40
    monkeypatch.setattr("forensics.binary_map.readers.base.MAX_DETAIL", limit)
    monkeypatch.setattr("forensics.binary_map.readers.base.MAX_NODES", limit + 4)
    data = _sample(name)
    full = build_map(FIXTURES / name, name)
    monkeypatch.undo()
    whole = build_map(FIXTURES / name, name)
    assert full["partial"] and full["findings"] == []
    assert full["summary"]["frames"] == whole["summary"]["frames"]
    assert any(n["label"] == "Itens não expandidos" for n in full["nodes"])
    assert full["coverage_summary"]["bytes"]["field"] < whole["coverage_summary"]["bytes"]["field"]
    assert len(data) == full["file_size"]


def _png(*chunks: tuple[bytes, bytes]) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return b"\x89PNG\r\n\x1a\n" + b"".join(chunk(*c) for c in chunks)


_IHDR = (b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
_IDAT = (b"IDAT", zlib.compress(b"\0" + bytes(6)))


def test_png_reads_each_field_and_marks_the_wrong_crc(tmp_path):
    data = _png(_IHDR, (b"tIME", struct.pack(">HBBBBB", 2026, 12, 23, 10, 20, 30)), (b"tEXt", b"Software\0GIMP"), _IDAT, (b"IEND", b""))
    payload = _map(tmp_path, data, "a.png")
    assert payload["nodes"][0]["display"] == "2 × 1 · RGB, 24 bits por pixel" and payload["findings"] == []
    assert _find(payload, "IHDR", "Largura")["display"] == "2 px"
    assert _find(payload, "tIME")["display"] == "23/12/2026 10:20:30 UTC"
    assert _find(payload, "tEXt")["display"] == "Software: GIMP"
    broken = bytearray(data)
    broken[19] ^= 1
    payload = _map(tmp_path, bytes(broken), "a.png")
    assert _codes(payload) == ["GEN_CHECKSUM"]
    assert _find(payload, "IHDR", "CRC")["finding"] == "high"
    assert _codes(_map(tmp_path, data + b"extra", "a.png")) == ["GEN_TRAILING"]
    assert "GEN_SIZE" in _codes(_map(tmp_path, data[:60], "a.png"))


def _bmp(width: int = 3, height: int = 2, gap: bytes = b"") -> bytes:
    pixels = bytes(((width * 24 + 31) // 32) * 4 * abs(height))
    start = 54 + len(gap)
    return struct.pack("<2sIHHI", b"BM", start + len(pixels), 0, 0, start) + struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, 0, 0, 0, 0, 0) + gap + pixels


def test_bmp_reads_each_field_and_reports_hidden_and_extra_bytes(tmp_path):
    payload = _map(tmp_path, _bmp(), "a.bmp")
    assert payload["nodes"][0]["display"] == "3 × 2 · 24 bits" and payload["findings"] == []
    assert _codes(_map(tmp_path, _bmp(gap=b"oculto!!"), "a.bmp")) == ["GEN_UNKNOWN"]
    assert set(_codes(_map(tmp_path, _bmp() + b"fim", "a.bmp"))) == {"GEN_FIELD", "GEN_TRAILING"}
    assert "GEN_SIZE" in _codes(_map(tmp_path, _bmp()[:-4], "a.bmp"))


def _box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind + body


def test_mov_dates_rotation_and_apple_tags(tmp_path):
    seconds = 3_880_000_000
    turn = struct.pack(">9i", 0, 65536, 0, -65536, 0, 0, 1080 << 16, 0, 1 << 30)
    mvhd = _box(b"mvhd", struct.pack(">IIIII", 0, seconds, seconds, 600, 1200) + struct.pack(">iH10x", 65536, 256) + turn + bytes(24) + struct.pack(">I", 2))
    names = b"com.apple.quicktime.model"
    keys = _box(b"keys", struct.pack(">II", 0, 1) + _box(b"mdta", names))
    item = struct.pack(">I", 8 + 16 + 9) + struct.pack(">I", 1) + _box(b"data", struct.pack(">II", 1, 0) + b"iPhone 15")
    # No MOV, meta não tem versão e opções.
    meta = _box(b"meta", _box(b"hdlr", bytes(8) + b"mdta" + bytes(13)) + keys + _box(b"ilst", item))
    payload = _map(tmp_path, _box(b"ftyp", b"qt  " + bytes(4) + b"qt  ") + _box(b"moov", mvhd + meta), "a.mov")
    assert payload["findings"] == []
    assert _find(payload, "moov", "mvhd", "Data de criação")["display"] == "13/12/2026 09:46:40 UTC"
    assert _find(payload, "moov", "mvhd", "Matriz de exibição")["display"].startswith("girar 90°")
    assert _find(payload, "moov", "mvhd")["display"].startswith("0:02,00")
    assert _find(payload, "moov", "meta", "ilst", "Modelo")["display"] == "iPhone 15"


def test_finding_marks_only_its_own_item(tmp_path):
    payload = _map(tmp_path, _sample("estrutura.gif") + b"fim do arquivo", "a.gif")
    own = [n for n in payload["nodes"] if n["finding"]]
    assert len(own) == 1 and own[0]["finding"] == "medium"
    assert payload["nodes"][0]["has_finding"] is True


_EXPLAINED = sorted(p.name for p in FIXTURES.iterdir())


@pytest.mark.parametrize("name", _EXPLAINED)
def test_every_field_is_explained_except_names_chosen_by_the_author(tmp_path, name):
    payload = _map(tmp_path, (FIXTURES / name).read_bytes(), name)
    authored = {"xml": {"xml_element", "xml_attribute"}}.get(payload["format"], set())
    missing = {n["label"] for n in payload["nodes"] if not n["help"] and n["type"] not in authored and not n["label"].startswith("/")}
    if payload["format"] == "json":
        return
    assert missing == set()
