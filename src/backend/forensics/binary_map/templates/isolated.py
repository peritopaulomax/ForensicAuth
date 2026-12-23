"""Executa o template em processo separado, com tempo e tamanho limitados."""

from __future__ import annotations

import multiprocessing as mp
import queue as queues
import time
from pathlib import Path

from forensics.binary_map.builder import MapBuilder
from forensics.binary_map.source import ByteSource
from forensics.binary_map.templates.ksy import KsyError, apply_template

TEMPLATE_TIMEOUT_S = 60
TEMPLATE_MAX_BYTES = 1024 * 1024 * 1024


def _worker(path: str, source: str, queue) -> None:
    try:
        with ByteSource(path) as src:
            if src.size > TEMPLATE_MAX_BYTES:
                queue.put(("error", "template limitado a 1 GB"))
                return
            builder = MapBuilder(src.size)
            apply_template(src, source, builder)
            result = {
                "nodes": builder.nodes,
                "findings": builder.findings,
                "partial": builder.partial,
                "stop_reason": builder.stop_reason,
            }
            queue.put(("ok", result))
    except Exception as exc:  # o processo filho não pode derrubar o worker
        queue.put(("error", str(exc)))


def apply_template_isolated(path: str | Path, source: str, timeout: float = TEMPLATE_TIMEOUT_S) -> dict:
    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    process = ctx.Process(target=_worker, args=(str(path), source, queue))
    process.start()
    try:
        status, payload = _receive(process, queue, timeout)
    finally:
        if process.is_alive():
            process.join(2)
        if process.is_alive():
            process.terminate()
            process.join(2)
        queue.close()
    if status != "ok":
        raise KsyError(payload)
    return payload


def _receive(process, queue, timeout: float) -> tuple:
    """Lê a fila antes de esperar o processo: com resultado grande, ele só termina depois de entregar."""
    deadline = time.monotonic() + timeout
    while True:
        alive = process.is_alive()
        try:
            return queue.get(timeout=min(0.5, max(0.05, deadline - time.monotonic())))
        except queues.Empty:
            if not alive:
                raise KsyError("template interrompido sem resultado") from None
            if time.monotonic() >= deadline:
                process.terminate()
                raise KsyError("template interrompido pelo limite de tempo") from None
