#!/usr/bin/env python3
"""Gera os arquivos de teste da spec 16 e o golden.json.

Os testes de regressao NAO executam este script. Ele existe para recriar o
conjunto quando o perito autorizar nova geracao. Depois de gerar, versionar
os binarios e o golden.json.
"""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))

from independent_container_reader import (  # noqa: E402
    ogg_crc,
    read_isobmff,
    read_jpeg,
    read_mp3,
    read_opus,
    sha256_file,
)

AUDIO_DIR = HERE
CONTAINER_DIR = HERE.parent / "containers"


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ffmpeg_version() -> str:
    out = subprocess.check_output(["ffmpeg", "-version"], text=True)
    return out.splitlines()[0].strip()


def _write_ogg_page(
    body: bytes,
    segments: list[int],
    *,
    granule: int,
    serial: int,
    sequence: int,
    header_type: int,
) -> bytes:
    header = bytearray()
    header += b"OggS"
    header += struct.pack("<B", 0)
    header += struct.pack("<B", header_type)
    header += struct.pack("<Q", granule & 0xFFFFFFFFFFFFFFFF)
    header += struct.pack("<I", serial)
    header += struct.pack("<I", sequence)
    header += struct.pack("<I", 0)
    header += struct.pack("<B", len(segments))
    header += bytes(segments)
    page = bytes(header) + body
    crc = ogg_crc(page)
    return page[:22] + struct.pack("<I", crc) + page[26:]


def _split_packet_across_pages(src: Path, dst: Path) -> None:
    """Remonta o primeiro pacote de audio em duas paginas, com CRC novo."""
    data = src.read_bytes()
    pages_raw = []
    offset = 0
    while offset + 27 <= len(data) and data[offset : offset + 4] == b"OggS":
        nsegs = data[offset + 26]
        header_len = 27 + nsegs
        segments = list(data[offset + 27 : offset + header_len])
        body_len = sum(segments)
        page_end = offset + header_len + body_len
        pages_raw.append(
            {
                "header_type": data[offset + 5],
                "granule": struct.unpack("<Q", data[offset + 6 : offset + 14])[0],
                "serial": struct.unpack("<I", data[offset + 14 : offset + 18])[0],
                "body": data[offset + header_len : page_end],
                "segments": segments,
            }
        )
        offset = page_end
    if len(pages_raw) < 3:
        raise RuntimeError("arquivo Opus curto demais para dividir pacote")
    # Keep BOS + tags pages; split first audio page body into two pages.
    out = bytearray()
    seq = 0
    serial = pages_raw[0]["serial"]
    for i, page in enumerate(pages_raw):
        if i != 2:
            out += _write_ogg_page(
                page["body"],
                page["segments"],
                granule=page["granule"],
                serial=serial,
                sequence=seq,
                header_type=page["header_type"],
            )
            seq += 1
            continue
        body = page["body"]
        if len(body) < 8:
            raise RuntimeError("pacote de audio curto demais")
        # A pagina de continuacao so existe se a primeira metade terminar em
        # segmento de 255 bytes. Escolhe o maior multiplo de 255 menor que o corpo.
        cut = (len(body) // 255) * 255
        if cut == 0:
            cut = min(255, len(body) - 1)
            if cut == len(body):
                raise RuntimeError("pacote curto demais para dividir")
            # completa ate 255 com o restante, se houver
            if len(body) > 255:
                cut = 255
            else:
                raise RuntimeError("pacote menor que 255; gere um pacote maior")
        if cut >= len(body):
            cut = len(body) - 1
            while cut > 0 and cut % 255 != 0:
                cut -= 1
            if cut == 0:
                raise RuntimeError("nao foi possivel alinhar a divisao em 255")
        first = body[:cut]
        second = body[cut:]
        segs1 = [255] * (len(first) // 255)
        if len(first) % 255:
            raise RuntimeError("primeira metade nao alinhada a 255")
        segs2 = []
        remain = len(second)
        while remain >= 255:
            segs2.append(255)
            remain -= 255
        segs2.append(remain)
        out += _write_ogg_page(
            first,
            segs1,
            granule=0xFFFFFFFFFFFFFFFF,
            serial=serial,
            sequence=seq,
            header_type=0x00,
        )
        seq += 1
        flags = page["header_type"] | 0x01
        out += _write_ogg_page(
            second,
            segs2,
            granule=page["granule"],
            serial=serial,
            sequence=seq,
            header_type=flags,
        )
        seq += 1
    dst.write_bytes(bytes(out))


def generate() -> None:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    CONTAINER_DIR.mkdir(parents=True, exist_ok=True)
    a_mp3 = AUDIO_DIR / "a.mp3"
    b_mp3 = AUDIO_DIR / "_b_tmp.mp3"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:duration=30:sample_rate=44100",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            "-map_metadata",
            "-1",
            "-write_id3v2",
            "0",
            str(a_mp3),
        ]
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=800:duration=10:sample_rate=22050",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "64k",
            "-map_metadata",
            "-1",
            "-write_id3v2",
            "0",
            str(b_mp3),
        ]
    )
    (AUDIO_DIR / "emenda.mp3").write_bytes(a_mp3.read_bytes() + b_mp3.read_bytes())
    raw = a_mp3.read_bytes()
    (AUDIO_DIR / "trunc.mp3").write_bytes(raw[:200000])
    (AUDIO_DIR / "lacuna.mp3").write_bytes(raw[:20000] + (b"LACUNA!!" * 64) + raw[20000:])
    b_mp3.unlink()

    a_opus = AUDIO_DIR / "a.opus"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=20:sample_rate=48000",
            "-c:a",
            "libopus",
            "-b:a",
            "32k",
            str(a_opus),
        ]
    )
    opus_bytes = a_opus.read_bytes()
    (AUDIO_DIR / "lixo.opus").write_bytes(opus_bytes + (b"DADOS_NAO_RECONHECIDOS_" * 200)[:4200])
    crc = bytearray(opus_bytes)
    mid = len(crc) // 2
    crc[mid] ^= 0x01
    (AUDIO_DIR / "crc.opus").write_bytes(bytes(crc))
    # insert 16 zero bytes at a page boundary near the middle
    page_starts = []
    off = 0
    while off + 4 <= len(opus_bytes):
        if opus_bytes[off : off + 4] == b"OggS":
            page_starts.append(off)
            nsegs = opus_bytes[off + 26]
            body = sum(opus_bytes[off + 27 : off + 27 + nsegs])
            off = off + 27 + nsegs + body
        else:
            break
    insert_at = page_starts[len(page_starts) // 2]
    (AUDIO_DIR / "meio.opus").write_bytes(opus_bytes[:insert_at] + (b"\x00" * 16) + opus_bytes[insert_at:])
    short_opus = AUDIO_DIR / "_short_tmp.opus"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.12:sample_rate=48000",
            "-c:a",
            "libopus",
            "-b:a",
            "64k",
            "-frame_duration",
            "60",
            str(short_opus),
        ]
    )
    _split_packet_across_pages(short_opus, AUDIO_DIR / "cont.opus")
    short_opus.unlink()

    jpeg = CONTAINER_DIR / "a.jpg"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=32x32:d=0.1",
            "-frames:v",
            "1",
            str(jpeg),
        ]
    )
    (CONTAINER_DIR / "jpeg_trailing.jpg").write_bytes(jpeg.read_bytes() + (b"TRAIL" * 1000))
    mp4 = CONTAINER_DIR / "a.mp4"
    _run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=32x32:d=0.2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(mp4),
        ]
    )
    trailing_hdr = b"XXXX" + b"\x00" * 3004
    (CONTAINER_DIR / "mp4_trailing.mp4").write_bytes(mp4.read_bytes() + trailing_hdr)
    huge = mp4.read_bytes() + struct.pack(">I4s", 0xFFFFFFFF, b"free")
    (CONTAINER_DIR / "mp4_oversize.mp4").write_bytes(huge)

    golden = {
        "ffmpeg_version": ffmpeg_version(),
        "files": {},
        "mp3": {},
        "opus": {},
        "jpeg": {},
        "mp4": {},
        "ogg_crc_algorithm": {
            "empty": ogg_crc(b""),
            "123456789": ogg_crc(b"123456789"),
        },
    }
    for name in [
        "a.mp3",
        "emenda.mp3",
        "trunc.mp3",
        "lacuna.mp3",
        "a.opus",
        "lixo.opus",
        "crc.opus",
        "meio.opus",
        "cont.opus",
    ]:
        path = AUDIO_DIR / name
        golden["files"][name] = {"sha256": sha256_file(path), "size": path.stat().st_size}
        if name.endswith(".mp3"):
            golden["mp3"][name] = read_mp3(path)
        else:
            golden["opus"][name] = read_opus(path)
    for name in ["a.jpg", "jpeg_trailing.jpg"]:
        path = CONTAINER_DIR / name
        golden["files"][name] = {"sha256": sha256_file(path), "size": path.stat().st_size}
        golden["jpeg"][name] = read_jpeg(path)
    for name in ["a.mp4", "mp4_trailing.mp4", "mp4_oversize.mp4"]:
        path = CONTAINER_DIR / name
        golden["files"][name] = {"sha256": sha256_file(path), "size": path.stat().st_size}
        golden["mp4"][name] = read_isobmff(path)
    (AUDIO_DIR / "golden.json").write_text(json.dumps(golden, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: golden["files"][k] for k in golden["files"]}, indent=2))
    print("ffmpeg:", golden["ffmpeg_version"])
    print("crc empty", hex(golden["ogg_crc_algorithm"]["empty"]))
    print("crc 123456789", hex(golden["ogg_crc_algorithm"]["123456789"]))
    print("a.mp3 frames", golden["mp3"]["a.mp3"]["frame_count"], "dur", golden["mp3"]["a.mp3"]["duration_structural"])
    print("emenda change", golden["mp3"]["emenda.mp3"]["param_change"])
    print("trunc", golden["mp3"]["trunc.mp3"]["truncated"])
    print("lacuna", golden["mp3"]["lacuna.mp3"]["gaps"])
    print("a.opus pages", golden["opus"]["a.opus"]["page_count"], "pkts", golden["opus"]["a.opus"]["audio_packet_count"])
    print("a.opus toc", golden["opus"]["a.opus"]["toc_counts"], "dur", golden["opus"]["a.opus"]["duration_seconds"])
    print("lixo trailing", golden["opus"]["lixo.opus"]["trailing_bytes"], "size", golden["opus"]["lixo.opus"]["file_size"])
    print("crc errors", golden["opus"]["crc.opus"]["crc_errors"][:3], "pages", golden["opus"]["crc.opus"]["page_count"])
    print("meio gaps", golden["opus"]["meio.opus"]["gaps"], "pages", golden["opus"]["meio.opus"]["page_count"])
    print("cont continued", golden["opus"]["cont.opus"]["continued_pages"], "toc", golden["opus"]["cont.opus"]["toc_counts"])
    print("jpeg trailing", golden["jpeg"]["jpeg_trailing.jpg"]["trailing_after_eoi"])
    print("mp4 trailing", golden["mp4"]["mp4_trailing.mp4"]["unrecognized"])
    print("mp4 oversize", golden["mp4"]["mp4_oversize.mp4"]["oversize"])


if __name__ == "__main__":
    generate()
