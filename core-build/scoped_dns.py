"""Loopback regression for check-startup.py: a DNS route alongside scoped burst least-load."""
from contextlib import ExitStack, closing
from copy import deepcopy
import errno
import http.client
import http.server
import json
import select
import socket
import struct
import subprocess
import tempfile
import threading
import time


HOST = '127.0.0.1'
# Deliberately unrelated runtime names; selectors and costs use the original tags.
SUBJECTS = {'edge/eu/1': 'West', 'edge/us/2': 'East'}
PREFIXES = ['edge/', 'edge/eu/']
DNS_POLICY = {'id': 'mihomet.dns.xray-non-ip-query', 'revision': 1}


class Endpoint(http.server.BaseHTTPRequestHandler):
    """Terminate CONNECT locally. No request, even a probe, is forwarded."""
    protocol_version = 'HTTP/1.1'
    timeout = 5
    leaf = 'freedom'

    def do_CONNECT(self):
        self.leaf = self.headers.get('X-Leaf')
        if self.leaf not in SUBJECTS.values() or self.path != self.server.target:
            self.send_error(400)
            return
        self.send_response_only(200)
        self.end_headers()

    def do_GET(self):
        if self.path == '/probe':
            self.server.probes.append((self.leaf, self.command))
            if self.leaf not in self.server.gates:
                self.send_error(400)
                return
            seen, release = self.server.gates[self.leaf]
            seen.set()
            if self.command != self.server.method or not release.wait(15):
                self.close_connection = True
                return
            self.send_response_only(204)
            self.end_headers()
        elif self.path == '/data':
            body = self.leaf.encode()
            self.send_response_only(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(400)

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


def group(name, west, east):
    return {
        'name': name, 'type': 'load-balance', 'strategy': 'least-load', 'fallback': 'freedom',
        'least-load': {
            'observatory': 'burst', 'selector': PREFIXES, 'expected': 1,
            'costs': [{'regexp': True, 'match': '^edge/eu/', 'value': west},
                      {'regexp': True, 'match': '^edge/', 'value': east}],
        },
    }


def profile(server, ports, method, resolver='name_error'):
    ping = {'destination': f'http://{server.target}/probe', 'interval': '1h',
            'sampling': 1, 'timeout': '20s'}
    if method is not None:
        ping['http-method'] = method
    return {
        'external-controller-unix': 'controller.sock', 'allow-lan': False,
        'required-capabilities': [
            {'id': 'mihomet.least-load.xray-observatory-finite', 'revision': 1},
            {'id': 'mihomet.least-load.scoped-subjects', 'revision': 1},
        ],
        'ipv6': True, 'hosts': {'scoped.invalid': ['192.0.2.42', '2001:db8::42']},
        'dns': {'enable': True, 'ipv6': True, 'use-hosts': True, 'use-system-hosts': False,
                'nameserver': [f'rcode://{resolver}'], 'default-nameserver': [HOST]},
        'proxies': [
            *({'name': name, 'type': 'http', 'server': HOST, 'port': server.server_port,
               'headers': {'X-Leaf': name}} for name in SUBJECTS.values()),
            {'name': 'freedom', 'type': 'direct'}, {'name': 'blackhole', 'type': 'reject'},
            {'name': 'dns-out', 'type': 'dns'},
        ],
        'xray-observatories': {'burst': {
            'mode': 'burst', 'subject-selector': PREFIXES, 'max-nodes': len(SUBJECTS),
            'subject-map': {'scope': 'synthetic', 'entries': [
                {'tag': tag, 'proxy': name} for tag, name in SUBJECTS.items()]},
            'ping-config': ping,
        }},
        # Same samples, opposite weights: an unweighted RTT choice cannot pass both.
        'proxy-groups': [group('pool', 1, 1_000_000_000), group('reverse', 1_000_000_000, 1)],
        'rules': ['DST-PORT,53,dns-out', 'DST-PORT,25,blackhole', 'MATCH,pool'],
        'tunnels': [f'tcp,{HOST}:{ports[0]},{server.target}',
                    f'tcp,{HOST}:{ports[1]},{server.target},reverse',
                    f'tcp/udp,{HOST}:{ports[2]},{HOST}:53'],
    }


def validate(binary, config, error=None):
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.run([binary, '-t', '-d', home, '-f', '-'], text=True,
                                input=json.dumps(config), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=10)
    if error is None:
        if result.returncode:
            raise RuntimeError(f'Profile refused: {result.stdout}')
    elif result.returncode <= 0 or error not in result.stdout:
        raise RuntimeError(f'Expected refusal {error!r}, got {result.returncode}: {result.stdout}')
    else:
        print(f'Profile refused as expected: {error}')


def check_refusals(binary, config):
    # Even an unselected entry must resolve to a subject-capable leaf.
    bad = deepcopy(config)
    bad['xray-observatories']['burst']['subject-map']['entries'].append(
        {'tag': 'service/dns', 'proxy': 'dns-out'})
    validate(binary, bad, 'mapped target must be a single leaf adapter')

    bad = deepcopy(config)
    bad['proxy-groups'][0]['fallback'] = 'West'
    validate(binary, bad, 'fallback is also a selected subject')

    bad = deepcopy(config)
    bad['xray-observatories']['burst']['ping-config']['http-method'] = 'get'
    validate(binary, bad, 'only HEAD and GET measurement are supported')


def connection(api, sock, network):
    # UDP and TCP can share a source port. Identify the live tunnel at both ends.
    source, inbound = str(sock.getsockname()[1]), str(sock.getpeername()[1])
    matches = []
    for item in api.call('GET', '/connections', 200)['connections']:
        meta = item['metadata']
        if (meta['network'], meta['sourcePort'], meta['inboundPort']) == (network, source, inbound):
            matches.append(item)
    if len(matches) != 1:
        raise RuntimeError(f'Expected one {network} connection {source} -> {inbound}, got {matches}')
    return matches[0]


def expect_route(api, port, group_name, expected, previous=None):
    deadline = time.monotonic() + 5
    while True:
        with closing(http.client.HTTPConnection(HOST, port, timeout=3)) as conn:
            conn.request('GET', '/data')
            response = conn.getresponse()
            leaf = response.read().decode()
            chain = connection(api, conn.sock, 'tcp')['chains']
            if response.status != 200 or chain != [leaf, group_name]:
                raise RuntimeError(f'Unexpected {group_name} route: {response.status}, {leaf}, {chain}')
        if leaf == expected:
            print(f'{group_name}: received {leaf}, chain={chain}')
            return
        if leaf != previous or time.monotonic() >= deadline:
            raise RuntimeError(f'{group_name}: expected {expected}, got {leaf}')
        time.sleep(0.02)  # The released probe may not have published its sample yet.


def check_dns(api, port, txt_rcode):
    # Only the tunnel's destination is :53. Put TXT between two successful
    # lookups so silently closing a dropped TCP stream cannot pass the test.
    with socket.create_connection((HOST, port), timeout=3) as tcp, tcp.makefile('rb') as stream, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.settimeout(3)
        udp.connect((HOST, port))
        for qtype, rcode, data in [(1, 0, socket.inet_aton('192.0.2.42')),
                                   (16, txt_rcode, b''),
                                   (28, 0, socket.inet_pton(socket.AF_INET6, '2001:db8::42'))]:
            question = b'\x06scoped\x07invalid\0' + struct.pack('!HH', qtype, 1)
            query = struct.pack('!6H', qtype, 0x0100, 1, 0, 0, 0) + question
            tcp.sendall(struct.pack('!H', len(query)) + query)
            udp.send(query)
            if rcode is None:
                if select.select([tcp, udp], [], [], 0.25)[0]:
                    raise RuntimeError('Expected silent TXT drop without a TCP disconnect')
                continue
            size, = struct.unpack('!H', stream.read(2))
            tcp_reply = stream.read(size)
            if len(tcp_reply) != size:
                raise RuntimeError('Incomplete DNS response over TCP')
            for reply in (tcp_reply, udp.recv(512)):
                ident, flags, questions, answers, authority, extra = struct.unpack('!6H', reply[:12])
                if ((ident, flags & 0x800f, questions, answers) != (qtype, 0x8000 | rcode, 1, int(bool(data)))
                        or (not data and (authority or extra or len(reply) != len(query)))
                        or reply[12:len(query)] != question or not reply.endswith(data)):
                    raise RuntimeError(f'Unexpected DNS response for type {qtype}: {reply.hex()}')
        for sock, network in [(tcp, 'tcp'), (udp, 'udp')]:
            item = connection(api, sock, network)
            if (item['rule'], item['rulePayload'], item['chains']) != ('DstPort', '53', ['dns-out']):
                raise RuntimeError(f'Wrong DNS route: {item}')
    txt = 'dropped' if txt_rcode is None else f'rcode={txt_rcode}'
    print(f'DST-PORT 53 -> dns-out: TCP and UDP returned local A/AAAA and TXT {txt}')


def reserve_ports(stack):
    ports = []
    for _ in range(16):
        tcp = stack.enter_context(socket.socket())
        tcp.bind((HOST, 0))
        port = tcp.getsockname()[1]
        if len(ports) == 2:
            try:
                stack.enter_context(socket.socket(type=socket.SOCK_DGRAM)).bind((HOST, port))
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                continue  # TCP chose a port already in use by another UDP listener.
        ports.append(port)
        if len(ports) == 3:
            return ports
    raise RuntimeError('No free loopback port for both TCP and UDP')


def check_scoped_dns(binary, running_core, require_dns_policy=False):
    for method, resolver, txt_rcode in [(None, 'name_error', 3), (' GET ', 'success', 0)]:
        check_profile(binary, running_core, method, resolver, txt_rcode)
    if require_dns_policy:
        report = json.loads(subprocess.check_output([binary, '-capabilities'], timeout=5))
        if report['capabilities'].count(DNS_POLICY) != 1:
            raise RuntimeError('Missing or duplicate Xray DNS policy capability')
        # Every explicit answer must differ from the underlying NXDOMAIN.
        for policy, code in [('empty', 0), ('reject', 5), ('drop', None)]:
            check_profile(binary, running_core, 'HEAD', 'name_error', code, policy)


def check_profile(binary, running_core, method, resolver, txt_rcode, policy=None):
    # A fresh endpoint keeps even late jittered probes isolated between runs.
    with http.server.ThreadingHTTPServer((HOST, 0), Endpoint) as server, ExitStack() as stack:
        server.target = f'{HOST}:{server.server_port}'
        server.method = method.strip() if method else 'HEAD'
        server.probes = []
        server.gates = {name: (threading.Event(), threading.Event()) for name in SUBJECTS.values()}
        thread = threading.Thread(target=server.serve_forever, args=(0.05,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        for _, release in server.gates.values():
            stack.callback(release.set)
        with ExitStack() as reserved:
            ports = reserve_ports(reserved)
            config = profile(server, ports, method, resolver)
            if policy:
                config['required-capabilities'].append(DNS_POLICY)
                service = next(p for p in config['proxies'] if p['type'] == 'dns')
                service['xray-non-ip-query'] = policy
                print(f'Checking explicit DNS policy: {policy}')
            if method is not None:
                # Valid named leaves may also be mapped outside the prefixes.
                config['xray-observatories']['burst']['subject-map']['entries'].extend(
                    {'tag': name, 'proxy': name} for name in ('freedom', 'blackhole'))
            validate(binary, config)
            if method is None:
                check_refusals(binary, config)
        with running_core(binary, json.dumps(config)) as api:
            for group_name in ('pool', 'reverse'):
                state = api.call('GET', f'/proxies/{group_name}', 200)
                if state['all'] != list(SUBJECTS.values()) or state['emptyFallback'] != 'freedom':
                    raise RuntimeError(f'Wrong members or fallback: {state}')
            for name, (seen, _) in server.gates.items():
                if not seen.wait(5):
                    raise TimeoutError(f'No warm-up probe through {name}')
            print(f'{server.method}: scoped candidates {state["all"]}, fallback={state["emptyFallback"]}')
            expect_route(api, ports[0], 'pool', 'freedom')
            check_dns(api, ports[2], txt_rcode)
            server.gates['East'][1].set()
            expect_route(api, ports[0], 'pool', 'East', 'freedom')
            server.gates['West'][1].set()
            expect_route(api, ports[0], 'pool', 'West', 'East')
            expect_route(api, ports[1], 'reverse', 'East')
            # The port rule must still win when the pool has healthy members.
            check_dns(api, ports[2], txt_rcode)
        # Warm-up may overlap a jittered regular sample. Check identities, not counts.
        if set(server.probes) != {(name, server.method) for name in SUBJECTS.values()}:
            raise RuntimeError(f'Unexpected probes: {server.probes}')
