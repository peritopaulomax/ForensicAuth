"""Leitor RIFF: campos de WAV e AVI, posições exatas, arquivo cortado e conferência do índice."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from forensics.binary_map.engine import build_map
from forensics.binary_map.index_store import open_index, overlay_fields, write_index


def chunk(name: bytes, body: bytes) -> bytes:
    return name + struct.pack("<I", len(body)) + body + b"\0" * (len(body) % 2)


def listed(form: bytes, *items: bytes, magic: bytes = b"LIST") -> bytes:
    return chunk(magic, form + b"".join(items))


def fmt_body(code=1, channels=1, rate=8000, bits=16, speed=None) -> bytes:
    block = channels * bits // 8
    return struct.pack("<HHIIHH", code, channels, rate, speed or rate * block, block, bits)


SAMPLES = bytes(range(256)) * 75  # 19.200 bytes: 1,2 s em 8 kHz mono de 16 bits


def wav(*extra: bytes, fmt=None, data=SAMPLES) -> bytes:
    return listed(b"WAVE", chunk(b"fmt ", fmt or fmt_body()), *extra, chunk(b"data", data), magic=b"RIFF")


FRAMES = [b"quadro-%02d-" % i * (3 + i % 2) for i in range(6)]


def avi(frames=FRAMES, declared=None, index=None, in_index=None) -> bytes:
    declared = len(frames) if declared is None else declared
    avih = struct.pack("<10I16x", 40_000, 0, 0, 0x10, declared, 0, 1, 0, 64, 48)
    strh = struct.pack("<4s4sIHHIIIIIIII4h", b"vids", b"MJPG", 0, 0, 0, 0, 1, 25, 0, declared, 0, 0xFFFFFFFF, 0, 0, 0, 64, 48)
    strf = struct.pack("<IiiHH4sIiiII", 40, 64, 48, 1, 24, b"MJPG", 0, 0, 0, 0, 0)
    blocks, entries, at = [], [], 4
    for i, frame in enumerate(frames):
        block = chunk(b"00dc", frame)
        if in_index is None or i in in_index:
            entries.append(struct.pack("<4sIII", b"00dc", 0x10 if i % 3 == 0 else 0, at, len(frame)))
        blocks.append(block)
        at += len(block)
    return listed(
        b"AVI ",
        listed(b"hdrl", chunk(b"avih", avih), listed(b"strl", chunk(b"strh", strh), chunk(b"strf", strf))),
        listed(b"movi", *blocks),
        chunk(b"idx1", b"".join(entries) if index is None else index),
        magic=b"RIFF",
    )


def _map(tmp_path: Path, data: bytes, name: str = "a.wav", exact: bool = True) -> dict:
    path = tmp_path / name
    path.write_bytes(data)
    payload = build_map(path, name)
    assert sum(r["length"] for r in payload["coverage"]) == len(data)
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
    if exact:
        assert set(seen) == {1}, "todo byte leva a um único item"
    return payload


def _kids(payload: dict, parent: dict | None = None) -> list[dict]:
    parent_id = parent["id"] if parent else 1
    return [n for n in payload["nodes"] if n["parent_id"] == parent_id]


def _find(payload: dict, *path: str) -> dict:
    node = None
    for label in path:
        node = next(n for n in _kids(payload, node) if n["label"] == label)
    return node


def _raw(data: bytes, node: dict) -> bytes:
    start, length = node["ranges"][0]
    return data[start : start + length]


def _codes(payload: dict) -> list[tuple[str, str]]:
    return [(f["code"], f["severity"]) for f in payload["findings"]]


def test_wav_fields(tmp_path):
    data = wav(listed(b"INFO", chunk(b"ISFT", b"Gravador\0"), chunk(b"INAM", "Ação\0".encode("cp1252"))))
    payload = _map(tmp_path, data)
    assert payload["format"] == "wav" and payload["findings"] == []
    assert payload["nodes"][0]["display"] == "PCM · 16 bits · 8.000 Hz · mono · 0:01,20"
    assert payload["summary"]["duration_s"] == 1.2
    rate = _find(payload, "RIFF WAVE", "fmt", "Taxa de amostragem")
    assert rate["display"] == "8.000 Hz" and _raw(data, rate) == struct.pack("<I", 8000)
    assert _find(payload, "RIFF WAVE", "LIST INFO", "ISFT (Programa)")["display"] == "Gravador"
    assert _find(payload, "RIFF WAVE", "LIST INFO", "INAM (Título)")["display"] == "Ação"
    samples = _kids(payload, _find(payload, "RIFF WAVE", "data"))[2:]
    assert [n["label"] for n in samples] == ["0:00,00 a 0:01,00", "0:01,00 a 0:01,20"]
    assert b"".join(_raw(data, n) for n in samples) == SAMPLES
    assert payload["coverage_summary"]["bytes"]["opaque"] == len(SAMPLES)


def test_broadcast_wave_and_markers(tmp_path):
    bext = struct.pack("<256s32s32s10s8sQH64s190x", b"Oitiva", b"Zoom H5", b"", b"2026-12-23", b"10:20:30", 8000 * 3661, 1, b"")
    cue = struct.pack("<I", 1) + struct.pack("<II4sIII", 1, 0, b"data", 0, 0, 4000)
    payload = _map(tmp_path, wav(chunk(b"bext", bext + b"A=PCM"), chunk(b"cue ", cue), listed(b"adtl", chunk(b"labl", struct.pack("<I", 1) + b"inicio\0"))))
    assert _find(payload, "RIFF WAVE", "bext")["display"] == "Zoom H5 · 2026-12-23 · 10:20:30"
    assert "01:01:01,00" in _find(payload, "RIFF WAVE", "bext", "Referência de tempo")["display"]
    assert _find(payload, "RIFF WAVE", "bext", "Histórico de codificação")["display"] == "A=PCM"
    assert _find(payload, "RIFF WAVE", "cue", "Marcador 1")["display"] == "amostra 4.000 · 0:00,50"
    assert _find(payload, "RIFF WAVE", "LIST adtl", "labl")["display"] == "marcador 1: inicio"


def test_rf64_uses_64_bit_sizes(tmp_path):
    inner = chunk(b"fmt ", fmt_body()) + b"data\xff\xff\xff\xff" + SAMPLES
    ds64 = chunk(b"ds64", struct.pack("<QQQI", 4 + 36 + len(inner), len(SAMPLES), len(SAMPLES) // 2, 0))
    payload = _map(tmp_path, b"RF64\xff\xff\xff\xffWAVE" + ds64 + inner)
    assert payload["findings"] == []
    assert _find(payload, "RF64 WAVE", "data")["display"] == "0:01,20 · 19.200 bytes"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (wav() + b"LIXO" * 4, [("GEN_TRAILING", "medium")]),
        (wav()[:-1000], [("GEN_SIZE", "medium")]),
        (wav(fmt=fmt_body(speed=99)), [("GEN_FIELD", "medium")]),
        (wav(data=SAMPLES[:-1]), [("GEN_SIZE", "low")]),
        (wav(chunk(b"fact", struct.pack("<I", 5))), [("GEN_FIELD", "low")]),
        (wav(chunk(b"fact", struct.pack("<I", 9600))), []),
        (wav(chunk(b"data", SAMPLES)), [("GEN_OVERLAP", "medium")]),
        (wav(chunk(b"JUNK", b"\0" * 28)), []),
        # Gravador que morreu antes de voltar ao início: tamanhos zerados.
        (b"RIFF\0\0\0\0WAVE" + chunk(b"fmt ", fmt_body()) + b"data\0\0\0\0" + SAMPLES, [("GEN_SIZE", "medium")]),
        (b"RIFF\xff\xff\xff\xffWAVE" + chunk(b"fmt ", fmt_body()) + b"data\xff\xff\xff\xff" + SAMPLES, [("GEN_SIZE", "medium")]),
    ],
    ids=["sobra", "cortado", "taxa_errada", "amostra_incompleta", "fact_errado", "fact_certo", "dois_data", "reserva", "zerado", "continuo"],
)
def test_wav_checks(tmp_path, data, expected):
    payload = _map(tmp_path, data)
    assert _codes(payload) == expected
    if expected != [("GEN_FIELD", "medium")]:
        assert _find(payload, "RIFF WAVE", "data")["display"].startswith("0:01,")


def test_avi_structure_and_time(tmp_path):
    data = avi()
    payload = _map(tmp_path, data, "a.avi")
    assert payload["format"] == "avi" and payload["findings"] == []
    assert payload["nodes"][0]["display"] == "64 × 48 · 6 quadros · 0:00,24"
    assert _find(payload, "RIFF AVI", "LIST hdrl", "avih", "Microssegundos por quadro")["display"] == "40.000 · 25 quadros/s"
    assert _find(payload, "RIFF AVI", "LIST hdrl", "LIST strl", "strf")["display"] == "64 × 48 · MJPG · 24 bits"
    frames = [n for n in _kids(payload, _find(payload, "RIFF AVI", "LIST movi")) if n["type"] == "bin_block"]
    assert [n["label"] for n in frames] == [f"Quadro {i}" for i in range(6)]
    assert [n["display"].endswith("quadro-chave") for n in frames] == [True, False, False, True, False, False]
    assert _raw(data, _find(payload, "RIFF AVI", "LIST movi", "Quadro 2", "Dados")) == FRAMES[2]
    assert [round(u["time"], 2) for u in payload["units"]] == [0, 0.04, 0.08, 0.12, 0.16, 0.2]
    assert [data[u["offset"] : u["offset"] + u["size"]] for u in payload["units"]] == FRAMES


def test_dropped_frame_is_not_a_unit(tmp_path):
    payload = _map(tmp_path, avi([FRAMES[0], b"", FRAMES[1]]), "a.avi")
    assert payload["findings"] == []
    assert _find(payload, "RIFF AVI", "LIST movi", "Quadro 1")["display"] == "0:00,04 · vazio: repete o quadro anterior"
    assert [round(u["time"], 2) for u in payload["units"]] == [0, 0.08]


def test_avi_header_and_index_disagree_with_content(tmp_path):
    payload = _map(tmp_path, avi(declared=9), "a.avi")
    assert _codes(payload) == [("GEN_FIELD", "medium")]
    payload = _map(tmp_path, avi(in_index={0, 1, 4, 5}), "a.avi")
    assert _codes(payload) == [("GEN_UNREFERENCED", "medium")]
    assert payload["findings"][0]["message"].startswith("2 blocos de movi não constam")
    data = avi()
    at = data.rindex(b"00dc")
    payload = _map(tmp_path, data[: at + 8] + struct.pack("<I", 7) + data[at + 12 :], "a.avi")
    assert _codes(payload) == [("GEN_UNREFERENCED", "medium"), ("GEN_POINTER", "medium")]


def test_avi_survives_overwritten_bytes(tmp_path):
    data = avi()
    at = data.index(b"00dc", data.index(FRAMES[1]))
    payload = _map(tmp_path, data[:at] + b"\x01\x02\x03\x04" + data[at + 4 :], "a.avi")
    labels = [n["label"] for n in _kids(payload, _find(payload, "RIFF AVI", "LIST movi"))]
    assert "Trecho fora dos blocos" in labels and "Quadro 4" in labels
    assert ("GEN_UNKNOWN", "medium") in _codes(payload)


@pytest.mark.parametrize("make", [wav, avi])
@pytest.mark.parametrize("part", [0.02, 0.1, 0.35, 0.5, 0.77, 0.95])
def test_cut_anywhere_is_still_read(tmp_path, make, part):
    data = make()
    payload = _map(tmp_path, data[: max(13, int(len(data) * part))], "a.bin")
    assert ("GEN_SIZE", "medium") in _codes(payload)


def test_other_riff_types_show_blocks(tmp_path):
    payload = _map(tmp_path, listed(b"WEBP", chunk(b"VP8X", b"\0" * 10), chunk(b"EXIF", b"II*\0"), magic=b"RIFF"), "a.webp")
    assert payload["format"] == "riff" and payload["findings"] == []
    assert [n["label"] for n in _kids(payload, _find(payload, "RIFF WEBP"))][3:] == ["VP8X", "EXIF"]


def test_node_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("forensics.binary_map.readers.riff.MAX_DETAIL", 70)
    monkeypatch.setattr("forensics.binary_map.readers.riff.MAX_NODES", 74)
    payload = _map(tmp_path, avi(FRAMES * 5), "a.avi")
    assert payload["partial"] and payload["summary"]["frames"] == 30
    assert _codes(payload) == []
