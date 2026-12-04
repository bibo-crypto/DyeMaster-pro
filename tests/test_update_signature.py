import base64
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
import app.update_signature as signature

def test_signed_manifest_accepts_valid_signature(monkeypatch):
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(signature, "PUBLIC_KEY_B64", base64.b64encode(public).decode("ascii"))
    digest = "a" * 64
    manifest = {"schema": 1, "version": "1.2.3", "asset": "DyeMasterPro.zip", "sha256": digest,
                "signature": base64.b64encode(private.sign(signature.signed_payload("1.2.3", digest))).decode("ascii")}
    assert signature.verify_update_manifest(manifest, "v1.2.3") == digest

def test_signed_manifest_rejects_modified_digest(monkeypatch):
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(signature, "PUBLIC_KEY_B64", base64.b64encode(public).decode("ascii"))
    digest = "b" * 64
    manifest = {"schema": 1, "version": "1.2.3", "asset": "DyeMasterPro.zip", "sha256": digest,
                "signature": base64.b64encode(private.sign(signature.signed_payload("1.2.3", digest))).decode("ascii")}
    manifest["sha256"] = "c" * 64
    with pytest.raises(ValueError, match="signature"):
        signature.verify_update_manifest(manifest, "1.2.3")

def test_signed_manifest_rejects_wrong_version():
    manifest = {"schema": 1, "version": "1.2.3", "asset": "DyeMasterPro.zip", "sha256": "a" * 64, "signature": "AA=="}
    with pytest.raises(ValueError):
        signature.verify_update_manifest(manifest, "1.2.4")
