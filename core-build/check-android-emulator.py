#!/usr/bin/env python3
"""Owned standalone core checks. Each API is a separate outer-flock phase."""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import time
import uuid

spec = importlib.util.spec_from_file_location('core_check', Path(__file__).with_name('check-android-core.py'))
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)
SDK = Path('/home/misha/Android/Sdk')


def owns_listening_ports(pid, ports):
    """Match socket inodes held by this owned process, never enumerate other PIDs."""
    sockets = set()
    for descriptor in Path(f'/proc/{pid}/fd').iterdir():
        try:
            link = os.readlink(descriptor)
        except FileNotFoundError:
            continue
        if link.startswith('socket:['):
            sockets.add(link[8:-1])
    found = set()
    for table in ['tcp', 'tcp6']:
        for row in Path(f'/proc/{pid}/net/{table}').read_text().splitlines()[1:]:
            fields = row.split()
            if fields[3] == '0A' and fields[9] in sockets:
                found.add(int(fields[1].rsplit(':', 1)[1], 16))
    return set(ports) <= found


def phone_service_present(service_list):
    """Detect the exact Android telephony binder service, not similar names."""
    for line in service_list.splitlines():
        head = line.split(':', 1)[0].strip()
        head = re.sub(r'^(?:\[\d+\]\s*|\d+\s+)', '', head)
        if head == 'phone':
            return True
    return False


class OwnedAVD:
    def __init__(self, work, api):
        self.work, self.api = work, api
        self.phase = work / f'android-api{api}'
        self.phase.mkdir()
        self.token = uuid.uuid4().hex
        self.name = f'mihomet_core8_{api}_{self.token[:8]}'
        self.port = 5590 if api == 26 else 5592
        self.serial = f'emulator-{self.port}'
        self.avds = self.phase / 'avds'
        self.avds.mkdir()
        self.avd = self.avds / (self.name + '.avd')
        self.guest = '/data/local/tmp/mihomet-core8-' + self.token
        self.env = dict(os.environ, ANDROID_AVD_HOME=str(self.avds),
                        ANDROID_USER_HOME=str(self.phase / 'android-user'),
                        ANDROID_EMULATOR_HOME=str(self.phase / 'emulator-home'),
                        ANDROID_HOME=str(SDK), ANDROID_SDK_ROOT=str(SDK),
                        JAVA_HOME='/home/misha/.jdks/jdk-21')
        self.process = None
        self.start_ticks = None
        self.calls = []

    def guarded(self, require_ports=True):
        assert self.process is not None and self.process.poll() is None, 'Owned emulator is not live'
        stat = Path(f'/proc/{self.process.pid}/stat').read_text().rsplit(') ', 1)[1].split()
        assert stat[19] == self.start_ticks, 'Emulator PID identity changed'
        actual = Path(f'/proc/{self.process.pid}/exe').resolve()
        assert actual.is_relative_to(SDK / 'emulator'), actual
        owner = json.loads((self.phase / 'owner.json').read_text())
        assert owner['pid'] == self.process.pid and owner['token'] == self.token
        assert owner['avdDirectory'] == str(self.avd) and owner['serial'] == self.serial
        assert owner['startTicks'] == self.start_ticks
        if require_ports:
            assert owns_listening_ports(self.process.pid, [self.port, self.port + 1]), 'Owned PID does not hold both console/ADB ports'
        return owner

    def adb(self, *args, timeout=15, allow_failure=False):
        owner = self.guarded()  # Required before every operation, including shutdown.
        argv = [str(SDK / 'platform-tools/adb'), '-s', self.serial, *args]
        start = time.monotonic()
        try:
            result = subprocess.run(argv, env=self.env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=timeout)
            row = {'argv': argv, 'exitCode': result.returncode,
                   'stdout': result.stdout.decode(errors='replace'),
                   'stderr': result.stderr.decode(errors='replace')}
        except subprocess.TimeoutExpired as error:
            row = {'argv': argv, 'exitCode': 124,
                   'stdout': (error.stdout or b'').decode(errors='replace'),
                   'stderr': (error.stderr or b'').decode(errors='replace')}
        row.update(elapsedSeconds=time.monotonic() - start,
                   ownedPID=owner['pid'], ownedStartTicks=self.start_ticks,
                   explicitSerial=self.serial)
        self.calls.append(row)
        checks.save(self.phase / 'adb-operations.json', self.calls)
        if not allow_failure:
            assert row['exitCode'] == 0, row
        return row

    def launch(self):
        # No lookup or mutation of another emulator. Refuse occupied console/ADB ports.
        for port in [self.port, self.port + 1]:
            with socket.socket() as s:
                s.bind(('127.0.0.1', port))
        avdmanager = SDK / 'cmdline-tools/latest/bin/avdmanager'
        argv = [str(avdmanager), 'create', 'avd', '--name', self.name,
                '--package', f'system-images;android-{self.api};google_apis;x86_64',
                '--path', str(self.avd)]
        result = subprocess.run(argv, input=b'no\n', env=self.env, capture_output=True, timeout=60)
        checks.save(self.phase / 'create-avd.json', {'argv': argv, 'exitCode': result.returncode,
                                                    'stdout': result.stdout.decode(), 'stderr': result.stderr.decode()})
        assert result.returncode == 0
        config = self.avd / 'config.ini'
        with config.open('a') as target:
            target.write('\nhw.cpu.ncore=2\nhw.ramSize=1536\ndisk.dataPartition.size=2G\n')
        argv = [str(SDK / 'emulator/emulator'), '-avd', self.name, '-port', str(self.port),
                '-no-window', '-noaudio', '-no-snapshot', '-wipe-data', '-no-boot-anim',
                '-camera-back', 'none', '-camera-front', 'none', '-gpu', 'swiftshader_indirect',
                '-cores', '2', '-memory', '1536', '-no-metrics']
        self.log = (self.phase / 'emulator.log').open('wb')
        cpus = sorted(os.sched_getaffinity(0))[:2]
        self.process = subprocess.Popen(argv, env=self.env, stdout=self.log, stderr=subprocess.STDOUT,
                                        start_new_session=True,
                                        preexec_fn=lambda: os.sched_setaffinity(0, cpus))
        self.start_ticks = Path(f'/proc/{self.process.pid}/stat').read_text().rsplit(') ', 1)[1].split()[19]
        checks.save(self.phase / 'owner.json', {'token': self.token, 'pid': self.process.pid,
                    'startTicks': self.start_ticks, 'avdDirectory': str(self.avd),
                    'serial': self.serial, 'guestDirectory': self.guest, 'argv': argv, 'cpus': cpus, 'ramMiB': 1536,
                    'sdkEmulatorSha256': checks.digest(SDK / 'emulator/emulator'),
                    'adbSha256': checks.digest(SDK / 'platform-tools/adb')})
        ports_deadline = time.monotonic() + 20
        while time.monotonic() < ports_deadline:
            assert self.process.poll() is None, 'Emulator exited before owning its ports'
            if owns_listening_ports(self.process.pid, [self.port, self.port + 1]):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError('Owned emulator did not bind its console/ADB ports')
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            result = self.adb('shell', 'getprop sys.boot_completed', timeout=5, allow_failure=True)
            if result['exitCode'] == 0 and result['stdout'].strip() == '1':
                break
            time.sleep(2)
        else:
            raise RuntimeError('Owned emulator did not boot within 180 seconds')
        actual_name = self.adb('emu', 'avd', 'name')['stdout'].splitlines()[0]
        assert actual_name == self.name, (actual_name, self.name)
        assert self.adb('shell', 'getprop ro.build.version.sdk')['stdout'].strip() == str(self.api)
        assert self.adb('shell', 'getprop ro.product.cpu.abi')['stdout'].strip() == 'x86_64'
        assert 'uid=2000' in self.adb('shell', 'id')['stdout'], 'Never root the owned AVD'
        print('Booted verified owned', self.serial, self.name, flush=True)

    def run_probe(self):
        if self.api == 35:
            wifi = self.adb('shell', 'svc wifi disable')
            services = self.adb('shell', 'service list')['stdout']
            has_phone = phone_service_present(services)
            data_disable = self.adb('shell', 'svc data disable') if has_phone else None
            wifi_state = self.adb('shell', 'settings get global wifi_on')['stdout'].strip()
            assert wifi_state == '0', ('Wi-Fi remained enabled after disable', wifi_state)
            checks.save(self.phase / 'network-isolation.json', {
                'api': self.api,
                'wifiDisabled': wifi['exitCode'] == 0 and wifi_state == '0',
                'wifiStateReadback': wifi_state,
                'phoneServicePresent': has_phone,
                'cellularDataControl': 'disabled' if data_disable else 'unavailable-no-phone-service',
                'cellularDisableOperation': data_disable,
                'serviceListSha256': hashlib.sha256(services.encode()).hexdigest(),
                'allConfiguredProbeAndProxyEndpointsUseOwnedLoopbackFixtures': True,
            })
        else:
            self.adb('shell', 'svc wifi disable; svc data disable')
        self.adb('shell', 'dumpsys connectivity')
        self.adb('shell', 'pm list packages -3')
        self.adb('shell', 'dumpsys activity services')
        self.adb('shell', 'dumpsys account')
        self.adb('shell', 'cat /proc/sys/kernel/random/boot_id; date -u; getprop ro.build.fingerprint')
        self.adb('shell', f'test ! -e {self.guest} && mkdir -m 700 {self.guest} && '
                 f'printf %s {self.token} > {self.guest}/owner')
        new_artifact = self.work / 'build-x86_64/libmihomo-x86_64.so'
        new_meta = json.loads((self.work / 'build-x86_64/artifact.json').read_text())
        legacy_artifact = self.work / 'legacy-control-x86_64/libmihomo-legacy-x86_64.so'
        legacy_meta = json.loads((self.work / 'legacy-control-x86_64/artifact.json').read_text())
        probe = self.work / 'build-probe/android-core-probe'
        artifact = new_artifact
        assert checks.digest(new_artifact) == new_meta['sha256']
        assert checks.digest(legacy_artifact) == legacy_meta['sha256']
        assert new_meta['version'] == legacy_meta['version']
        assert new_meta['sha256'] != legacy_meta['sha256']
        self.adb('push', str(new_artifact), self.guest + '/core', timeout=40)
        self.adb('push', str(new_artifact), self.guest + '/new-core', timeout=40)
        self.adb('push', str(legacy_artifact), self.guest + '/legacy-core', timeout=40)
        self.adb('push', str(probe), self.guest + '/probe', timeout=40)
        self.adb('shell', f'test "$(cat {self.guest}/owner)" = {self.token} && '
                 f'chmod 700 {self.guest}/core {self.guest}/new-core {self.guest}/legacy-core {self.guest}/probe && mkdir {self.guest}/evidence')
        version = json.loads((self.work / 'input.json').read_text())['localCandidateVersion']
        script = (f'set -eu; test "$(cat {self.guest}/owner)" = {self.token}; '
                  'unset SSL_CERT_FILE SSL_CERT_DIR; '
                  f'export HOME={self.guest}; '
                  f'timeout 600s {self.guest}/probe -selected {self.guest}/core '
                  f'-new-image {self.guest}/new-core -new-sha256 {new_meta["sha256"]} '
                  f'-legacy-image {self.guest}/legacy-core -legacy-sha256 {legacy_meta["sha256"]} '
                  f'-version {shlex.quote(version)} -work {self.guest}/evidence')
        result = self.adb('shell', script, timeout=615, allow_failure=True)
        # Discovery has already exited. Restore only the owned unreadable test
        # input so adb pull can export the complete raw evidence afterwards.
        unreadable = self.guest + '/evidence/unread-profile.yaml'
        self.adb('shell', f'set -e; test "$(cat {self.guest}/owner)" = {self.token}; '
                 f'if test -f {unreadable}; then chmod 600 {unreadable}; fi')
        self.adb('pull', self.guest + '/evidence', str(self.phase / 'guest-evidence'), timeout=40)
        evidence = json.loads((self.phase / 'guest-evidence/result.json').read_text())
        assert result['exitCode'] == 0 and evidence['exitCode'] == 0, evidence
        assert evidence['coreSha256'] == checks.digest(artifact)
        self.adb('shell', 'pm list packages -3')
        self.adb('shell', 'dumpsys activity services')
        self.adb('shell', 'dumpsys account')
        checks.save(self.phase / 'standalone-result.json', {'result': 'PASS', 'serial': self.serial,
                    'api': self.api, 'binarySha256': checks.digest(artifact),
                    'probeSha256': checks.digest(probe), 'actualProbeResult': evidence,
                    'appInstalled': False, 'standaloneOnly': True})

    def shutdown(self):
        if self.process is None:
            return
        normal = False
        if self.process.poll() is None:
            try:
                result = self.adb('emu', 'kill', timeout=10)
                self.process.wait(timeout=25)
                normal = result['exitCode'] == 0
            except (AssertionError, subprocess.TimeoutExpired):
                self.guarded(require_ports=False)
                os.killpg(self.process.pid, signal.SIGTERM)
                try:
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.guarded(require_ports=False)
                    os.killpg(self.process.pid, signal.SIGKILL)
                    self.process.wait(timeout=10)
        self.log.close()
        checks.save(self.phase / 'teardown.json', {'ownedPID': self.process.pid,
                    'normalEmulatorConsoleShutdown': normal, 'exitCode': self.process.returncode,
                    'reaped': self.process.poll() is not None,
                    'processStartTicks': self.start_ticks})
        assert normal, 'An abnormal emulator exit is retained as failure, not qualification'


def build_probe(work, ndk):
    folder = checks.REPO / 'core-build/android-probe'
    target = work / 'probe-source'
    target.mkdir()
    for p in folder.glob('*.go'):
        (target / p.name).write_bytes(p.read_bytes())
    extra = ['-v', f'{ndk.resolve()}:/ndk:ro', '-e', 'CGO_ENABLED=1',
             '-e', 'GOOS=android', '-e', 'GOARCH=amd64',
             '-e', 'CC=/ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/x86_64-linux-android26-clang']
    script = '''go version >&2
       cd /work/probe-source
       GOOS=linux GOARCH=amd64 CGO_ENABLED=0 GO111MODULE=off go test -p 2 -count=1 -timeout=30s -v .
       GOOS=linux GOARCH=amd64 CGO_ENABLED=1 CC=gcc GO111MODULE=off go test -race -p 2 -count=1 -timeout=30s -v .
       go build -mod=readonly -p 2 -trimpath -buildvcs=false -ldflags '-w -s -buildid=' \\
         -o /work/build-probe/android-core-probe /work/probe-source/main.go
       go version -m /work/build-probe/android-core-probe > /work/build-probe/go-build-info.txt'''
    code = checks.container(work, 'build-probe', script, extra=extra)
    if code:
        raise SystemExit(code)
    checks.save(work / 'build-probe/provenance.json', {'sourceFiles': checks.source_files(target),
                'sha256': checks.digest(work / 'build-probe/android-core-probe'), 'api': 26,
                'purpose': 'Loopback fixture/client, actual candidate remains separate executable'})


def validate_probe_inputs(work):
    """Fail before creating an AVD unless all exact executable inputs are present."""
    data = json.loads((work / 'input.json').read_text())
    candidate_dir = work / 'build-x86_64'
    legacy_dir = work / 'legacy-control-x86_64'
    probe_dir = work / 'build-probe'
    candidate = json.loads((candidate_dir / 'artifact.json').read_text())
    legacy = json.loads((legacy_dir / 'artifact.json').read_text())
    probe = json.loads((probe_dir / 'provenance.json').read_text())
    assert checks.digest(candidate_dir / 'libmihomo-x86_64.so') == candidate['sha256']
    assert candidate['sha256'] != legacy['sha256']
    assert candidate['version'] == legacy['version'] == data['localCandidateVersion']
    assert candidate['patchSha256'] == data['patchSha256']
    assert candidate['sourceFilesSha256'] == data['sourceFilesSha256']
    assert legacy['sourcePatchSha256'] == data['acceptedPrefixSha256']
    assert legacy['legacySourceFilesSha256'] == data['legacyControlSourceFilesSha256']
    assert checks.digest(legacy_dir / 'libmihomo-legacy-x86_64.so') == legacy['sha256']
    assert checks.digest(probe_dir / 'android-core-probe') == probe['sha256']
    assert probe['sourceFiles'] == checks.source_files(probe_dir.parent / 'probe-source')
    assert probe['sourceFiles'] == checks.source_files(checks.REPO / 'core-build/android-probe')
    return {'candidateSha256': candidate['sha256'], 'legacyControlSha256': legacy['sha256'],
            'probeSha256': probe['sha256'], 'sameVersion': candidate['version'],
            'probeSourcesExact': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['build-probe', 'api26', 'api35'])
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--ndk', type=Path, default=Path('/home/misha/Android/ndk/android-ndk-r29'))
    args = parser.parse_args()
    checks.check_inputs(args.work)
    if args.phase == 'build-probe':
        build_probe(args.work, args.ndk)
    else:
        prerequisite = validate_probe_inputs(args.work)
        checks.save(args.work / f'{args.phase}-input-validation.json', prerequisite)
        avd = OwnedAVD(args.work, int(args.phase[3:]))
        try:
            avd.launch()
            avd.run_probe()
        finally:
            avd.shutdown()
    checks.check_inputs(args.work)
