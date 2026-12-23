"""Chave local de custodia: nunca criada em silencio quando a base ja tem elos assinados.

Origem do defeito (DEMO-HEX-0001): um processo com outro UPLOAD_DIR procurou a chave
em outro diretorio, nao achou, gerou uma chave nova e assinou um elo com ela.
"""

import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import services.custody_signing_service as signing_module
from app.config import get_settings
from services.custody_signing_service import (
    CustodyKeyMissingError,
    CustodySigningService,
    dev_signing_key_path,
    public_key_fingerprint,
)


@pytest.fixture
def fresh_settings(monkeypatch, tmp_path):
    monkeypatch.delenv("CUSTODY_SIGNING_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("CUSTODY_SIGNING_PUBLIC_KEY", raising=False)
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "outro-disco" / "uploads"))
    get_settings.cache_clear()
    signing_module._DEV_KEYS.clear()
    yield
    get_settings.cache_clear()
    signing_module._DEV_KEYS.clear()


def test_missing_key_with_signed_records_refuses_to_generate(fresh_settings, monkeypatch):
    monkeypatch.setattr(signing_module, "_signed_records_in_database", lambda: 7)
    path = dev_signing_key_path(get_settings())
    with pytest.raises(CustodyKeyMissingError) as exc:
        CustodySigningService().sign_digest_hex("a" * 64)
    assert "7 elo(s)" in str(exc.value)
    assert not path.exists()


def test_missing_key_on_empty_database_is_created_once(fresh_settings, monkeypatch):
    monkeypatch.setattr(signing_module, "_signed_records_in_database", lambda: 0)
    first = CustodySigningService().fingerprint
    signing_module._DEV_KEYS.clear()
    assert CustodySigningService().fingerprint == first
    assert dev_signing_key_path(get_settings()).is_file()


def test_key_file_setting_wins_over_upload_dir(fresh_settings, monkeypatch, tmp_path):
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    key_file = tmp_path / "chave" / "custody.key"
    key_file.parent.mkdir()
    key_file.write_text(base64.b64encode(raw).decode())
    monkeypatch.setenv("CUSTODY_SIGNING_KEY_FILE", str(key_file))
    get_settings.cache_clear()
    assert dev_signing_key_path(get_settings()) == key_file.resolve()
    assert CustodySigningService().fingerprint == public_key_fingerprint(key.public_key())


def test_public_key_follows_configured_private_key(fresh_settings, monkeypatch):
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    monkeypatch.setenv("CUSTODY_SIGNING_PRIVATE_KEY", base64.b64encode(raw).decode())
    monkeypatch.setattr(signing_module, "_signed_records_in_database", lambda: 99)
    get_settings.cache_clear()
    svc = CustodySigningService()
    signed = svc.sign_digest_hex("b" * 64)
    assert svc.verify_local("b" * 64, signed["signature_b64"]) is True
    assert svc.fingerprint == public_key_fingerprint(key.public_key())
