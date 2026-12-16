#!/usr/bin/env python3
"""Publish only new, completely verified and signed artifacts; never overwrite a release."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from upstream import api, core_version, verify, verify_source
from compatibility import validate_compatibility
from client_release import MIN_APP_VERSION

if __name__ == "__main__":
    tag = sys.argv[1]
    core_version(tag)
    os.environ["REQUIRE_SIGNATURE"] = "true"
    dist = Path("core-build/dist")
    verify(dist, tag)
    manifest = json.loads((dist / "manifest.json").read_text())
    source = manifest["source"]
    clients = validate_compatibility(manifest)
    stable, regression = clients["stable"], clients["regression"]
    sha = os.environ["GITHUB_SHA"]
    patch_file = Path(__file__).resolve().parents[1] / "core-patch/mihomo-android-nonroot.patch"
    verify_source(source, tag, sha, hashlib.sha256(patch_file.read_bytes()).hexdigest())
    if (source["upstreamCommit"] != os.environ["UPSTREAM_COMMIT"] or
            source["upstreamTag"] != os.environ["UPSTREAM_VERSION"]):
        raise ValueError("Manifest upstream differs from the resolved candidate")
    if api(f"repos/mihomet/core/releases/tags/{tag}", missing_ok=True):
        raise ValueError("Release already exists; refusing to replace signed artifacts")
    ref = api(f"repos/mihomet/core/git/ref/tags/{tag}", missing_ok=True)
    if ref:
        obj = ref["object"]
        while obj["type"] == "tag":
            obj = api(f"repos/mihomet/core/git/tags/{obj['sha']}")["object"]
        if obj["type"] != "commit" or obj["sha"] != sha:
            raise ValueError("Existing tag points to different build sources")
    else:
        data = json.dumps({"tag": tag, "message": f"Mihomet patched core {tag}", "object": sha, "type": "commit"})
        obj = json.loads(subprocess.check_output(["gh", "api", "--method", "POST", "repos/mihomet/core/git/tags", "--input", "-"], input=data, text=True))
        data = json.dumps({"ref": f"refs/tags/{tag}", "sha": obj["sha"]})
        subprocess.run(["gh", "api", "--method", "POST", "repos/mihomet/core/git/refs", "--input", "-"], input=data, text=True, check=True)
    migration = ("The shipped stable v1.3.9 was runtime-tested with the candidate bundled in an isolated smoke APK; "
                 "it is not install-compatible with this release signature. Its historical manifest key is unchanged. "
                 if "stable" in source["coreUpdateTrust"]["runtimeOnlyClients"] else "")
    notes = Path(os.environ["RUNNER_TEMP"]) / "core-release-notes.md"
    notes.write_text(f"Patched upstream **{source['upstreamTag']}** (`{source['upstreamCommit']}`).\n\n"
        "Built for Android API 26, with arm64-v8a, armeabi-v7a and x86_64 artifacts. "
        "All ABI hashes, sizes and ELF architectures were verified. "
        "The candidate passed both Mihomet clients on API 26 and 35 (x86_64):\n\n"
        f"- Verified stable **{stable['tag']}**: `{stable['commit']}` (annotated tag `{stable['tagObject']}`).\n"
        f"- Reviewed regression **{regression['version']}**: `{regression['commit']}`.\n\n"
        "The signed manifest includes the four test reports, mandatory-suite counts, "
        "APK hashes and raw-log hashes. Full raw logs are retained as workflow artifacts.\n\n"
        f"Core installation requires a new Mihomet APK, version **{MIN_APP_VERSION}** or newer, "
        "trusting the active manifest signing key. "
        f"{migration}"
        "Runtime smoke results do not certify the historical APK's update signature path. "
        "The manifest signature is verified against the active release public key, "
        "and the new app verifies it again before installation.\n\n"
        f"Build sources: https://github.com/mihomet/core/tree/{sha}\n\n"
        f"Upstream sources: https://github.com/MetaCubeX/mihomo/tree/{source['upstreamCommit']}\n\n"
        f"Patch SHA-256: `{source['patchSha256']}`.\n\n"
        "Physical ARM and root/TProxy hardware were not exercised by the emulator suites.\n")
    artifacts = [str(dist / f"libmihomo-{abi}.so") for abi in manifest["artifacts"]]
    artifacts += [str(dist / name) for name in ("SHA256SUMS", "manifest.json", "manifest.json.sig")]
    subprocess.run(["gh", "release", "create", tag, "--repo", "mihomet/core", "--verify-tag", "--title", tag,
                    "--notes-file", str(notes), *artifacts], check=True)
