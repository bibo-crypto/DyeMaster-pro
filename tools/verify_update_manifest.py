"""Verify a signed update manifest against the release ZIP (used by CI before publishing).

Fails when the signing secret does not match the public key embedded in the app, when the
manifest does not describe this exact ZIP, or when the version does not match the tag.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.update_signature import verify_update_manifest  # noqa: E402


def verify(zip_path: Path, manifest_path: Path, version: str) -> str:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    signed_digest = verify_update_manifest(manifest, version)
    actual = hashlib.sha256(Path(zip_path).read_bytes()).hexdigest()
    if actual != signed_digest:
        raise ValueError("Signed digest does not match the release ZIP")
    return signed_digest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    try:
        digest = verify(args.zip, args.manifest, args.version)
    except Exception as exc:
        print(f"Update manifest verification FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"Update manifest verified for {args.zip.name} ({digest[:12]}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
