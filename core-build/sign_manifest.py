#!/usr/bin/env python3
"""Sign a core manifest without exposing an optional key passphrase in argv."""
import os
from pathlib import Path
import subprocess
import sys


def sign_manifest(key_path, manifest_path, signature_path):
    command = ["openssl", "dgst", "-sha256", "-passin", "env:CORE_MANIFEST_KEY_PASSWORD"]
    command.extend(["-sign", str(key_path), "-out", str(signature_path), str(manifest_path)])
    environment = os.environ.copy()
    environment.setdefault("CORE_MANIFEST_KEY_PASSWORD", "")
    result = subprocess.run(command, capture_output=True, text=True, check=False, env=environment)
    if result.returncode:
        key = key_path.read_bytes()
        # Classify the input without printing key material or OpenSSL diagnostics.
        if b"\\n" in key and key.count(b"\n") < 2:
            reason = "CORE_MANIFEST_KEY contains literal backslash-n separators; supply the original multiline PEM."
        elif b"-----BEGIN ENCRYPTED PRIVATE KEY-----" in key or b"Proc-Type: 4,ENCRYPTED" in key:
            if not environment["CORE_MANIFEST_KEY_PASSWORD"]:
                reason = "Encrypted CORE_MANIFEST_KEY requires the missing CORE_MANIFEST_KEY_PASSWORD secret."
            else:
                reason = "CORE_MANIFEST_KEY_PASSWORD cannot unlock CORE_MANIFEST_KEY, or the encrypted key is invalid."
        elif not any(header in key for header in (b"-----BEGIN PRIVATE KEY-----", b"-----BEGIN RSA PRIVATE KEY-----")):
            reason = "CORE_MANIFEST_KEY is not a recognized PEM private key; supply the original RSA PEM, not a path or encoded text."
        else:
            reason = "CORE_MANIFEST_KEY could not be used for signing; check the original RSA PEM and its format."
        raise ValueError(reason + " The key must match the public key already trusted by Mihomet.")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Usage: sign_manifest.py PRIVATE_KEY MANIFEST SIGNATURE")
    try:
        sign_manifest(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except ValueError as error:
        print(f"::error::{error}", file=sys.stderr)
        raise SystemExit(1) from None
