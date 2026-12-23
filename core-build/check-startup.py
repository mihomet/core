#!/usr/bin/env python3
"""Exercise cold starts, DNS flushes, reloads and scoped DNS routing."""
import argparse
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time

from scoped_dns import check_scoped_dns


class Controller(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=5)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)

    def call(self, method, path, expected, payload=None):
        try:
            self.request(method, path, payload, {'Content-Type': 'application/json'})
            response = self.getresponse()
            data = response.read()
            if response.status != expected:
                raise RuntimeError(f'{method} {path}: HTTP {response.status}, expected {expected}')
            return json.loads(data) if data else None
        finally:
            self.close()


def profile(enabled):
    return json.dumps({
        'external-controller-unix': 'controller.sock',
        'allow-lan': False,
        'dns': {'enable': enabled, 'nameserver': ['rcode://name_error'],
                'default-nameserver': ['127.0.0.1']},
        'rules': ['MATCH,REJECT'],
    })


@contextmanager
def running_core(binary, config):
    with tempfile.TemporaryDirectory() as home:
        api = Controller(str(Path(home) / 'controller.sock'))
        with subprocess.Popen([binary, '-d', home, '-f', '-'], stdin=subprocess.PIPE) as core:
            try:
                core.stdin.write(config.encode())
                core.stdin.close()
                deadline = time.monotonic() + 10
                while True:
                    if core.poll() is not None:
                        raise RuntimeError(f'Core exited during startup: {core.returncode}')
                    try:
                        api.call('GET', '/version', 200)
                        break
                    except (FileNotFoundError, ConnectionRefusedError):
                        if time.monotonic() >= deadline:
                            raise TimeoutError('Core did not start its controller')
                        time.sleep(0.05)
                yield api
            finally:
                core.terminate()
                try:
                    core.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    core.kill()
                    core.wait()
                    raise
            if core.returncode != 0:
                raise RuntimeError(f'Abnormal shutdown: {core.returncode}')


def check(binary, enabled):
    with running_core(binary, profile(enabled)) as api:
        for step, active in enumerate((enabled, not enabled, enabled)):
            if step:
                api.call('PUT', '/configs', 204, json.dumps({'payload': profile(active)}))
            api.call('POST', '/cache/dns/flush', 204)
            result = api.call('GET', '/dns/query?name=startup.invalid&type=A', 200 if active else 500)
            if active and result['Status'] != 3:
                raise RuntimeError('Local nameserver did not return NXDOMAIN')
            if not active and result['message'] != 'DNS section is disabled':
                raise RuntimeError('Unexpected response with DNS disabled')
    print(f'Cold start DNS={enabled}, two reloads and clean shutdown passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--require-dns-policy', action='store_true',
                        help='also require Xray DNS non-IP policy revision 1 and test all three modes')
    args = parser.parse_args()
    binary = args.binary.resolve()
    for mode in (False, True):
        check(binary, mode)
    check_scoped_dns(binary, running_core, args.require_dns_policy)
