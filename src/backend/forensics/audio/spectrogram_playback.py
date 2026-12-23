"""WAV de playback alinhado ao sinal efetivamente usado no STFT."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf


def write_playback_wav(path: Path, audio: np.ndarray, sample_rate: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    if peak > 1.0:
        samples = samples / peak
    sf.write(str(path), samples, int(sample_rate))
    return path
