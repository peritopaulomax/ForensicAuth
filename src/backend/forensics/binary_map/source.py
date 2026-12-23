"""Leitura somente leitura, por faixa, sem carregar o arquivo inteiro."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path


class ByteSource:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.size = self.path.stat().st_size
        self._fh = open(self.path, "rb")

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> "ByteSource":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or length < 0 or offset > self.size:
            raise ValueError("faixa fora do arquivo")
        length = min(length, self.size - offset)
        self._fh.seek(offset)
        return self._fh.read(length)

    def sha256(self) -> str:
        digest = hashlib.sha256()
        self._fh.seek(0)
        while True:
            chunk = self._fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()

    def mtime(self) -> float:
        return os.path.getmtime(self.path)
