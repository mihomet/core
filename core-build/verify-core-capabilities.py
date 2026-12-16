#!/usr/bin/env python3
"""Exercise actual selected binaries; run under the caller's shared build lock."""
import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import time

NATIVE = "mihomet.least-load.native-bounded-burst"
REALITY = "mihomet.reality.mldsa65-verify"
VERSION = "v1.19.34-local-capability-probe"
EXPECTED = {NATIVE: 1, REALITY: 1}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capability_json(data):
    if len(data) > 16384:
        raise ValueError("oversized discovery")
    value = json.loads(data)
    if type(value) is not dict or value.get("schemaVersion") != 1:
        raise ValueError("unsupported/missing discovery schema")
    if type(value.get("schemaVersion")) is not int:
        raise ValueError("invalid schema type")
    if value.get("implementation") != "mihomet-core":
        raise ValueError("unexpected implementation")
    if value.get("meta") is not True or value.get("version") != VERSION:
        raise ValueError("identity/version mismatch")
    capabilities = value.get("capabilities")
    if type(capabilities) is not list or len(capabilities) > 32:
        raise ValueError("invalid capability list")
    seen = {}
    for item in capabilities:
        if type(item) is not dict or set(item) != {"id", "revision"}:
            raise ValueError("malformed capability")
        if type(item["id"]) is not str or type(item["revision"]) is not int:
            raise ValueError("invalid capability types")
        if item["id"] in seen:
            raise ValueError("duplicate capability")
        seen[item["id"]] = item["revision"]
    if seen != EXPECTED:
        raise ValueError("required native contracts unavailable")
    return value


def http_request(port, method, target, token=None, body=None):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        headers = {"Connection": "close"}
        if token is not None:
            headers["Authorization"] = token
        if body is not None:
            headers["Content-Type"] = "application/json"
        client.request(method, target, body=body, headers=headers)
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main():
    parser = argparse.ArgumentParser()
    for name in ("new", "old", "parent", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    binaries = {name: getattr(args, name).resolve() for name in ("old", "parent", "new")}
    evidence = {"binaries": {}, "matrix": [], "preflight": [], "rest": []}
    environment = {k: v for k, v in os.environ.items() if not k.startswith("CLASH_")}
    environment.update(GOMAXPROCS="2", GOMEMLIMIT="2GiB")
    minimal = "profile: {store-selected: false, store-fake-ip: false}\ndns: {enable: false}\nmode: rule\n"
    for name, executable in binaries.items():
        evidence["binaries"][name] = {"bytes": executable.stat().st_size, "sha256": digest(executable)}
        result = subprocess.run([str(executable), "-v"], capture_output=True, timeout=5, env=environment)
        assert result.returncode == 0 and VERSION.encode() in result.stdout
        (output / (name + "-version.txt")).write_bytes(result.stdout)
        home = output / (name + "-matrix-home")
        home.mkdir()
        cases = {
            "legacy-default": (minimal, True),
            "unknown-required-marker": (minimal + "required-capabilities: [{id: future.unavailable, revision: 1}]\n", name != "new"),
            "future-native-revision": (minimal + f"required-capabilities: [{{id: {NATIVE}, revision: 2}}]\n", name != "new"),
            "malformed-required-null": (minimal + "required-capabilities: null\n", name != "new"),
            "supported-native-requirement": (minimal + f"required-capabilities: [{{id: {NATIVE}, revision: 1}}]\n", True),
            "supported-reality-requirement": (minimal + f"required-capabilities: [{{id: {REALITY}, revision: 1}}]\n", True),
            "native-runtime-config": (minimal + f"""required-capabilities: [{{id: {NATIVE}, revision: 1}}]
proxy-groups:
  - name: native
    type: load-balance
    strategy: least-load
    least-load:
      observer: {{cadence: bounded-burst, url: http://127.0.0.1:9, interval: 10s, sampling: 1, timeout: 1s}}
rules: ["MATCH,native"]
""", name != "old"),
            "capability-does-not-relax-method": (minimal + f"""required-capabilities: [{{id: {NATIVE}, revision: 1}}]
proxy-groups:
  - name: native
    type: load-balance
    strategy: least-load
    least-load:
      observer: {{cadence: bounded-burst, method: GET, url: http://127.0.0.1:9, interval: 10s, sampling: 1, timeout: 1s}}
""", False),
        }
        # A malformed verifier key is silently ignored in the pinned old parser.
        public_key = base64.urlsafe_b64encode(bytes(32)).decode().rstrip("=")
        cases["required-reality-invalid-key"] = (minimal + f"""required-capabilities: [{{id: {REALITY}, revision: 1}}]
proxies:
  - {{name: reality, type: vless, server: example.invalid, port: 443, uuid: b831381d-6324-4d53-ad4f-8cda48b30811, tls: true, client-fingerprint: chrome, reality-opts: {{public-key: {public_key}, mldsa65-verify: invalid}}}}
""", name == "old")
        for case, (payload, success) in cases.items():
            profile = output / (name + "-" + case + ".yaml")
            profile.write_text(payload)
            result = subprocess.run([str(executable), "-t", "-d", str(home), "-f", str(profile)], capture_output=True, timeout=10, env=environment)
            log = result.stdout + result.stderr
            (output / (name + "-" + case + ".log")).write_bytes(log)
            assert (result.returncode == 0) == success, (name, case, result.returncode, log)
            if name == "new" and case in ("unknown-required-marker", "future-native-revision", "malformed-required-null"):
                assert b"required-capabilities" in log
                assert b"Start initial configuration" not in log
            evidence["matrix"].append({"binary": name, "case": case, "exitCode": result.returncode, "expectedSuccess": success})

    # CLI must return before opening a profile/FIFO, reading stdin or executing
    # config, age, controller and post-up overrides. All values are synthetic.
    early = output / "early"
    early.mkdir()
    fifo = early / "profile.fifo"
    os.mkfifo(fifo)
    forbidden_home = early / "must-not-create"
    post_marker = early / "must-not-run"
    base_env = environment | {"HOME": str(early), "XDG_CONFIG_HOME": str(early / "xdg"),
        "CLASH_CONFIG_STRING": "PRIVATE_CANARY_INVALID_BASE64!", "CLASH_OVERRIDE_SECRET": "PRIVATE_CANARY_SECRET",
        "CLASH_AGE_SECRET_KEY": "PRIVATE_CANARY_INVALID_AGE", "CLASH_POST_UP": "touch " + str(post_marker)}
    for index, extra in enumerate((["-f", str(fifo)], ["-f", "-"], ["-v", "-t", "-config", "not-base64!", "-ext-ctl", "127.0.0.1:1"])):
        case_env = base_env.copy()
        if index < 2:
            # These cases must reach the FIFO/stdin branch if early discovery
            # regresses, rather than failing on a competing base64 override.
            case_env.pop("CLASH_CONFIG_STRING")
        process = subprocess.Popen([str(binaries["new"]), "-capabilities", "-d", str(forbidden_home), *extra], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=case_env)
        try:
            code = process.wait(timeout=5)  # stdin deliberately stays open.
            stdout, stderr = process.communicate(timeout=1)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        assert code == 0 and stderr == b"", (code, stderr)
        report = capability_json(stdout)
        assert b"PRIVATE_CANARY" not in stdout and str(early).encode() not in stdout
        assert not forbidden_home.exists() and not post_marker.exists() and not (early / "xdg").exists()
        (output / f"cli-early-{index}.json").write_bytes(stdout)
    evidence["earlyCli"] = {"stdinUnread": True, "fifoUnread": True, "profileOverridesIgnored": True, "noHomeOrPostUpFiles": True}

    # Exercise replacement of one actual selected path, not version-only cache.
    selected = output / "selected-core"
    for name in ("new", "old", "parent", "new"):
        shutil.copyfile(binaries[name], selected)
        selected.chmod(0o755)
        before = digest(selected)
        result = subprocess.run([str(selected), "-capabilities"], capture_output=True, timeout=5, env=environment)
        admitted = False
        try:
            if result.returncode == 0:
                capability_json(result.stdout)
                admitted = True
        except (ValueError, TypeError, KeyError):
            pass
        assert admitted == (name == "new"), (name, result.returncode, result.stdout, result.stderr)
        assert before == digest(selected)
        evidence["preflight"].append({"selectedSource": name, "sha256": before, "exitCode": result.returncode, "admitted": admitted})
        (output / (name + "-discovery.stdout")).write_bytes(result.stdout)
        (output / (name + "-discovery.stderr")).write_bytes(result.stderr)
    selected.unlink()

    # Start each actual binary on a loopback-only synthetic controller, verify
    # absent/wrong credentials and the same report under valid credentials.
    for name, executable in binaries.items():
        port = free_port()
        profile = output / (name + "-controller.yaml")
        profile.write_text(minimal + f"external-controller: 127.0.0.1:{port}\nsecret: synthetic-controller-secret\n")
        home = output / (name + "-controller-home")
        home.mkdir()
        with (output / (name + "-controller.log")).open("wb") as stream:
            process = subprocess.Popen([str(executable), "-d", str(home), "-f", str(profile)], stdout=stream, stderr=stream, env=environment)
            try:
                deadline = time.monotonic() + 10
                while True:
                    assert process.poll() is None, (name, "controller exited")
                    try:
                        status, body = http_request(port, "GET", "/version")
                        break
                    except (ConnectionError, OSError):
                        if time.monotonic() > deadline:
                            raise AssertionError((name, "controller timeout"))
                        time.sleep(0.02)
                assert status == 401 and b"capabilities" not in body
                for token in ("Bearer wrong", "Basic synthetic-controller-secret"):
                    status, body = http_request(port, "GET", "/version", token)
                    assert status == 401 and b"capabilities" not in body
                status, body = http_request(port, "GET", "/version", "Bearer synthetic-controller-secret")
                assert status == 200
                value = json.loads(body)
                assert value["meta"] is True and value["version"] == VERSION
                if name == "new":
                    assert capability_json(body) == report
                    # An authenticated reload rejects an unknown requirement
                    # before replacing the live configuration/controller.
                    payload = json.dumps({"payload": minimal + "required-capabilities: [{id: private.canary9821, revision: 1}]\n"})
                    bad_status, bad_body = http_request(port, "PUT", "/configs", "Bearer synthetic-controller-secret", payload)
                    assert bad_status == 400 and b"required-capabilities" in bad_body and b"private.canary9821" not in bad_body
                    assert http_request(port, "GET", "/version", "Bearer synthetic-controller-secret")[0] == 200
                    (output / "new-invalid-reload.json").write_bytes(bad_body)
                else:
                    assert "schemaVersion" not in value and "capabilities" not in value
                (output / (name + "-rest-version.json")).write_bytes(body)
                evidence["rest"].append({"binary": name, "missingSecret": 401, "wrongSecret": 401, "wrongScheme": 401, "authorized": status, "hasCapabilities": "capabilities" in value})
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                try:
                    exit_code = process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise AssertionError((name, "failed to stop cleanly"))
                assert exit_code == 0, (name, exit_code)
        # The process that owned the loopback socket has exited.
        with socket.socket() as sock:
            sock.settimeout(0.1)
            assert sock.connect_ex(("127.0.0.1", port)) != 0
    evidence["allOwnedProcessesExited"] = True
    evidence["sameSyntheticVersionForAllBinaries"] = VERSION
    evidence["result"] = "PASS"
    (output / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps({"result": "PASS", "matrixRows": len(evidence["matrix"]), "preflightReplacementSequence": [row["admitted"] for row in evidence["preflight"]], "actualAuthenticatedControllers": len(evidence["rest"]), "allOwnedProcessesExited": True}))


if __name__ == "__main__":
    main()
