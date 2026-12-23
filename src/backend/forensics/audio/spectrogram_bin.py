"""Serializacao binaria da grade STFT para o visualizador do cliente."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import numpy as np

MAGIC = b"FAS1"
VERSION = 1
# magic, version, flags, n_freq, n_time, sample_rate, n_fft, hop_length, duration_sec
_HEADER = struct.Struct("<4sHHIIIII f")
FLAG_HOP_ADJUSTED = 1


def pack_spectrogram_display(
    *,
    times: np.ndarray,
    frequencies: np.ndarray,
    magnitude_db: np.ndarray,
    sample_rate: int,
    n_fft: int,
    hop_length: int,
    duration_sec: float,
    hop_adjusted: bool,
) -> bytes:
    mag = np.asarray(magnitude_db, dtype=np.float32)
    if mag.ndim != 2:
        raise ValueError("magnitude_db deve ser 2D (freq, tempo)")
    n_freq, n_time = int(mag.shape[0]), int(mag.shape[1])
    times_f = np.asarray(times, dtype=np.float32).reshape(-1)
    freqs_f = np.asarray(frequencies, dtype=np.float32).reshape(-1)
    if times_f.size != n_time or freqs_f.size != n_freq:
        raise ValueError("eixos incompativeis com a grade STFT")

    flags = FLAG_HOP_ADJUSTED if hop_adjusted else 0
    header = _HEADER.pack(
        MAGIC,
        VERSION,
        flags,
        n_freq,
        n_time,
        int(sample_rate),
        int(n_fft),
        int(hop_length),
        float(duration_sec),
    )
    return b"".join(
        (
            header,
            times_f.astype("<f4", copy=False).tobytes(),
            freqs_f.astype("<f4", copy=False).tobytes(),
            np.ascontiguousarray(mag, dtype="<f4").tobytes(),
        )
    )


def unpack_spectrogram_display(payload: bytes) -> dict[str, Any]:
    if len(payload) < _HEADER.size:
        raise ValueError("payload binario incompleto")
    magic, version, flags, n_freq, n_time, sample_rate, n_fft, hop_length, duration_sec = _HEADER.unpack_from(
        payload, 0
    )
    if magic != MAGIC:
        raise ValueError("magic invalido")
    if version != VERSION:
        raise ValueError(f"versao binaria nao suportada: {version}")

    offset = _HEADER.size
    times_nbytes = n_time * 4
    freqs_nbytes = n_freq * 4
    mag_nbytes = n_freq * n_time * 4
    expected = offset + times_nbytes + freqs_nbytes + mag_nbytes
    if len(payload) != expected:
        raise ValueError("tamanho do payload nao confere com o cabecalho")

    times = np.frombuffer(payload, dtype="<f4", count=n_time, offset=offset)
    offset += times_nbytes
    freqs = np.frombuffer(payload, dtype="<f4", count=n_freq, offset=offset)
    offset += freqs_nbytes
    mag = np.frombuffer(payload, dtype="<f4", count=n_freq * n_time, offset=offset).reshape(n_freq, n_time)
    return {
        "times": times,
        "frequencies": freqs,
        "magnitude_db": mag,
        "sample_rate": int(sample_rate),
        "n_fft": int(n_fft),
        "hop_length": int(hop_length),
        "duration_sec": float(duration_sec),
        "hop_adjusted": bool(flags & FLAG_HOP_ADJUSTED),
        "n_freq": int(n_freq),
        "n_time": int(n_time),
    }


def pack_spectrogram_display_from_npz(npz_path: Path) -> bytes:
    with np.load(npz_path, allow_pickle=False) as archive:
        mag = archive["magnitude_db_display"]
        times = archive["times_display"]
        freqs = archive["frequencies_display"]
        sample_rate = int(archive["sample_rate"]) if "sample_rate" in archive else 0
        n_fft = int(archive["n_fft"]) if "n_fft" in archive else 0
        hop_length = int(archive["hop_length"]) if "hop_length" in archive else 0
        duration_sec = float(archive["duration_sec"]) if "duration_sec" in archive else 0.0
        hop_adjusted = bool(archive["hop_adjusted"]) if "hop_adjusted" in archive else False
    return pack_spectrogram_display(
        times=times,
        frequencies=freqs,
        magnitude_db=mag,
        sample_rate=sample_rate,
        n_fft=n_fft,
        hop_length=hop_length,
        duration_sec=duration_sec,
        hop_adjusted=hop_adjusted,
    )
