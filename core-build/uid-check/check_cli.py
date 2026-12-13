#!/usr/bin/env python3
"""Exercise discovery and profile admission on an actual Linux core executable."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

CAPABILITY = 'mihomet.android.connection-owner-uid'
OPTION = '-android-uid-socket'
SOCKET = 'mihomet.uid.' + '0123456789abcdef' * 2


def check(binary, out):
    out.mkdir(parents=True, exist_ok=False)
    checks = []

    def run(case, argv, code, required=''):
        proc = subprocess.run([str(binary), *argv], capture_output=True, timeout=8)
        (out / (case + '.stdout')).write_bytes(proc.stdout)
        (out / (case + '.stderr')).write_bytes(proc.stderr)
        output = proc.stdout + proc.stderr
        assert proc.returncode == code, (case, proc.returncode, output)
        assert required.encode() in output, (case, output)
        assert b'mihomet.uid.' not in output and b'private-canary' not in output, case
        checks.append({'case': case, 'argv': argv, 'exitCode': proc.returncode})
        return proc

    report = run('discovery', ['-capabilities'], 0)
    info = json.loads(report.stdout)
    assert not report.stderr and info['schemaVersion'] == 1 and info['implementation'] == 'mihomet-core'
    assert [c['revision'] for c in info['capabilities'] if c['id'] == CAPABILITY] == [1]
    assert run('discovery-vpn', [OPTION, SOCKET, '-capabilities'], 0).stdout == report.stdout
    for case, opt in [('invalid', [OPTION, 'private-canary']), ('repeat', [OPTION, SOCKET, OPTION, SOCKET]),
                      ('uppercase', [OPTION + '=' + SOCKET.upper()]), ('wrong-length', [OPTION, SOCKET[:-1]])]:
        run(case, [*opt, '-capabilities'], 2, 'invalid or repeated Android UID socket')
    config = 'mode: rule\nfind-process-mode: strict\nrules:\n  - UID,110080,REJECT\n  - MATCH,DIRECT\n'
    item = '  - {id: ' + CAPABILITY + ', revision: 1}\n'
    for name, req, options, expected in [('legacy', '', [], 0), ('native', item, [], 0),
                                          ('vpn', item, [OPTION, SOCKET], 0),
                                          ('future', item.replace(': 1}', ': 2}'), [], 1),
                                          ('duplicate', item * 2, [], 1)]:
        path = out / (name + '.yaml')
        path.write_text(config + ('required-capabilities:\n' + req if req else ''))
        run(name, [*options, '-d', str(out), '-t', '-f', str(path)], expected,
            'required-capabilities' if expected else 'successful')
    result = {'sha256': hashlib.sha256(binary.read_bytes()).hexdigest(), 'report': info, 'cases': checks}
    (out / 'cli.json').write_text(json.dumps(result, indent=2) + '\n')
    print('PASS', len(checks), 'CLI cases', result['sha256'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('binary', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    check(args.binary.resolve(), args.output.resolve())
