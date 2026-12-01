#!/usr/bin/env python3
"""Use candidate binaries in an isolated app checkout, leaving production pins alone."""
import base64
import json
from pathlib import Path
import re
import shutil
import sys

from client_release import check_checkout, validate_clients
from upstream import verify


def prepare(dist, app, role):
    manifest = json.loads((dist / "manifest.json").read_text())
    verify(dist, manifest["version"])
    clients = validate_clients(manifest["source"]["testClients"])
    check_checkout(app, clients[role])
    constants = (app / "app/src/main/kotlin/org/mihomet/app/core/CoreConstants.kt").read_text()
    key = re.search(r'CORE_UPDATE_PUBLIC_KEY_B64\s*=\s*"([^"]+)"', constants)
    trusted = Path(__file__).with_name("core-update-public-key.pem").read_text()
    if key is None or base64.b64decode(key[1], validate=True) != base64.b64decode("".join(trusted.splitlines()[1:-1])):
        raise ValueError("Smoke app and release verifier must trust the same signing key")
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
