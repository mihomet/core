#!/usr/bin/env python3
"""Sign a core manifest without exposing an optional key passphrase in argv."""
import base64
import binascii
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def sign_manifest(key_path, manifest_path, signature_path):
    key = key_path.read_bytes().strip()
    private_headers = (b"-----BEGIN PRIVATE KEY-----", b"-----BEGIN RSA PRIVATE KEY-----",
                       b"-----BEGIN ENCRYPTED PRIVATE KEY-----")
    if not key.startswith(private_headers):
        try:
            decoded = base64.b64decode(b"".join(key.split()), validate=True).strip()
        except (binascii.Error, ValueError):
            decoded = b""
        if decoded.startswith(private_headers):
            key = decoded
    if key.startswith(private_headers):
        key = key.replace(b"\\r\\n", b"\n").replace(b"\\n", b"\n")
    environment = os.environ.copy()
    environment.setdefault("CORE_MANIFEST_KEY_PASSWORD", "")
    # Keep normalized private material in a mode-0600 temporary file, never logs or artifacts.
    with tempfile.NamedTemporaryFile(prefix="mihomet-manifest-key-") as normalized:
        normalized.write(key)
        normalized.flush()
        command = ["openssl", "dgst", "-sha256", "-passin", "env:CORE_MANIFEST_KEY_PASSWORD"]
        command.extend(["-sign", normalized.name, "-out", str(signature_path), str(manifest_path)])
        result = subprocess.run(command, capture_output=True, text=True, check=False, env=environment)
    if result.returncode:
        # Classify the input without printing key material or OpenSSL diagnostics.
        if b"-----BEGIN ENCRYPTED PRIVATE KEY-----" in key or b"Proc-Type: 4,ENCRYPTED" in key:
            if not environment["CORE_MANIFEST_KEY_PASSWORD"]:
                reason = "Encrypted CORE_MANIFEST_KEY requires the missing CORE_MANIFEST_KEY_PASSWORD secret."
            else:
                reason = "CORE_MANIFEST_KEY_PASSWORD cannot unlock CORE_MANIFEST_KEY, or the encrypted key is invalid."
        elif b"-----BEGIN PUBLIC KEY-----" in key or b"-----BEGIN RSA PUBLIC KEY-----" in key:
            reason = "CORE_MANIFEST_KEY contains a public key; signing requires the matching original RSA private key."
        elif b"-----BEGIN PGP PRIVATE KEY BLOCK-----" in key:
            reason = "CORE_MANIFEST_KEY contains an OpenPGP key; core manifests require the original RSA PEM private key."
        elif b"-----BEGIN OPENSSH PRIVATE KEY-----" in key:
            reason = "CORE_MANIFEST_KEY contains an OpenSSH key; core manifests require the original RSA PEM private key."
        elif not key.startswith(private_headers):
            reason = "CORE_MANIFEST_KEY is not a recognized PEM private key, even after checking Base64 and escaped newlines; supply the original RSA PEM."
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
