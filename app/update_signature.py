"""Ed25519 verification for DyeMaster Pro update packages."""
import base64
import re
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from app.release import canonical_version

PUBLIC_KEY_B64 = "NGHlSvj4iNTUxaUV/amIOHXR/5t+yLseFiSnqyLaE2Q="
ASSET_NAME = "DyeMasterPro.zip"

def signed_payload(version: str, sha256: str, asset_name: str = ASSET_NAME) -> bytes:
    version = canonical_version(version)
    digest = str(sha256).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("Update manifest contains an invalid SHA-256 digest")
    if asset_name != ASSET_NAME:
        raise ValueError("Update manifest references an unexpected asset")
    return f"DYEMASTERPRO-UPDATE-V1\n{version}\n{asset_name}\n{digest}\n".encode("utf-8")

def verify_update_manifest(manifest: dict, expected_version: str) -> str:
    """Verify the signed release manifest and return its authenticated ZIP digest."""
    if not isinstance(manifest, dict) or manifest.get("schema") != 1:
        raise ValueError("Missing or unsupported signed update manifest")
    version = canonical_version(str(manifest.get("version", "")))
    if version != canonical_version(expected_version):
        raise ValueError("Signed update manifest version does not match the release tag")
    asset_name = manifest.get("asset")
    digest = str(manifest.get("sha256", "")).lower()
    payload = signed_payload(version, digest, asset_name)
    try:
        signature = base64.b64decode(manifest.get("signature", ""), validate=True)
        public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))
        public_key.verify(signature, payload)
    except (ValueError, TypeError, InvalidSignature) as exc:
        raise ValueError("Update manifest signature is invalid") from exc
    return digest
