#!/usr/bin/env python3
"""Test UID rules on a disposable x86_64 AVD. No physical-device path."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from build_fixture import BASE, HERE, SDK, sha

sys.path.insert(0, str(HERE.parent / 'stage9-arm-fixture' / 'tools'))
from run_owned_x86_avd import available_port, owns_ports, require_owner, start_ticks, wait_boot


class Guest:
    def __init__(self, out, serial, records):
        self.out, self.serial, self.records = out, serial, records

    def start(self, *args):
        owner = require_owner(self.serial)
        argv = [str(SDK / 'platform-tools/adb'), '-s', self.serial, *map(str, args)]
        row = {**owner, 'argv': argv}
        self.records.append(row)
        return row, subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    @staticmethod
    def finish(handle, timeout, check=True):
        row, child = handle
        try:
            log = child.communicate(timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            child.kill()
            row.update(timedOut=True, stdout=child.communicate()[0])
            raise
        row.update(exitCode=child.returncode, stdout=log)
        if check and child.returncode:
            raise RuntimeError(row)
        return log.strip()

    def run(self, *args, timeout=15, check=True):
        return self.finish(self.start(*args), timeout, check)

    def verify_flow(self, log, caller, networks):
        for proto in networks:
            for inbound in ('Tun', 'TProxy', 'Redir'):
                assert f'{inbound} {proto} chose second UID rule without process name' in log, log
        assert f'caller uid={caller}\n' in log and '--- PASS: TestAndroidUIDNativeFlow ' in log, log
        assert 'SKIP' not in log and 'FAIL' not in log, log

    @staticmethod
    def instrument(role, extras=()):
        return ['shell', 'am', 'instrument', '-w', *extras, f'{BASE}.{role}/{BASE}.FlowCheck']

    def test(self, apks, hashes, receipt):
        pkgs = [BASE + '.' + role for role in ('owner', 'caller')]
        owner, caller = pkgs
        uids = []
        for package in pkgs:
            apk = apks / (package.rsplit('.', 1)[1] + '.apk')
            assert 'Success' in self.run('install', '-t', apk, timeout=60)
            uids.append(int(self.run('shell', 'run-as', package, 'id', '-u')))
        assert min(uids) >= 10000 and uids[0] != uids[1]
        receipt['uids'] = uids
        running = self.start(*self.instrument('owner'))
        try:
            until = time.monotonic() + 20
            while time.monotonic() < until:
                row = self.run('shell', 'run-as', owner, 'cat', 'files/ready', check=False)
                if re.fullmatch(r'\d+( \d+){4}', row):
                    break
                if running[1].poll() is not None:
                    raise RuntimeError('socket owner exited early')
                time.sleep(0.3)
            else:
                raise RuntimeError('owner never published live sockets')
            uid, *ports = map(int, row.split())
            assert uid == uids[0] and all(0 < port < 65535 for port in ports)
            extra = ['-e', 'uid', str(uid)]
            for key, value in zip(('tcpLOCAL', 'tcpREMOTE', 'udpLOCAL', 'udpREMOTE'), ports):
                extra.extend(['-e', key, str(value)])
            log = self.run(*self.instrument('caller', extra), timeout=70)
            (self.out / 'app.log').write_text(log + '\n')
            assert 'INSTRUMENTATION_CODE: -1' in log and 'status=PASS' in log, log
            assert '--- PASS: TestAndroidUIDRouting ' in log, log
            self.verify_flow(log, uids[1], ['tcp', 'udp'])
            receipt['app'] = 'PASS'
            # Only the test executable is run as UID 0 on this owned userdebug image.
            # Never change the device-wide daemon or SELinux policy.
            location = self.run('shell', 'pm', 'path', caller)
            assert re.fullmatch(r'package:/data/app/[a-zA-Z0-9_=.\-/]+/base.apk', location), location
            native = location[len('package:'):-len('base.apk')] + 'lib/x86_64/libuidtest.so'
            assert self.run('shell', 'su', '0', 'sha256sum', native).split()[0] == hashes['test']
            # API 26 toybox env treats an APK path containing '=' as a further assignment.
            # Pass it as a positional argument to sh, keeping the installed ELF unchanged.
            for network, src, dst in [('tcp', *ports[:2]), ('udp', *ports[2:])]:
                log = self.run('shell', 'su', '0', 'env', 'GOMAXPROCS=2', f'MIHOMET_TEST_UID_NETWORK={network}',
                               f'MIHOMET_TEST_UID_LOCAL=127.0.0.1:{src}', f'MIHOMET_TEST_UID_REMOTE=127.0.0.1:{dst}',
                               f'MIHOMET_TEST_UID_OWNER={uid}', '/system/bin/sh', '-c', "'exec \"$@\"'", 'uidcheck',
                               native, '-test.v', '-test.timeout=10s',
                               '-test.run=^TestAndroidUIDNativeFlow$', timeout=15)
                (self.out / ('root-' + network + '.log')).write_text(log + '\n')
                self.verify_flow(log, 0, [network])
            receipt['root'] = 'PASS'
        finally:
            try:
                self.run('shell', 'run-as', owner, 'touch', 'files/finish')
            finally:
                owner_log = self.finish(running, 10)
        assert 'INSTRUMENTATION_CODE: -1' in owner_log and 'status=PASS' in owner_log, owner_log
        for package in pkgs:
            assert 'Success' in self.run('uninstall', package, timeout=30)
        receipt['ownerAndCleanup'] = 'PASS'


def exercise(api, image, apks, out):
    assert __debug__ and (image / 'system.img').is_file()
    props = (image / 'source.properties').read_text().splitlines()
    assert f'AndroidVersion.ApiLevel={api}' in props and 'SystemImage.Abi=x86_64' in props
    hashes = json.loads((apks / 'build.json').read_text())['inputs']
    assert hashes['source'] == sha(HERE / 'FlowCheck.java')
    assert hashes['builder'] == sha(HERE / 'build_fixture.py')
    for role in ('owner', 'caller'):
        assert sha(apks / (role + '.apk')) == hashes[role]
    out.mkdir(parents=True, exist_ok=False)
    port = available_port()
    serial = f'emulator-{port}'
    name = f'uidcheck_{api}_{os.getpid()}'
    receipt = dict(status='FAIL', api=api, serial=serial, builds=hashes, image=str(image),
                   imageProperties=props, runner=sha(Path(__file__)), commands=[])
    guest = Guest(out, serial, receipt['commands'])
    try:
        with tempfile.TemporaryDirectory(dir=out, prefix='fresh-') as tmp:
            avd = Path(tmp) / (name + '.avd')
            avd.mkdir()
            (Path(tmp) / (name + '.ini')).write_text(f'path={avd}\ntarget=android-{api}\n')
            config = (f'AvdId={name}\nimage.sysdir.1={image}/\nabi.type=x86_64\nhw.cpu.arch=x86_64\n'
                      'hw.lcd.width=480\nhw.lcd.height=800\nhw.lcd.density=240\nhw.ramSize=1536\n'
                      'hw.cpu.ncore=2\nhw.gpu.enabled=yes\nhw.gpu.mode=swiftshader_indirect\n'
                      'hw.sdCard=no\ndisk.dataPartition.size=2048M\nhw.keyboard=yes\nvm.heapSize=192M\n')
            (avd / 'config.ini').write_text(config)
            (out / 'avd.ini').write_text(config)
            env = dict(os.environ, ANDROID_AVD_HOME=tmp, ANDROID_HOME=str(SDK), ANDROID_SDK_ROOT=str(SDK))
            cmd = [str(SDK / 'emulator/emulator'), '-avd', name, '-port', str(port), '-sysdir', str(image),
                   '-no-window', '-no-audio', '-no-boot-anim', '-no-snapshot', '-wipe-data', '-no-metrics',
                   '-gpu', 'swiftshader_indirect', '-feature', '-Vulkan', '-cores', '2', '-memory', '1536',
                   '-camera-back', 'none', '-camera-front', 'none']
            receipt['emulator'] = cmd
            with (out / 'emulator.log').open('wb') as log:
                emu = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
            try:
                owner = dict(serial=serial, pid=emu.pid, startTicks=start_ticks(emu.pid), port=port, name=name)
                (out / 'owner.json').write_text(json.dumps(owner, indent=2))
                os.environ['STAGE9_AVD_OWNER'] = str(out / 'owner.json')
                until = time.monotonic() + 40
                while not owns_ports(emu.pid, port):
                    if emu.poll() is not None or time.monotonic() > until:
                        raise RuntimeError('emulator failed to bind both ports')
                    time.sleep(0.25)
                wait_boot(serial, emu, 240, receipt['commands'])
                assert guest.run('shell', 'getprop', 'ro.build.version.sdk') == str(api)
                assert guest.run('shell', 'getprop', 'ro.product.cpu.abi') == 'x86_64'
                assert guest.run('shell', 'getprop', 'ro.kernel.qemu') == '1'
                assert guest.run('shell', 'getprop', 'ro.build.type') == 'userdebug'
                assert guest.run('emu', 'avd', 'name').splitlines()[0] == name
                assert guest.run('shell', 'getenforce') == 'Enforcing'
                guest.test(apks, hashes, receipt)
            finally:
                try:
                    if emu.poll() is None:
                        receipt['shutdown'] = guest.run('emu', 'kill')
                finally:
                    try:
                        emu.wait(30)
                    except subprocess.TimeoutExpired:
                        emu.terminate()
                        try:
                            emu.wait(10)
                        except subprocess.TimeoutExpired:
                            emu.kill()
                            emu.wait(10)
                        raise
                    finally:
                        receipt['emulatorExit'] = emu.returncode
            assert emu.returncode == 0 and 'shutdown' in receipt
        receipt['status'] = 'PASS'
    finally:
        (out / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
        print(receipt['status'], api, receipt.get('uids'), receipt.get('emulatorExit'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('api', type=int, choices=[26, 28])
    parser.add_argument('image', type=Path)
    parser.add_argument('apks', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    exercise(args.api, args.image.resolve(), args.apks.resolve(), args.out.resolve())
