"""Bind each emulator operation to the child that actually holds the two ports."""
import json
import os
from pathlib import Path


def start_ticks(pid):
    return Path(f'/proc/{pid}/stat').read_text().rsplit(') ', 1)[1].split()[19]


def owns_ports(pid, port):
    # Use the Stage 8 check on the owned child's descriptors only.
    sockets = set()
    for fd in Path(f'/proc/{pid}/fd').iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if target.startswith('socket:['):
            sockets.add(target[8:-1])
    listening = set()
    for proto in ('tcp', 'tcp6'):
        for line in Path(f'/proc/{pid}/net/{proto}').read_text().splitlines()[1:]:
            fields = line.split()
            if fields[3] == '0A' and fields[9] in sockets:
                listening.add(int(fields[1].rsplit(':', 1)[1], 16))
    return {port, port + 1} <= listening


def require_owner(serial):
    path = os.environ.get('STAGE9_AVD_OWNER')
    if not path:
        if serial.startswith('emulator-'):
            raise RuntimeError('emulator transport requires an owned AVD receipt')
        return None
    owner = json.loads(Path(path).read_text())
    pid, port = owner['pid'], owner['port']
    if serial != owner['serial'] or serial != f'emulator-{port}':
        raise RuntimeError('wrong serial for owned AVD')
    if start_ticks(pid) != owner['startTicks'] or not Path(f'/proc/{pid}/exe').resolve().is_relative_to('/home/misha/Android/Sdk/emulator'):
        raise RuntimeError('owned AVD PID or executable changed')
    if not owns_ports(pid, port):
        raise RuntimeError('owned AVD lost its console or ADB port')
    return {'ownedPID': pid, 'ownedStartTicks': owner['startTicks'], 'explicitSerial': serial}
