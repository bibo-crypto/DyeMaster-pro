"""A newer release that cannot be verified must be reported, not look 'up to date'."""
import base64
import hashlib
import json

import pytest

pytest.importorskip("tkinter")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app.update_signature as signature_module
from app.updater import AppUpdater
from app.update_signature import signed_payload


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _release(tag, with_manifest=True):
    assets = [{"name": "DyeMasterPro.zip", "browser_download_url": "https://example.test/DyeMasterPro.zip"}]
    if with_manifest:
        assets.append({"name": "update-manifest.json", "browser_download_url": "https://example.test/update-manifest.json"})
    return {"tag_name": tag, "body": "notes", "assets": assets}


def _signed_manifest(monkeypatch, version, tamper=False):
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw()
    monkeypatch.setattr(signature_module, "PUBLIC_KEY_B64", base64.b64encode(public).decode())
    digest = hashlib.sha256(b"zip").hexdigest()
    signature = key.sign(signed_payload(version, digest))
    manifest = {"schema": 1, "version": version, "asset": "DyeMasterPro.zip", "sha256": digest,
                "signature": base64.b64encode(signature).decode()}
    if tamper:
        manifest["sha256"] = hashlib.sha256(b"other").hexdigest()
    return manifest


def _updater(monkeypatch, release, manifest=None, current="1.0.0"):
    updater = AppUpdater(current)

    def fake_get(url, **kwargs):
        return FakeResponse(manifest if url.endswith("update-manifest.json") else release)

    monkeypatch.setattr(updater, "_http_get", fake_get)
    return updater


def test_newer_release_without_signed_manifest_is_reported_to_the_user(monkeypatch):
    updater = _updater(monkeypatch, _release("v2.0.0", with_manifest=False))
    is_update, *_ = updater.check_for_updates()
    assert is_update is False
    assert "no signed update-manifest.json" in updater.last_verification_error


def test_newer_release_with_a_tampered_manifest_is_reported_and_not_offered(monkeypatch):
    manifest = _signed_manifest(monkeypatch, "2.0.0", tamper=True)
    updater = _updater(monkeypatch, _release("v2.0.0"), manifest)
    is_update, _, _, payload = updater.check_for_updates()
    assert is_update is False and payload is None
    assert "signature is invalid" in updater.last_verification_error


def test_unreadable_manifest_json_counts_as_a_verification_failure(monkeypatch):
    updater = _updater(monkeypatch, _release("v2.0.0"), json.JSONDecodeError("bad", "", 0))
    assert updater.check_for_updates()[0] is False
    assert updater.last_verification_error


def test_old_or_equal_unsigned_releases_do_not_nag_the_user(monkeypatch):
    for tag in ("v1.0.0", "v0.9.0"):
        updater = _updater(monkeypatch, _release(tag, with_manifest=False))
        assert updater.check_for_updates()[0] is False
        assert updater.last_verification_error == ""


def test_valid_signed_release_is_offered_and_clears_any_previous_notice(monkeypatch):
    manifest = _signed_manifest(monkeypatch, "2.0.0")
    updater = _updater(monkeypatch, _release("v2.0.0"), manifest)
    updater.last_verification_error = "stale"
    is_update, version, _, payload = updater.check_for_updates()
    assert is_update is True and version == "2.0.0"
    assert payload["zip_sha256"] == hashlib.sha256(b"zip").hexdigest()
    assert updater.last_verification_error == ""


def test_network_failures_stay_silent(monkeypatch):
    updater = AppUpdater("1.0.0")

    def broken(url, **kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr(updater, "_http_get", broken)
    assert updater.check_for_updates()[0] is False
    assert updater.last_verification_error == ""
