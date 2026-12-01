#!/usr/bin/env python3
"""Resolve only a verified stable Mihomet tag; retain the reviewed regression client."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from upstream import api

REPOSITORY = "mihomet/mihomet"
STABLE_TAG = r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
REGRESSION_CLIENT = {
    "repository": REPOSITORY,
    "version": "1.3.9",
    "commit": "cb87134df9a795a24f6a596b0613a99e8afcfc9c",
}


def require_sha(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("Client references must be immutable 40-character commit/tag SHAs")
    return value


def validate_clients(clients):
    if not isinstance(clients, dict) or set(clients) != {"stable", "regression"}:
        raise ValueError("Both stable and pinned regression clients are mandatory")
    if clients["regression"] != REGRESSION_CLIENT:
        raise ValueError("Regression client must remain at the reviewed immutable pin")
    stable = clients["stable"]
    if not isinstance(stable, dict) or set(stable) != {"repository", "version", "commit", "tag", "tagObject"}:
        raise ValueError("Malformed stable client provenance")
    if stable["repository"] != REPOSITORY or not re.fullmatch(STABLE_TAG, str(stable["tag"])):
        raise ValueError("Only stable vX.Y.Z releases from mihomet/mihomet are allowed")
    if stable["version"] != stable["tag"][1:]:
        raise ValueError("Client release tag and version disagree")
    require_sha(stable["commit"])
    require_sha(stable["tagObject"])
    return clients


def resolve_clients(fetch=api):
    release = fetch(f"repos/{REPOSITORY}/releases/latest")
    tag = release.get("tag_name")
    if (release.get("draft") is not False or release.get("prerelease") is not False
            or not isinstance(tag, str) or not re.fullmatch(STABLE_TAG, tag)):
        raise ValueError("Latest client release must be a non-draft stable vX.Y.Z release")
    ref = fetch(f"repos/{REPOSITORY}/git/ref/tags/{tag}")
    obj = ref.get("object", {})
    if ref.get("ref") != f"refs/tags/{tag}" or obj.get("type") != "tag":
        raise ValueError("Client release requires a signed annotated tag, not a lightweight ref")
    tag_sha = require_sha(obj.get("sha"))
    signed_tag = fetch(f"repos/{REPOSITORY}/git/tags/{tag_sha}")
    verification = signed_tag.get("verification", {})
    if verification.get("verified") is not True or verification.get("reason") != "valid":
        raise ValueError("Client tag signature must be verified by GitHub")
    target = signed_tag.get("object", {})
    if signed_tag.get("sha") != tag_sha or signed_tag.get("tag") != tag or target.get("type") != "commit":
        raise ValueError("Verified client tag must directly identify the expected release commit")
    return validate_clients({"stable": {
        "repository": REPOSITORY, "tag": tag, "version": tag[1:],
        "tagObject": tag_sha, "commit": require_sha(target.get("sha")),
    }, "regression": dict(REGRESSION_CLIENT)})


def check_checkout(app, client):
    commit = subprocess.check_output(["git", "-C", str(app), "rev-parse", "HEAD"], text=True).strip()
    if commit != client["commit"]:
        raise ValueError("Smoke checkout differs from the resolved immutable client commit")
    build = (app / "app/build.gradle.kts").read_text()
    versions = re.findall(r'^\s*versionName\s*=\s*"([^"\r\n]+)"\s*$', build, re.MULTILINE)
    if versions != [client["version"]]:
        raise ValueError("Client checkout versionName must match the recorded release version")


def record_clients(directory, clients):
    validate_clients(clients)
    path = Path(directory) / "manifest.json"
    manifest = json.loads(path.read_text())
    if "testClients" in manifest["source"] or "compatibility" in manifest:
        raise ValueError("Refusing to replace existing client provenance or compatibility evidence")
    manifest["source"]["testClients"] = clients
    path.write_text(json.dumps(manifest, indent=2) + "\n")


def main(args):
    if args == ["resolve"]:
        clients = resolve_clients()
        metadata = json.dumps(clients, separators=(",", ":"))
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"clients={metadata}\n")
                for role, client in clients.items():
                    output.write(f"{role}_commit={client['commit']}\n")
        print(json.dumps(clients, indent=2))
    elif len(args) == 2 and args[0] == "record":
        record_clients(args[1], json.loads(os.environ["TEST_CLIENTS"]))
    else:
        raise SystemExit("Usage: client_release.py resolve | record DIST")


if __name__ == "__main__":
    main(sys.argv[1:])
