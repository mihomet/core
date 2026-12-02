#!/usr/bin/env python3
"""Use candidate binaries in an isolated app checkout, leaving production pins alone."""
import json
from pathlib import Path
import re
import shutil
import sys

from client_release import check_checkout, public_key_sha256, validate_core_update_trust
from upstream import verify


def prepare(dist, app, role):
    manifest = json.loads((dist / "manifest.json").read_text())
    clients = validate_core_update_trust(manifest)
    verify(dist, manifest["version"])
    if role not in clients:
        raise ValueError("Unknown smoke client role")
    check_checkout(app, clients[role])
    constants = (app / "app/src/main/kotlin/org/mihomet/app/core/CoreConstants.kt").read_text()
    keys = re.findall(r'CORE_UPDATE_PUBLIC_KEY_B64\s*=\s*"([^"]+)"', constants)
    if len(keys) != 1:
        raise ValueError("Smoke app must declare exactly one signing key")
    try:
        fingerprint = public_key_sha256(keys[0])
    except ValueError as error:
        raise ValueError("Smoke app signing key is not valid Base64 SPKI") from error
    trust = manifest["source"]["coreUpdateTrust"]
    expected = trust["runtimeOnlyClients"].get(role, trust["publicKeySha256"])
    if fingerprint != expected:
        raise ValueError("Smoke app signing key differs from the exact client trust policy")
    lines = ["# Isolated candidate for core smoke tests", f"version={manifest['version']}"]
    for abi, artifact in manifest["artifacts"].items():
        lines.extend([f"checksum.{abi}={artifact['sha256']}", f"size.{abi}={artifact['size']}"])
        target = app / "app/src/main/jniLibs" / abi / "libmihomo.so"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dist / artifact["file"], target)
    (app / "gradle/mihomo-core.properties").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[3] not in {"stable", "regression"}:
        raise SystemExit("Usage: prepare-smoke-app.py DIST APP stable|regression")
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
