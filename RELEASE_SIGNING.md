# Signed releases – rollout checklist / خطوات إصدار موقّع

**Why / ليه:** the updater (new code) installs a release only if `update-manifest.json` carries a valid
Ed25519 signature for the exact `DyeMasterPro.zip`. Releases without it are refused (fail-closed) and the
user sees an "Update not verified" warning. Old installed clients (without this code) are NOT affected:
they keep updating from `DyeMasterPro.zip` as before, so the first signed release reaches them normally.

## One-time setup / إعداد لمرة واحدة
1. Generate an Ed25519 key pair. Keep the private key secret.
2. Put the base64 **public** key in `PUBLIC_KEY_B64` (`app/update_signature.py`).
3. Add the base64 **private** key as GitHub Secret `DYE_UPDATE_SIGNING_PRIVATE_KEY`.

## Every release / كل إصدار
1. Push the tag (e.g. `v1.3.3`). CI builds the ZIP + installer, signs `dist/update-manifest.json`, and
   **verifies it against the embedded public key** (the job fails if the secret and the public key differ).
2. Download the CI artifact `windows-dyemaster-release`.
3. Create the GitHub Release for the tag and attach **both** `DyeMasterPro.zip` (exact name) and
   `update-manifest.json`. Publishing only the ZIP makes new clients refuse the update.
4. The release tag stays the single version authority; `version.txt` inside the ZIP is not trusted.

## Never / ممنوع
- Do not rename `DyeMasterPro.zip`; do not edit `update-manifest.json` by hand.
