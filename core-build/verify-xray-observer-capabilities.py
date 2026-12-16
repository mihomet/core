#!/usr/bin/env python3
"""Stage-5 delta on actual binaries; run under one caller-owned build lock."""
import argparse
import hashlib
import http.client
import http.server
import threading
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
XRAY = "mihomet.least-load.xray-observatory-finite"
VERSION = "v1.19.34-local-capability-probe"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest_fd(descriptor):
    value = hashlib.sha256()
    offset = 0
    while True:
        data = os.pread(descriptor, 1 << 20, offset)
        if not data:
            return value.hexdigest()
        value.update(data)
        offset += len(data)


def report(data):
    assert len(data) <= 16384
    value = json.loads(data)
    assert type(value) is dict
    assert type(value.get("schemaVersion")) is int and value["schemaVersion"] == 1
    assert value.get("implementation") == "mihomet-core"
    assert value.get("meta") is True and value.get("version") == VERSION
    rows = value.get("capabilities")
    assert type(rows) is list and len(rows) <= 32
    seen = {}
    for row in rows:
        assert type(row) is dict and set(row) == {"id", "revision"}
        assert type(row["id"]) is str and type(row["revision"]) is int
        assert 0 < row["revision"] <= 2**32-1 and row["id"] not in seen
        seen[row["id"]] = row["revision"]
    return value, seen


def request(port, token=None, method="GET", body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        headers = {"Connection": "close"}
        if token:
            headers["Authorization"] = token
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request(method, "/version" if method == "GET" else "/configs", body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    for name in ("new", "accepted", "old", "prior-evidence", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    binaries = {key: getattr(args, key).resolve() for key in ("old", "accepted", "new")}
    prior = json.loads(args.prior_evidence.read_text())
    assert digest(binaries["accepted"]) == prior["binaries"]["new"]["sha256"]
    assert digest(binaries["old"]) == prior["binaries"]["old"]["sha256"]
    environment = {key: value for key, value in os.environ.items() if not key.startswith("CLASH_")}
    environment.update(GOMAXPROCS="2", GOMEMLIMIT="2GiB")
    evidence = {"binaries": {}, "matrix": [], "preflight": [], "rest": [], "priorEvidenceSha256": digest(args.prior_evidence), "verificationScriptSha256": digest(Path(__file__))}
    for key, binary in binaries.items():
        evidence["binaries"][key] = {"sha256": digest(binary), "bytes": binary.stat().st_size}
        version = subprocess.run([str(binary), "-v"], capture_output=True, timeout=5, env=environment)
        assert version.returncode == 0 and VERSION.encode() in version.stdout
    reports = {}
    for key in ("accepted", "new"):
        completed = subprocess.run([str(binaries[key]), "-capabilities"], capture_output=True, timeout=5, env=environment)
        assert completed.returncode == 0 and not completed.stderr
        value, seen = report(completed.stdout)
        assert seen[NATIVE] == 1 and seen[REALITY] == 1
        assert (seen.get(XRAY) == 1) == (key == "new")
        reports[key] = value
        (output/(key+"-cli.json")).write_bytes(completed.stdout)
    minimal = "profile: {store-selected: false, store-fake-ip: false}\ndns: {enable: false}\nmode: rule\nrules: [MATCH,DIRECT]\n"
    # MATCH must be a single comma-delimited rule string, not two YAML entries.
    minimal = minimal.replace("rules: [MATCH,DIRECT]", "rules: ['MATCH,DIRECT']")
    requirement = f"required-capabilities: [{{id: {XRAY}, revision: 1}}]\n"
    declared = """proxies:
  - {name: 'opaque/東京', type: direct}
xray-observatories:
  shared:
    mode: MODE
    subject-selector: ['opaque/']
    max-nodes: 4
OBSERVER_FIELDS
proxy-groups:
  - name: arbitrary-balancer
    type: load-balance
    strategy: least-load
    fallback: DIRECT
    least-load:
      observatory: shared
      selector: ['opaque/']
      costs: [{match: 'opaque/', value: 0.25}]
      expected: 1
      baselines: [20ms]
"""
    basic = declared.replace("MODE", "basic").replace("OBSERVER_FIELDS", "    probe-url: http://127.0.0.1:1/check")
    burst = declared.replace("MODE", "burst").replace("OBSERVER_FIELDS", "    ping-config: {destination: 'http://127.0.0.1:1/check', http-method: GET, interval: 10s, sampling: 2, timeout: 1s}")
    bounded = f"""required-capabilities: [{{id: {NATIVE}, revision: 1}}]
proxy-groups:
  - name: bounded-existing
    type: load-balance
    strategy: least-load
    least-load:
      observer: {{cadence: bounded-burst, url: 'http://127.0.0.1:1', interval: 10s, sampling: 1, timeout: 1s}}
"""
    cases = {
        "legacy": (minimal, {"old", "accepted", "new"}),
        "required-only": (minimal+requirement, {"old", "new"}),
        "basic-native": (minimal+requirement+basic, {"new"}),
        "burst-get-native": (minimal+requirement+burst, {"new"}),
        "unsupported-method": (minimal+requirement+burst.replace("http-method: GET", "http-method: POST"), set()),
        "connectivity-without-hook": (minimal+requirement+burst.replace("sampling: 2", "sampling: 2, connectivity: 'http://127.0.0.1:1/network'"), set()),
        "empty-subjects": (minimal+requirement+basic.replace("subject-selector: ['opaque/']", "subject-selector: []"), set()),
        "future-revision": (minimal+requirement.replace("revision: 1", "revision: 2"), {"old"}),
        "existing-bounded": (minimal+bounded, {"accepted", "new"}),
        "ignored-observer-declaration": (minimal+requirement+"xray-observatories: {unused: {mode: basic, subject-selector: ['opaque/']}}\n", {"old"}),
    }
    for key, binary in binaries.items():
        for name, (source, admitted) in cases.items():
            home = output/(key+"-"+name+"-home")
            home.mkdir()
            profile = output/(key+"-"+name+".yaml")
            profile.write_text(source)
            command = [str(binary), "-t", "-d", str(home), "-f", str(profile)]
            result = subprocess.run(command, capture_output=True, timeout=10, env=environment)
            (output/(key+"-"+name+".log")).write_bytes(result.stdout+result.stderr)
            assert (result.returncode == 0) == (key in admitted), (key, name, result.returncode, result.stdout, result.stderr)
            evidence["matrix"].append({"binary": key, "case": name, "command": command, "exitCode": result.returncode, "accepted": result.returncode == 0})
    selected = output/"actual-selected-binary"
    for key in ("new", "accepted", "old", "new"):
        temporary = output/"replacement.tmp"
        shutil.copy2(binaries[key], temporary)
        os.replace(temporary, selected)
        descriptor = os.open(selected, os.O_RDONLY | os.O_CLOEXEC)
        try:
            fingerprint = os.fstat(descriptor)
            opened_sha = digest_fd(descriptor)
            assert opened_sha == digest(binaries[key])
            # The CLI executes the exact opened file, not a later path lookup.
            result = subprocess.run([f"/proc/self/fd/{descriptor}", "-capabilities"], pass_fds=(descriptor,), capture_output=True, timeout=5, env=environment)
        finally:
            os.close(descriptor)
        allowed = False
        if result.returncode == 0:
            _, seen = report(result.stdout)
            allowed = seen.get(XRAY) == 1 and seen.get(NATIVE) == 1
        assert allowed == (key == "new")
        evidence["preflight"].append({"source": key, "selectedSha256": digest(selected), "openedExecutableSha256": opened_sha, "device": fingerprint.st_dev, "inode": fingerprint.st_ino, "launch": "held executable fd via /proc/self/fd", "exitCode": result.returncode, "admitted": allowed})
    # Keep an executable open, replace its pathname, then prove fd execution
    # still binds the original image while ordinary path execution sees the old core.
    descriptor = os.open(selected, os.O_RDONLY | os.O_CLOEXEC)
    try:
        opened_sha = digest_fd(descriptor)
        assert opened_sha == digest(binaries["new"])
        temporary = output/"replacement.tmp"
        shutil.copy2(binaries["accepted"], temporary)
        os.replace(temporary, selected)
        pinned = subprocess.run([f"/proc/self/fd/{descriptor}", "-capabilities"], pass_fds=(descriptor,), capture_output=True, timeout=5, env=environment)
        unpinned = subprocess.run([str(selected), "-capabilities"], capture_output=True, timeout=5, env=environment)
        assert pinned.returncode == unpinned.returncode == 0
        assert report(pinned.stdout)[1].get(XRAY) == 1
        assert XRAY not in report(unpinned.stdout)[1]
        evidence["openedFileReplacement"] = {"openedSha256": opened_sha, "replacementSha256": digest(selected), "fdLaunchedNewContract": True, "pathLaunchedNewContract": False}
    finally:
        os.close(descriptor)
    for key in ("accepted", "new"):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        home = output/(key+"-controller-home")
        home.mkdir()
        profile = output/(key+"-controller.yaml")
        profile.write_text(minimal+f"external-controller: 127.0.0.1:{port}\nsecret: stage5-local-secret\n")
        with (output/(key+"-controller.log")).open("wb") as stream:
            controller_binary = output/(key+"-launched-controller")
            shutil.copy2(binaries[key], controller_binary)
            command = [str(controller_binary), "-d", str(home), "-f", str(profile)]
            process = subprocess.Popen(command, env=environment, stdout=stream, stderr=stream)
            try:
                deadline = time.monotonic()+10
                while True:
                    assert process.poll() is None, (key, "controller exited")
                    try:
                        status, body = request(port)
                        break
                    except OSError:
                        assert time.monotonic() < deadline, (key, "controller timeout")
                        time.sleep(0.02)
                assert status == 401 and b"capabilities" not in body
                mapped_image = Path(f"/proc/{process.pid}/exe")
                mapped_sha = digest(mapped_image)
                assert mapped_sha == evidence["binaries"][key]["sha256"]
                opposite = "accepted" if key == "new" else "new"
                temporary = output/(key+"-controller-replacement.tmp")
                shutil.copy2(binaries[opposite], temporary)
                os.replace(temporary, controller_binary)
                assert digest(mapped_image) == mapped_sha
                assert digest(controller_binary) != mapped_sha
                evidence.setdefault("launchIdentity", []).append({"binary": key, "pid": process.pid, "mappedExeSha256": mapped_sha, "replacedPathSha256": digest(controller_binary), "mappedImageSurvivesPathReplacement": True})
                for token in ("Bearer wrong", "Basic stage5-local-secret"):
                    status, body = request(port, token)
                    assert status == 401 and b"capabilities" not in body
                status, body = request(port, "Bearer stage5-local-secret")
                assert status == 200
                assert report(body)[0] == reports[key]
                (output/(key+"-rest.json")).write_bytes(body)
                evidence["rest"].append({"binary": key, "command": command, "missingSecret": 401, "wrongSecret": 401, "wrongScheme": 401, "authorized": 200, "equalsSelectedExecutableCLI": True})
                if key == "new":
                    # Exercise actual ParseRawConfig -> ApplyConfig -> loadProvider
                    # and synchronous old graph retirement in the executable.
                    condition = threading.Condition()
                    counts = {"started": 0, "peerClosed": 0}
                    class HeldProbe(http.server.BaseHTTPRequestHandler):
                        def do_GET(self):
                            with condition:
                                counts["started"] += 1
                                condition.notify_all()
                            try:
                                self.send_response(503)
                                self.send_header("Content-Length", "100")
                                self.end_headers()
                                self.wfile.flush()
                                self.connection.settimeout(5)
                                closed = self.connection.recv(1) == b""
                            except TimeoutError:
                                closed = False
                            except (ConnectionError, OSError):
                                closed = True
                            if closed:
                                with condition:
                                    counts["peerClosed"] += 1
                                    condition.notify_all()
                        def log_message(self, *_):
                            pass
                    held = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HeldProbe)
                    held.daemon_threads = False
                    thread = threading.Thread(target=held.serve_forever, kwargs={"poll_interval": 0.02})
                    thread.start()
                    try:
                        endpoint = "http://127.0.0.1:"+str(held.server_address[1])+"/held"
                        live_profile = minimal+requirement+burst.replace("http://127.0.0.1:1/check", endpoint).replace("timeout: 1s", "timeout: 45s")
                        suffix = f"external-controller: 127.0.0.1:{port}\nsecret: stage5-local-secret\n"
                        status, body = request(port, "Bearer stage5-local-secret", "PUT", json.dumps({"payload": live_profile+suffix}))
                        assert status == 204, (status, body)
                        with condition:
                            assert condition.wait_for(lambda: counts["started"] >= 1, timeout=3), "actual ApplyConfig did not start observer HTTP"
                            assert counts["peerClosed"] == 0, "probe did not wait for GET body"
                        status, body = request(port, "Bearer stage5-local-secret", "PUT", json.dumps({"payload": minimal+suffix}))
                        assert status == 204, (status, body)
                        with condition:
                            assert condition.wait_for(lambda: counts["peerClosed"] == counts["started"], timeout=3), "reload retained inflight observation"
                        assert request(port, "Bearer stage5-local-secret")[0] == 200
                    finally:
                        held.shutdown()
                        held.server_close()
                        thread.join(timeout=2)
                        assert not thread.is_alive()
                    assert counts["started"] >= 1 and counts["peerClosed"] == counts["started"]
                    evidence["actualObserverReload"] = dict(counts, admitted=204, removed=204, allEndpointThreadsJoined=True)

            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                try:
                    code = process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise AssertionError((key, "owned controller failed to stop after SIGTERM"))
                assert code == 0, (key, "shutdown", code)
        with socket.socket() as sock:
            assert sock.connect_ex(("127.0.0.1", port)) != 0
    evidence.update(result="PASS", allOwnedProcessesExited=True, sameVersion=VERSION)
    (output/"result.json").write_text(json.dumps(evidence, indent=2)+"\n")
    print(json.dumps({"result": "PASS", "matrixRows": len(evidence["matrix"]), "replacement": [row["admitted"] for row in evidence["preflight"]], "authenticatedControllers": len(evidence["rest"]), "allOwnedProcessesExited": True}))


if __name__ == "__main__":
    main()
