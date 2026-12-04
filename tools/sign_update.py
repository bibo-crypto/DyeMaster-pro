"""Create a signed update manifest for a release ZIP."""
import argparse, base64, hashlib, json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app.update_signature import ASSET_NAME, signed_payload
from app.release import canonical_version

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    encoded_key = os.environ.get("DYE_UPDATE_SIGNING_PRIVATE_KEY", "").strip()
    if not encoded_key:
        parser.error("DYE_UPDATE_SIGNING_PRIVATE_KEY is required; refusing an unsigned release")
    try:
        private_key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(encoded_key, validate=True))
    except Exception as exc:
        parser.error(f"Invalid base64 Ed25519 private key: {exc}")
    if not args.zip.is_file():
        parser.error(f"Release ZIP not found: {args.zip}")
    version = canonical_version(args.version)
    digest = hashlib.sha256(args.zip.read_bytes()).hexdigest()
    signature = private_key.sign(signed_payload(version, digest, ASSET_NAME))
    manifest = {"schema": 1, "version": version, "asset": ASSET_NAME, "sha256": digest,
                "signature": base64.b64encode(signature).decode("ascii")}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Signed {args.zip.name} for version {version}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
