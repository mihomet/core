#!/usr/bin/env python3
"""Resolve stable upstream releases and verify the artifacts before publication."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

ABIS = {"arm64-v8a": (2, 183), "armeabi-v7a": (1, 40), "x86_64": (2, 62)}
ASSETS = {f"libmihomo-{abi}.so" for abi in ABIS} | {"SHA256SUMS", "manifest.json", "manifest.json.sig"}


def api(path, missing_ok=False):
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False)
    if result.returncode:
        if missing_ok and "HTTP 404" in result.stderr:
            return None
        raise RuntimeError(f"GitHub API failed for {path}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def stable_version(tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Only stable upstream vX.Y.Z tags are accepted")
    return tuple(int(part) for part in tag[1:].split("."))


def core_version(tag):
    match = re.fullmatch(r"core-(v[0-9]+\.[0-9]+\.[0-9]+)-mihomet\.([1-9][0-9]*)", tag)
    if not match:
        raise ValueError("Expected core-vX.Y.Z-mihomet.N with a positive revision")
    return match[1], int(match[2])


def newer_than_latest(tag, latest):
    if latest is None:
        return True
    version, revision = core_version(tag)
    previous, number = core_version(latest["tag_name"])
    return (stable_version(version), revision) > (stable_version(previous), number)


def plan(upstream, existing, requested_core_tag="", scheduled=False):
    version = upstream["tag_name"]
    stable_version(version)
    if upstream.get("draft") or upstream.get("prerelease"):
        raise ValueError("Draft and prerelease upstream versions are not published")
    core_tag = requested_core_tag or f"core-{version}-mihomet.1"
    if core_version(core_tag)[0] != version:
        raise ValueError("Core tag must match the resolved upstream version")
    if existing and existing.get("tag_name", core_tag) != core_tag:
        raise ValueError("Existing release tag does not match request")
    complete = existing and not existing.get("draft") and not existing.get("prerelease") and ASSETS <= {
        asset["name"] for asset in existing.get("assets", []) if asset.get("state") == "uploaded"
    }
    if existing and not complete:
        raise ValueError("An incomplete release already exists; refusing to replace its binaries")
    return {"upstream": version, "tag": core_tag, "version": core_tag.removeprefix("core-"),
            "build": not (scheduled and complete)}


def resolve():
    event = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")
    ref = os.environ.get("GITHUB_REF", "")
    requested = os.environ.get("INPUT_UPSTREAM_TAG", "").strip()
    core_tag = ""
    if event == "push":
        core_tag = ref.removeprefix("refs/tags/")
        requested, _ = core_version(core_tag)
    if requested:
        stable_version(requested)
    upstream = api("repos/MetaCubeX/mihomo/releases/" + (f"tags/{requested}" if requested else "latest"))
    version = upstream["tag_name"]
    stable_version(version)
    if requested and version != requested:
        raise ValueError("Upstream API returned a different tag")
    if event in {"workflow_dispatch", "pull_request"}:
        pinned = Path(__file__).with_name("candidate-version.txt").read_text().strip()
        default_version, default_revision = core_version("core-" + pinned)
        revision = os.environ.get("INPUT_CORE_REVISION") or (default_revision if default_version == version else 1)
        core_tag = f"core-{version}-mihomet.{revision}"
        core_version(core_tag)
    wanted_tag = core_tag or f"core-{version}-mihomet.1"
    existing = api(f"repos/mihomet/core/releases/tags/{wanted_tag}", missing_ok=True)
    output = plan(upstream, existing, core_tag, scheduled=event == "schedule")
    obj = api(f"repos/MetaCubeX/mihomo/git/ref/tags/{version}")["object"]
    while obj["type"] == "tag":
        obj = api(f"repos/MetaCubeX/mihomo/git/tags/{obj['sha']}")["object"]
    if obj["type"] != "commit" or not re.fullmatch(r"[0-9a-f]{40}", obj["sha"]):
        raise ValueError("Upstream tag must resolve to an immutable commit")
    output["commit"] = obj["sha"]
    output["publish"] = event in {"schedule", "push"} or (
        event == "workflow_dispatch" and os.environ.get("INPUT_PUBLISH") == "true"
    )
    if existing and output["publish"]:
        output["build"] = False
    elif output["publish"]:
        latest = api("repos/mihomet/core/releases/latest", missing_ok=True)
        if not newer_than_latest(wanted_tag, latest):
            if event != "schedule":
                raise ValueError("Refusing to publish an older core version")
            output["build"] = False
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        for key, value in output.items():
            handle.write(f"{key}={str(value).lower() if isinstance(value, bool) else value}\n")
    print(json.dumps(output, indent=2))


def inspect_android_elf(data, abi):
    elf_class, machine = ABIS[abi]
    header = "<HHIIIIIHHHHHH" if elf_class == 1 else "<HHIQQQIHHHHHH"
    program = "<8I" if elf_class == 1 else "<IIQQQQQQ"
    try:
        fields = struct.unpack_from(header, data, 16)
        kind, actual_machine, version, _, phoff = fields[:5]
        ehsize, phsize, phnum = fields[7:10]
        if (data[:7] != b"\x7fELF" + bytes([elf_class, 1, 1]) or
                (kind, actual_machine, version) != (3, machine, 1) or
                ehsize != 16 + struct.calcsize(header) or phsize != struct.calcsize(program) or
                not 0 < phnum < 65535 or phoff < ehsize or phoff + phnum * phsize > len(data)):
            raise ValueError("Invalid Android ELF header")
        alignments, interpreters, apis = [], [], []
        minimum = 4096 if elf_class == 1 else 16384
        for i in range(phnum):
            values = struct.unpack_from(program, data, phoff + i * phsize)
            if elf_class == 1:
                kind, offset, address, _, size, memsize, _, alignment = values
            else:
                kind, _, offset, address, _, size, memsize, alignment = values
            if offset + size > len(data):
                raise ValueError("Truncated Android ELF segment")
            if kind == 1:
                if (size > memsize or alignment < minimum or alignment & (alignment - 1) or
                        offset % alignment != address % alignment):
                    raise ValueError("Android ELF load segments have invalid page alignment")
                alignments.append(alignment)
            elif kind == 3:
                interpreters.append(data[offset:offset + size])
            elif kind == 4:
                end = offset + size
                while offset < end:
                    namesize, descsize, note_type = struct.unpack_from("<III", data, offset)
                    name = offset + 12
                    desc = name + (namesize + 3) // 4 * 4
                    next_note = desc + (descsize + 3) // 4 * 4
                    if next_note > end:
                        raise ValueError("Truncated Android ELF note")
                    if note_type == 1 and data[name:name + namesize] == b"Android\0":
                        if descsize < 4:
                            raise ValueError("Missing Android API in ELF note")
                        apis.append(struct.unpack_from("<I", data, desc)[0])
                    offset = next_note
        linker = b"/system/bin/linker" + (b"64" if elf_class == 2 else b"") + b"\0"
        if not alignments or interpreters != [linker] or apis != [26]:
            raise ValueError("Android ELF must use the Android linker and target API 26")
        return {"androidApi": 26, "loadAlignments": alignments}
    except struct.error as error:
        raise ValueError("Truncated Android ELF") from error


def verify_source(source, expected_tag, build_commit=None, patch_sha256=None):
    upstream, _ = core_version(expected_tag)
    if (not isinstance(source, dict) or source.get("upstreamTag") != upstream or
            type(source.get("androidApi")) is not int or source["androidApi"] != 26 or
            any(not isinstance(source.get(k), str) or not re.fullmatch(pattern, source[k])
                for k, pattern in (("upstreamCommit", r"[0-9a-f]{40}"),
                                   ("buildCommit", r"[0-9a-f]{40}"), ("patchSha256", r"[0-9a-f]{64}")))):
        raise ValueError("Invalid core build provenance")
    if build_commit is not None and source["buildCommit"] != build_commit:
        raise ValueError("Manifest build commit differs from the publishing source")
    if patch_sha256 is not None and source["patchSha256"] != patch_sha256:
        raise ValueError("Manifest patch differs from the publishing source")


def verify(directory, expected_tag):
    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if type(manifest.get("schema")) is not int or manifest["schema"] != 1 or manifest.get("version") != expected_tag:
        raise ValueError("Manifest version must equal the release tag")
    verify_source(manifest.get("source"), expected_tag)
    if set(manifest.get("artifacts", {})) != set(ABIS):
        raise ValueError("All three Android ABIs must be present")
    expected_sums = {}
    for abi in ABIS:
        artifact = manifest["artifacts"][abi]
        filename = f"libmihomo-{abi}.so"
        data = (directory / filename).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if (artifact.get("file") != filename or type(artifact.get("size")) is not int or
                artifact["size"] != len(data) or artifact.get("sha256") != digest):
            raise ValueError(f"Invalid checksum, size or file name: {abi}")
        inspect_android_elf(data, abi)
        if expected_tag.removeprefix("core-").encode() not in data:
            raise ValueError(f"Missing core version stamp: {abi}")
        expected_sums[filename] = digest
    sums = {}
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](libmihomo-[a-z0-9_-]+\.so)", line)
        if not match or match[2] in sums:
            raise ValueError("Malformed or duplicate SHA256SUMS entry")
        sums[match[2]] = match[1]
    if sums != expected_sums:
        raise ValueError("SHA256SUMS differs from the verified binaries")
    signature_required = os.environ.get("REQUIRE_SIGNATURE") == "true" or (directory / "manifest.json.sig").exists()
    if signature_required:
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(Path(__file__).with_name("core-update-public-key.pem")),
                        "-signature", str(directory / "manifest.json.sig"), str(manifest_path)], check=True)
    signature_status = "signature verified" if signature_required else "unsigned candidate; not publishable"
    print(f"Verified {expected_tag}: ABI hashes, sizes, API 26 ELF, page alignment and checksums; {signature_status}")


if __name__ == "__main__":
    if sys.argv[1:] == ["resolve"]:
        resolve()
    elif len(sys.argv) == 4 and sys.argv[1] == "verify":
        verify(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit("Usage: upstream.py resolve | verify DIST RELEASE_TAG")
