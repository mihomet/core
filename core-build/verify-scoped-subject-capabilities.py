#!/usr/bin/env python3
"""Execute held selected images, strict admissions and authenticated version reports.
Run under a caller-owned build-resources.lock. Uses controlled loopback only.
"""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import socket
import subprocess
import time

BASE = runpy.run_path(str(Path(__file__).with_name('verify-xray-observer-capabilities.py')))
report, digest, digest_fd, request = (BASE[key] for key in ('report', 'digest', 'digest_fd', 'request'))
SCOPED = 'mihomet.least-load.scoped-subjects'
FINITE = 'mihomet.least-load.xray-observatory-finite'
VERSION = BASE['VERSION']


def main():
    parser = argparse.ArgumentParser()
    for name in ('new', 'accepted', 'stock', 'fixtures', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    bins = {key: getattr(args, key).resolve() for key in ('stock', 'accepted', 'new')}
    env = {k: v for k, v in os.environ.items() if not k.startswith('CLASH_')}
    env.update(GOMAXPROCS='2', GOMEMLIMIT='2GiB')
    result = {'binaries': {}, 'admissions': [], 'selected': [], 'controllers': [],
              'scriptSha256': digest(Path(__file__)), 'baseHelperSha256': digest(Path(__file__).with_name('verify-xray-observer-capabilities.py'))}
    cli = {}
    for key, binary in bins.items():
        result['binaries'][key] = {'sha256': digest(binary), 'bytes': binary.stat().st_size}
        version = subprocess.run([str(binary), '-v'], capture_output=True, env=env, timeout=5)
        assert version.returncode == 0 and VERSION.encode() in version.stdout
        (out/(key+'-version.log')).write_bytes(version.stdout+version.stderr)
        probe = subprocess.run([str(binary), '-capabilities'], capture_output=True, env=env, timeout=5)
        (out/(key+'-cli.stdout')).write_bytes(probe.stdout)
        (out/(key+'-cli.stderr')).write_bytes(probe.stderr)
        if key != 'stock':
            assert probe.returncode == 0 and not probe.stderr
            value, caps = report(probe.stdout)
            assert caps.get(FINITE) == 1 and (caps.get(SCOPED) == 1) == (key == 'new')
            assert len(caps) == (4 if key == 'new' else 3)
            cli[key] = value
        else:
            assert probe.returncode != 0
    minimal = {'profile': {'store-selected': False, 'store-fake-ip': False}, 'dns': {'enable': False}, 'rules': ['MATCH,DIRECT']}
    requirement = {'required-capabilities': [{'id': SCOPED, 'revision': 1}]}
    cases = [('legacy', minimal, {'new', 'accepted', 'stock'}),
             ('scoped-only-requirement', dict(minimal, **requirement), {'new', 'stock'}),
             ('finite-only-requirement', dict(minimal, **{'required-capabilities': [{'id': FINITE, 'revision': 1}]}), {'new', 'accepted', 'stock'}),
             ('future-scoped-revision', dict(minimal, **{'required-capabilities': [{'id': SCOPED, 'revision': 2}]}), {'stock'})]
    fixtures = json.loads((args.fixtures/'manifest.json').read_text())
    for row in fixtures['cases']:
        source = json.loads((args.fixtures/row['output']).read_text())
        expected = json.loads((args.fixtures/row['expected']).read_text())
        cases.append((row['case'], source, {'new'} if expected['coreAdmission'] else set()))
    scoped = json.loads((args.fixtures/'arbitrary-original-and-remarks.output.yaml').read_text())
    no_marker = dict(scoped)
    no_marker.pop('required-capabilities')
    cases.append(('mapping-requires-explicit-optin', no_marker, set()))
    missing_scoped = json.loads(json.dumps(scoped))
    missing_scoped['required-capabilities'] = [{'id': FINITE, 'revision': 1}]
    cases.append(('mapping-missing-scoped-capability', missing_scoped, set()))
    missing_finite = json.loads(json.dumps(scoped))
    missing_finite['required-capabilities'] = [{'id': SCOPED, 'revision': 1}]
    cases.append(('mapping-missing-finite-capability', missing_finite, set()))
    old_semantics = json.loads(json.dumps(scoped))
    old_semantics['required-capabilities'] = [{'id': FINITE, 'revision': 1}]
    del old_semantics['xray-observatories']['named']['subject-map']
    cases.append(('finite-revision1-keeps-name-semantics', old_semantics, {'accepted', 'new'}))
    for key, binary in bins.items():
        for name, source, expected in cases:
            home = out/(key+'-'+name+'-home')
            home.mkdir()
            profile = out/(key+'-'+name+'.yaml')
            profile.write_text(json.dumps(source, ensure_ascii=False, indent=2)+'\n')
            command = [str(binary), '-t', '-d', str(home), '-f', str(profile)]
            checked = subprocess.run(command, capture_output=True, env=env, timeout=10)
            log = checked.stdout+checked.stderr
            (out/(key+'-'+name+'.log')).write_bytes(log)
            assert (checked.returncode == 0) == (key in expected), (key, name, checked.returncode, log)
            if key == 'accepted' and name in ('scoped-only-requirement', 'future-scoped-revision'):
                assert b'required-capabilities' in log
            result['admissions'].append({'binary': key, 'case': name, 'command': command, 'exitCode': checked.returncode, 'admitted': checked.returncode == 0})
    selected = out/'selected-core'
    for label, sequence in (('old-new-old', ('accepted', 'new', 'accepted')), ('new-old-new', ('new', 'accepted', 'new'))):
        for index, key in enumerate(sequence):
            temp = out/'replacement.tmp'
            shutil.copy2(bins[key], temp)
            os.replace(temp, selected)
            descriptor = os.open(selected, os.O_RDONLY | os.O_CLOEXEC)
            try:
                opened_sha = digest_fd(descriptor)
                fingerprint = os.fstat(descriptor)
                probe = subprocess.run([f'/proc/self/fd/{descriptor}', '-capabilities'], pass_fds=(descriptor,), capture_output=True, env=env, timeout=5)
                assert probe.returncode == 0
                _, caps = report(probe.stdout)
                admitted = caps.get(SCOPED) == 1 and caps.get(FINITE) == 1
                assert admitted == (key == 'new')
                (out/f'{label}-{index}-capabilities.json').write_bytes(probe.stdout)
                # Admission executes the SAME held image; a path string/version cache is insufficient.
                profile = out/'new-arbitrary-original-and-remarks.yaml'
                command = [f'/proc/self/fd/{descriptor}', '-t', '-d', str(out/'selected-home'), '-f', str(profile)]
                checked = subprocess.run(command, pass_fds=(descriptor,), capture_output=True, env=env, timeout=10)
                (out/f'{label}-{index}-admission.log').write_bytes(checked.stdout+checked.stderr)
                assert (checked.returncode == 0) == admitted
                result['selected'].append({'sequence': label, 'step': index, 'source': key, 'path': str(selected), 'version': VERSION, 'device': fingerprint.st_dev, 'inode': fingerprint.st_ino, 'openedSha256': opened_sha, 'admitted': admitted, 'cliCommand': [f'/proc/self/fd/{descriptor}', '-capabilities'], 'parserCommand': command, 'exitCode': checked.returncode})
            finally:
                os.close(descriptor)
    # Replace the path after open; the pinned FD still executes the captured image.
    descriptor = os.open(selected, os.O_RDONLY | os.O_CLOEXEC)
    try:
        assert digest_fd(descriptor) == result['binaries']['new']['sha256']
        shutil.copy2(bins['accepted'], out/'replacement.tmp')
        os.replace(out/'replacement.tmp', selected)
        held = subprocess.run([f'/proc/self/fd/{descriptor}', '-capabilities'], pass_fds=(descriptor,), capture_output=True, env=env, timeout=5)
        path = subprocess.run([str(selected), '-capabilities'], capture_output=True, env=env, timeout=5)
        assert held.returncode == path.returncode == 0
        assert report(held.stdout)[1].get(SCOPED) == 1 and SCOPED not in report(path.stdout)[1]
        (out/'held-after-replacement.json').write_bytes(held.stdout)
        (out/'path-after-replacement.json').write_bytes(path.stdout)
        result['fdReplacement'] = {'heldSha256': digest_fd(descriptor), 'pathSha256': digest(selected), 'heldAdmits': True, 'pathAdmits': False}
    finally:
        os.close(descriptor)
    for key in ('accepted', 'new'):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        home = out/(key+'-controller-home')
        home.mkdir()
        config = dict(minimal, **{'external-controller': f'127.0.0.1:{port}', 'secret': 'stage7-loopback-secret'})
        profile = out/(key+'-controller.yaml')
        profile.write_text(json.dumps(config)+'\n')
        image = out/(key+'-controller-image')
        shutil.copy2(bins[key], image)
        command = [str(image), '-d', str(home), '-f', str(profile)]
        controller_row = {'binary': key, 'command': command}
        result['controllers'].append(controller_row)
        with (out/(key+'-controller.log')).open('wb') as log:
            process = subprocess.Popen(command, env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic()+10
                while True:
                    assert process.poll() is None
                    try:
                        status, body = request(port)
                        break
                    except OSError:
                        assert time.monotonic() < deadline
                        time.sleep(0.02)
                mapped = digest(Path(f'/proc/{process.pid}/exe'))
                assert mapped == result['binaries'][key]['sha256']
                auth_rows = []
                for token in (None, 'Bearer wrong', 'Basic stage7-loopback-secret', 'Bearer stage7-loopback-secret'):
                    status, body = request(port, token)
                    auth_rows.append({'tokenClass': 'missing' if token is None else token.split()[0] + (' correct' if token == 'Bearer stage7-loopback-secret' else ' wrong'), 'status': status})
                    if token == 'Bearer stage7-loopback-secret':
                        assert status == 200 and report(body)[0] == cli[key]
                        (out/(key+'-rest.json')).write_bytes(body)
                    else:
                        assert status == 401 and b'capabilities' not in body
                controller_row.update(pid=process.pid, mappedExeSha256=mapped, auth=auth_rows, cliEqualsREST=True)
            finally:
                process.send_signal(signal.SIGTERM)
                try:
                    exit_code = process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise
                assert exit_code == 0
                result['controllers'][-1].update(exitCode=exit_code, reaped=True)
    result['result'] = 'PASS'
    (out/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({'result': 'PASS', 'admissions': len(result['admissions']), 'selected': [r['admitted'] for r in result['selected']], 'controllers': len(result['controllers']), 'allOwnedProcessesReaped': True}))


if __name__ == '__main__':
    main()
