import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app.update_signature as signature_module
from app.update_signature import signed_payload

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_tool", ROOT / "tools" / "verify_update_manifest.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def _release(tmp_path, monkeypatch, *, embedded_matches=True, version="9.9.9"):
    key = Ed25519PrivateKey.generate()
    embedded = key if embedded_matches else Ed25519PrivateKey.generate()
    monkeypatch.setattr(signature_module, "PUBLIC_KEY_B64",
                        base64.b64encode(embedded.public_key().public_bytes_raw()).decode())
    zip_path = tmp_path / "DyeMasterPro.zip"
    zip_path.write_bytes(b"release bytes")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    manifest = {"schema": 1, "version": version, "asset": "DyeMasterPro.zip", "sha256": digest,
                "signature": base64.b64encode(key.sign(signed_payload(version, digest))).decode()}
    manifest_path = tmp_path / "update-manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return zip_path, manifest_path


def test_valid_release_manifest_verifies(tmp_path, monkeypatch):
    zip_path, manifest = _release(tmp_path, monkeypatch)
    assert tool.verify(zip_path, manifest, "v9.9.9") == hashlib.sha256(b"release bytes").hexdigest()


def test_secret_that_does_not_match_the_embedded_public_key_is_caught_before_publishing(tmp_path, monkeypatch):
    zip_path, manifest = _release(tmp_path, monkeypatch, embedded_matches=False)
    with pytest.raises(ValueError, match="signature is invalid"):
        tool.verify(zip_path, manifest, "9.9.9")


def test_manifest_for_a_different_zip_or_tag_is_rejected(tmp_path, monkeypatch):
    zip_path, manifest = _release(tmp_path, monkeypatch)
    zip_path.write_bytes(b"different bytes")
    with pytest.raises(ValueError, match="does not match the release ZIP"):
        tool.verify(zip_path, manifest, "9.9.9")
    zip_path.write_bytes(b"release bytes")
    with pytest.raises(ValueError, match="does not match the release tag"):
        tool.verify(zip_path, manifest, "9.9.8")
