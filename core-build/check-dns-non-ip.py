#!/usr/bin/env python3
"""Exercise a built Linux core on loopback. Optional controls: pre-policy core and pinned Xray."""
import argparse
from contextlib import contextmanager, ExitStack
import itertools
import json
from pathlib import Path
import runpy
import socket
import struct
import subprocess
import tempfile
import threading
import time

running_core = runpy.run_path(str(Path(__file__).with_name('check-startup.py')))['running_core']
HOST = '127.0.0.1'
CAP = 'mihomet.dns.xray-non-ip-query'
CAPTURE = 'mihomet.dns.xray-capture'
FIELD = 'xray-non-ip-query'
BASE = ['mihomet.least-load.native-bounded-burst', 'mihomet.reality.mldsa65-verify',
        'mihomet.least-load.xray-observatory-finite', 'mihomet.least-load.scoped-subjects',
        'mihomet.android.connection-owner-uid']
IP = {1: HOST, 28: '::1'}
IDS = itertools.count(1)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def ports(n):
    # Each tunnel must be able to bind the same port for TCP and UDP.
    with ExitStack() as stack:
        result = []
        while len(result) < n:
            tcp = stack.enter_context(socket.socket())
            tcp.bind((HOST, 0))
            udp = stack.enter_context(socket.socket(type=socket.SOCK_DGRAM))
            try:
                udp.bind(tcp.getsockname())
            except OSError:
                continue
            result.append(tcp.getsockname()[1])
        return result


@contextmanager
def nameserver():
    """Real NXDOMAIN upstream. Every non-address probe uses a fresh name."""
    seen = []
    stop = threading.Event()
    with socket.socket(type=socket.SOCK_DGRAM) as server:
        server.bind((HOST, 0))
        server.settimeout(0.05)

        def serve():
            while not stop.is_set():
                try:
                    data, addr = server.recvfrom(65535)
                except socket.timeout:
                    continue
                seen.append(data)
                server.sendto(data[:2] + b'\x81\x83' + data[4:], addr)

        worker = threading.Thread(target=serve)
        worker.start()
        try:
            yield server.getsockname()[1], seen
        finally:
            stop.set()
            worker.join(2)
            require(not worker.is_alive(), 'upstream did not stop')


def read_exact(sock, count):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count - len(data))
        require(part, 'unexpected TCP EOF')
        data.extend(part)
    return bytes(data)


def query(sock, port, qtype, mode, *, destination=None):
    ident = next(IDS)
    name = 'ip.invalid' if qtype in IP else f'probe{ident}.invalid'
    wire = b''.join(bytes([len(x)]) + x.encode() for x in name.split('.')) + b'\0'
    question = wire + struct.pack('!HH', qtype, 1)
    data = struct.pack('!6H', ident, 0x0100, 1, 0, 0, 0) + question
    drop = mode == 'drop' and qtype not in IP
    sock.settimeout(0.2 if drop else 3)
    tcp = sock.type == socket.SOCK_STREAM
    if tcp:
        sock.sendall(struct.pack('!H', len(data)) + data)
    else:
        # SOCKS5 UDP, no fragmentation, IPv4. Only the target changes, not
        # the sender socket or listener; the reply must carry the same target.
        envelope = b'' if destination is None else (
            b'\0\0\0\1' + socket.inet_aton(HOST) + struct.pack('!H', destination))
        sock.sendto(envelope + data, (HOST, port))
    if drop:
        try:
            extra = sock.recv(1)
        except socket.timeout:
            return
        raise RuntimeError(f'drop replied or closed: {extra!r}')
    if tcp:
        reply = read_exact(sock, struct.unpack('!H', read_exact(sock, 2))[0])
    else:
        reply, source = sock.recvfrom(65535)
        require(source == (HOST, port), f'foreign UDP source {source}')
        require(reply.startswith(envelope), f'wrong UDP destination: {reply[:10]!r}')
        reply = reply[len(envelope):]
    header = struct.unpack('!6H', reply[:12])
    msg = f'{mode} type={qtype} id={ident}: {reply.hex()}'
    require(header[0] == ident and header[1] & 0x8000 and header[2] == 1 and
            reply[12:12+len(question)] == question, msg)
    if qtype in IP:
        addr = socket.inet_pton(socket.AF_INET if qtype == 1 else socket.AF_INET6, IP[qtype])
        require(header[1] & 15 == 0 and header[3] == 1 and reply.endswith(addr), msg)
    elif mode is None:
        require(header[1] & 15 == 3 and header[3] == 0, msg)
    else:
        # Exact reference shape: QR+AA+RD+RA, one original question, no RRs.
        flags = {'empty': 0x8580, 'reject': 0x8585}[mode]
        require(reply == struct.pack('!6H', ident, flags, 1, 0, 0, 0) + question, msg)
    return wire


def exercise(port, mode, udp, expected):
    with socket.create_connection((HOST, port), timeout=3) as tcp:
        for sock in (tcp, udp):
            for typ in (1, 16, 15, 65, 64, 255, 28):
                wire = query(sock, port, typ, mode)
                if mode is None and typ not in IP:
                    expected.append(wire)
    print(f'{mode or "absent"}: TCP + UDP A/TXT/MX/HTTPS/SVCB/ANY/AAAA OK', flush=True)


def profile(ns, listeners, modes, require_cap, socks_port=None):
    config = {'external-controller-unix': 'controller.sock', 'allow-lan': False,
              'log-level': 'warning', 'ipv6': True, 'hosts': {'ip.invalid': list(IP.values())},
              'dns': {'enable': True, 'ipv6': True, 'use-hosts': True, 'use-system-hosts': False,
                      'nameserver': [f'udp://{HOST}:{ns}'], 'default-nameserver': [HOST]},
              'proxies': [], 'rules': ['DST-PORT,53,d0', 'MATCH,REJECT'], 'tunnels': []}
    if require_cap:
        config['required-capabilities'] = [{'id': CAP, 'revision': 1}]
    if socks_port is not None:
        config['socks-port'] = socks_port
        config['rules'] = [f'DST-PORT,{53+i},d{i}' for i in range(len(modes))] + ['MATCH,REJECT']
    for i, (port, mode) in enumerate(zip(listeners, modes, strict=True)):
        name = f'd{i}'
        proxy = {'name': name, 'type': 'dns'}
        if mode:
            proxy[FIELD] = mode
        config['proxies'].append(proxy)
        # Same UDP source, destination and port, but different listeners and policies.
        target = f'tcp/udp,{HOST}:{port},{HOST}:53'
        config['tunnels'].append(target + (',' + name if i else ''))
    return json.dumps(config)


def discovery(binary, legacy):
    result = subprocess.run([binary, '-capabilities'], capture_output=True, check=True, timeout=5)
    doc = json.loads(result.stdout)
    entries = doc['capabilities']
    ids = BASE if legacy else BASE + [CAP, CAPTURE]
    require(not result.stderr and doc['schemaVersion'] == 1 and doc['implementation'] == 'mihomet-core'
            and sorted(entries, key=lambda x: x['id']) == [{'id': key, 'revision': 1} for key in sorted(ids)]
            and all(type(c['revision']) is int for c in entries), f'bad registry: {doc}')
    with tempfile.TemporaryDirectory() as home:
        for rev in (1, 2):
            yaml = f'''required-capabilities: [{{id: {CAP}, revision: {rev}}}]
proxies:
  - {{name: dns-out, type: dns, {FIELD}: empty}}
rules: ['DST-PORT,53,dns-out', 'MATCH,REJECT']
'''
            test = subprocess.run([binary, '-t', '-d', home, '-f', '-'], input=yaml.encode(),
                                  capture_output=True, timeout=5)
            success = rev == 1 and not legacy
            require(test.returncode == (0 if success else 1) and
                    (success or b'required-capabilities' in test.stdout + test.stderr), f'admission: {test}')
    return doc


def check_core(binary, legacy=False):
    doc = discovery(binary, legacy)
    expected = []
    modes = [None] if legacy else [None, 'empty', 'reject', 'drop']
    with nameserver() as (ns, seen), socket.socket(type=socket.SOCK_DGRAM) as udp:
        listeners = ports(len(modes) + int(not legacy))
        socks_port = None if legacy else listeners.pop()
        with running_core(binary, profile(ns, listeners, modes, not legacy, socks_port)) as api:
            version = api.call('GET', '/version', 200)
            require(all(version[k] == v for k, v in doc.items()), 'CLI and controller disagree')
            print(f'{binary.name}: registry, YAML admission and /version OK', flush=True)
            for port, mode in zip(listeners, modes, strict=True):
                exercise(port, mode, udp, expected)
            if not legacy:
                for i in (0, 2, 1, 3, 2, 0):
                    wire = query(udp, socks_port, 16, modes[i], destination=53+i)
                    if modes[i] is None:
                        expected.append(wire)
                    query(udp, socks_port, 28, modes[i], destination=53+i)
                print('same UDP source and SOCKS listener, four rule-selected destinations OK', flush=True)
                for mode in ('reject', 'drop', 'empty'):
                    payload = profile(ns, listeners, [mode, *modes[1:]], True, socks_port)
                    api.call('PUT', '/configs', 204, json.dumps({'payload': payload}))
                    query(udp, listeners[0], 16, mode)
                    query(udp, listeners[0], 1, mode)
                print('same UDP tuple, rule-selected DNS after three reloads OK', flush=True)
    require(len(expected) == len(seen) and all(w in d.lower() for w, d in zip(expected, seen)),
            f'unexpected resolver calls {seen}')
    print(f'upstream: only the {len(expected)} legacy non-IP queries, in order')


def check_capture(binary):
    """A root-style local DNS listener bypasses routing. Exercise it across real reloads."""
    expected = []
    with nameserver() as (ns, seen), socket.socket(type=socket.SOCK_DGRAM) as udp:
        listener, other, local = ports(3)

        def config(mode):
            cfg = json.loads(profile(ns, [listener, other], [mode or 'reject', None], True))
            cfg['dns']['listen'] = f'{HOST}:{local}'
            if mode:
                cfg['required-capabilities'].append({'id': CAPTURE, 'revision': 1})
                cfg['xray-dns-capture'] = 'd0'
            return json.dumps(cfg)

        with running_core(binary, config('reject')) as api:
            deadline = time.monotonic() + 5
            while True:
                try:
                    connection = socket.create_connection((HOST, local), timeout=2)
                    break
                except ConnectionRefusedError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            with connection:
                for mode in ('reject', 'drop', 'empty', None, 'reject'):
                    api.call('PUT', '/configs', 204, json.dumps({'payload': config(mode)}))
                    for sock in (connection, udp):
                        for typ in (1, 16, 15, 65, 64, 255, 28):
                            wire = query(sock, local, typ, mode)
                            if mode is None and typ not in IP:
                                expected.append(wire)
                    # An unrelated, unbound DNS outbound is never subject to capture.
                    expected.append(query(udp, other, 16, None))
                    print(f'local listener: {mode or "unbound"}, persistent TCP + UDP OK', flush=True)
    require(len(seen) == len(expected) and all(w in d.lower() for w, d in zip(expected, seen)),
            'captured questions leaked upstream, or a control question was lost')
    print(f'capture: only {len(expected)} control questions reached the upstream', flush=True)


def check_xray(binary):
    for mode in ('empty', 'reject', 'drop'):
        port, = ports(1)
        with nameserver() as (ns, seen), socket.socket(type=socket.SOCK_DGRAM) as udp:
            config = {'log': {'loglevel': 'warning'},
                      'dns': {'servers': [{'address': HOST, 'port': ns}],
                              'hosts': {'full:ip.invalid': list(IP.values())}},
                      'inbounds': [{'listen': HOST, 'port': port, 'protocol': 'dokodemo-door',
                                    'settings': {'address': HOST, 'port': ns, 'network': 'tcp,udp'}}],
                      'outbounds': [{'protocol': 'dns', 'settings': {} if mode == 'empty'
                                     else {'nonIPQuery': mode}}]}
            with subprocess.Popen([binary, 'run', '-c', 'stdin:', '-format', 'json'],
                                  stdin=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(json.dumps(config).encode())
                    proc.stdin.close()
                    until = time.monotonic() + 5
                    while True:
                        require(proc.poll() is None, 'Xray exited before startup')
                        try:
                            socket.create_connection((HOST, port), timeout=1).close()
                            break
                        except ConnectionRefusedError:
                            if time.monotonic() >= until:
                                raise
                            time.sleep(0.05)
                    print('Xray default' if mode == 'empty' else f'Xray nonIPQuery={mode}', flush=True)
                    exercise(port, mode, udp, [])
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        raise
        require(not seen, f'unexpected Xray upstream queries: {seen}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('core', type=Path)
    parser.add_argument('--legacy', type=Path)
    parser.add_argument('--xray', type=Path)
    args = parser.parse_args()
    if args.xray:
        check_xray(args.xray.resolve())
    if args.legacy:
        check_core(args.legacy.resolve(), legacy=True)
    check_core(args.core.resolve())
    check_capture(args.core.resolve())
