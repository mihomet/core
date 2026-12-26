#!/usr/bin/env python3
"""Run real Android suites and bind all four client/API results to the candidate."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

from client_release import validate_core_update_trust

from compatibility import (APIS, ROLES, MANDATORY_SUITES, REGRESSION_SUITES,
                           STABLE_CORE_SUITES, uses_core_matrix, candidate_digest, digest,
                           require_suites, validate_compatibility)


def instrumentation_args(role, client, sha256):
    if not uses_core_matrix(role, client):
        return []
    return ["-e", "class", ",".join(STABLE_CORE_SUITES),
            "-e", "coreLane", "new", "-e", "expectedCoreSha256", sha256]


def parse_results(output, role, client=None):
    if role not in ROLES:
        raise ValueError("Unknown client test role")
    if any(marker in output for marker in ("FAILURES!!!", "INSTRUMENTATION_FAILED", "Process crashed", "shortMsg=")):
        raise ValueError("Android instrumentation reported a failure")
    if re.findall(r"^INSTRUMENTATION_CODE: (-?\d+)\s*$", output, re.MULTILINE) != ["-1"]:
        raise ValueError("Instrumentation must finish exactly once with its success code")
    active, completed, suites = set(), {}, {}
    status = {}
    for line in output.splitlines():
        if line.startswith("INSTRUMENTATION_STATUS: "):
            key, separator, value = line[len("INSTRUMENTATION_STATUS: "):].partition("=")
            if separator:
                status[key] = value
        elif line.startswith("INSTRUMENTATION_STATUS_CODE: "):
            code = int(line.partition(": ")[2])
            identity = (status.get("class"), status.get("test"))
            if not all(identity) or identity in completed or code not in {1, 0, -3, -4}:
                raise ValueError("Malformed, duplicate or failed Android test status")
            if code == 1:
                if identity in active:
                    raise ValueError("Duplicate Android test start")
                active.add(identity)
            else:
                if identity not in active and code != -3:
                    raise ValueError("Android test completion has no matching start")
                active.discard(identity)
                completed[identity] = code
                counts = suites.setdefault(identity[0], {"passed": 0, "skipped": 0})
                counts["passed" if code == 0 else "skipped"] += 1
            status = {}
    summary = re.findall(r"^OK \((\d+) tests?\)\s*$", output, re.MULTILINE)
    counts = Counter(completed.values())
    if active or status or len(summary) != 1 or int(summary[0]) != counts[0] + counts[-4] or not counts[0]:
        raise ValueError("Android test summary is missing, empty or inconsistent with completed tests")
    result = {"run": int(summary[0]), "passed": counts[0], "skipped": counts[-3] + counts[-4], "suites": suites}
    require_suites(result, role, client)
    return result


def single_file(root, name):
    candidates = list(root.rglob(name))
    if len(candidates) != 1:
        raise ValueError(f"Expected one {name}; got {candidates}")
    return candidates[0]


def run(root, role, expected_api):
    if role not in ROLES or expected_api not in APIS:
        raise ValueError("Only the stable/regression clients on API 26/35 are accepted")
    evidence_path = Path("core-smoke.json")
    evidence_path.unlink(missing_ok=True)
    Path("core-smoke.log").write_text("Android instrumentation has not completed.\n")
    manifest_data = single_file(root, "manifest.json").read_bytes()
    manifest = json.loads(manifest_data)
    client = validate_core_update_trust(manifest)[role]
    app = single_file(root, "app-x86_64-debug.apk")
    tests = single_file(root, "app-debug-androidTest.apk")
    with zipfile.ZipFile(app) as apk:
        binary = apk.read("lib/x86_64/libmihomo.so")
    artifact = manifest["artifacts"]["x86_64"]
    if len(binary) != artifact["size"] or digest(binary) != artifact["sha256"]:
        raise ValueError("Smoke APK does not contain the exact candidate core")
    adb = str(Path(os.environ["ANDROID_HOME"]) / "platform-tools/adb")
    serial = subprocess.check_output([adb, "-e", "get-serialno"], text=True).strip()
    if not re.fullmatch(r"emulator-[0-9]+", serial):
        raise ValueError("Core CI only operates on an explicitly selected emulator")
    command = [adb, "-s", serial]
    api = subprocess.check_output(command + ["shell", "getprop", "ro.build.version.sdk"], text=True).strip()
    abi = subprocess.check_output(command + ["shell", "getprop", "ro.product.cpu.abi"], text=True).strip()
    if api != str(expected_api) or abi != "x86_64":
        raise ValueError("Emulator API/ABI does not match the required test matrix")
    for apk in (app, tests):
        subprocess.run(command + ["install", "-r", str(apk)], check=True)
    instrument = command + ["shell", "am", "instrument", "-w", "-r",
                            *instrumentation_args(role, client, artifact["sha256"]),
                            "org.mihomet.app.test/androidx.test.runner.AndroidJUnitRunner"]
    try:
        result = subprocess.run(instrument, text=True, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired as error:
        output = error.stdout or b""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        Path("core-smoke.log").write_text(output + "\nInstrumentation timed out.\n")
        raise RuntimeError("Android instrumentation timed out") from error
    output = result.stdout + result.stderr
    Path("core-smoke.log").write_text(output)
    print(output)
    result.check_returncode()
    evidence = {
        "schema": 1, "clientRole": role, "client": client,
        "candidateManifestSha256": candidate_digest(manifest), "api": expected_api, "abi": abi,
        "tests": parse_results(output, role, client), "logSha256": digest(output.encode()),
        "apks": {apk.name: digest(apk.read_bytes()) for apk in (app, tests)},
    }
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n")


def attach(directory, evidence_root):
    path = directory / "manifest.json"
    candidate_data = path.read_bytes()
    manifest = json.loads(candidate_data)
    if "compatibility" in manifest:
        raise ValueError("Candidate already contains compatibility evidence")
    reports = []
    for role in ROLES:
        for api in APIS:
            root = evidence_root / f"core-smoke-{role}-api-{api}"
            report = json.loads((root / "core-smoke.json").read_text())
            log = (root / "core-smoke.log").read_bytes()
            if (report.get("clientRole") != role or report.get("api") != api
                    or report.get("logSha256") != digest(log)):
                raise ValueError(f"Mismatched client/API or raw log evidence: {role}/{api}")
            if report.get("tests") != parse_results(log.decode("utf-8"), role, report["client"]):
                raise ValueError(f"Android evidence disagrees with its raw test log: {role}/{api}")
            reports.append(report)
    manifest["compatibility"] = {"android": reports}
    validate_compatibility(manifest)
    path.write_text(json.dumps(manifest, indent=2) + "\n")


def main(args):
    if len(args) == 4 and args[0] == "run":
        run(Path(args[1]), args[2], int(args[3]))
    elif len(args) == 3 and args[0] == "attach":
        attach(Path(args[1]), Path(args[2]))
    else:
        raise SystemExit("Usage: run-smoke.py run APKS stable|regression API | attach DIST EVIDENCE")


if __name__ == "__main__":
    main(sys.argv[1:])
