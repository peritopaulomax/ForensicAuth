"""READER_BUNDLE_VERSION sobe sempre que um leitor muda o resultado.

O índice guardado é reaproveitado enquanto a versão não muda. Se o resultado de um leitor
mudar sem subir a versão, índices antigos continuam valendo com o resultado antigo.

Para regravar depois de subir a versão:
    PYTHONPATH=src/backend python tests/unit/test_hex_bundle_version.py --gravar
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "fixtures"
RECORD = ROOT / "hex" / "reader_bundle_fingerprint.json"
FIXTURES = sorted(
    [p for p in (ROOT / "audio").iterdir() if p.suffix in (".opus", ".mp3")]
    + [p for p in (ROOT / "hex").iterdir() if p.suffix == ".opus"]
    + sorted((ROOT / "containers").iterdir())
)
# Arquivo sem leitor próprio: cobre o caminho genérico.
GENERIC = bytes(range(256)) * 16


def _digest(path: Path, name: str) -> str:
    from forensics.binary_map.engine import build_map

    payload = build_map(path, name)
    payload.pop("mtime", None)
    # Hash do código do motor muda a cada edição, mesmo sem mudar o resultado.
    payload["reader"].pop("sha256", None)
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def current() -> dict[str, str]:
    out = {f"{path.parent.name}/{path.name}": _digest(path, path.name) for path in FIXTURES}
    with tempfile.TemporaryDirectory() as tmp:
        generic = Path(tmp) / "generico.bin"
        generic.write_bytes(GENERIC)
        out["gerado/generico.bin"] = _digest(generic, generic.name)
    return out


def test_reader_result_change_requires_version_bump():
    from forensics.binary_map import READER_BUNDLE_VERSION

    recorded = json.loads(RECORD.read_text(encoding="utf-8"))
    now = current()
    changed = sorted(name for name in set(now) | set(recorded["files"]) if now.get(name) != recorded["files"].get(name))
    if changed and READER_BUNDLE_VERSION == recorded["version"]:
        raise AssertionError(
            f"O resultado dos leitores mudou em {changed} e READER_BUNDLE_VERSION continua "
            f"{READER_BUNDLE_VERSION}. Suba a versão e regrave: {__doc__.strip().splitlines()[-1].strip()}"
        )
    assert recorded["version"] == READER_BUNDLE_VERSION, (
        f"Versão {READER_BUNDLE_VERSION} sem registro (registro: {recorded['version']}). Regrave."
    )
    assert not changed, f"Registro desatualizado para {changed}. Regrave."


if __name__ == "__main__" and "--gravar" in sys.argv:
    from forensics.binary_map import READER_BUNDLE_VERSION

    RECORD.write_text(
        json.dumps({"version": READER_BUNDLE_VERSION, "files": current()}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"{RECORD} gravado para {READER_BUNDLE_VERSION}")
