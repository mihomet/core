"""Loopback proof for the native predicate. Usage: python3 verify-bittorrent-routing.py CORE"""
import contextlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

HOST = "127.0.0.1"


def bind(kind):
    sock = socket.socket(socket.AF_INET, kind)
    sock.bind((HOST, 0))
    sock.settimeout(1)
    if kind == socket.SOCK_STREAM:
        sock.listen()
    return sock


def verify(core):
    with contextlib.ExitStack() as stack:
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        tcp = stack.enter_context(bind(socket.SOCK_STREAM))
        udp = stack.enter_context(bind(socket.SOCK_DGRAM))
        with bind(socket.SOCK_STREAM) as temp:
            mixed = temp.getsockname()[1]
        config = Path(directory) / "config.yaml"
        config.write_text(json.dumps({
            "mixed-port": mixed, "bind-address": HOST, "allow-lan": False, "mode": "rule",
            "required-capabilities": [{"id": "mihomet.routing.xray-bittorrent", "revision": 1}],
            "rules": ["AND,((XRAY-PROTOCOL,bittorrent),(IN-TYPE,SOCKS/HTTP/HTTPS)),DIRECT",
                      "MATCH,REJECT"],
        }))
        process = subprocess.Popen([core, "-d", directory, "-f", str(config)])
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("core exited before starting")
                try:
                    with socket.create_connection((HOST, mixed), 1):
                        break
                except OSError:
                    time.sleep(.05)
            else:
                raise TimeoutError("no mixed listener")
            target = f"{HOST}:{tcp.getsockname()[1]}"
            for payload, expected in [(b"\x13BitTorrent protocol", True),
                                      (b"\x13BitTorrent protocoL", False)]:
                with socket.create_connection((HOST, mixed), 2) as client:
                    client.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                    with client.makefile("rb") as reader:
                        assert b" 200 " in reader.readline()
                        while reader.readline() not in (b"", b"\r\n"):
                            pass
                    client.sendall(payload)
                    try:
                        peer, _ = tcp.accept()
                    except TimeoutError:
                        assert not expected
                    else:
                        with peer:
                            peer.settimeout(2)
                            assert expected and peer.recv(20, socket.MSG_WAITALL) == payload
            # A fresh source port for each flow, keeping the previous sockets alive.
            prefix = b"\0\0\0\1" + socket.inet_aton(HOST) + udp.getsockname()[1].to_bytes(2, "big")
            for payload, expected in [(b"A" + bytes(19), True), (b"A" + bytes(20), False)]:
                client = stack.enter_context(bind(socket.SOCK_DGRAM))
                client.sendto(prefix + payload, (HOST, mixed))
                try:
                    received, _ = udp.recvfrom(1024)
                except TimeoutError:
                    assert not expected
                else:
                    assert expected and received == payload
            assert process.poll() is None
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    verify(str(Path(sys.argv[1]).resolve()))
