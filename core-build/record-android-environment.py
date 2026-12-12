#!/usr/bin/env python3
"""Read-only NDK/SDK provenance for an owned standalone Android phase."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def record(work, api, sdk, ndk):
    output = work / f'environment-api{api}.json'
    assert not output.exists(), 'Do not overwrite earlier provenance'
    tools = ndk / 'toolchains/llvm/prebuilt/linux-x86_64'
    paths = [ndk / 'source.properties', tools / 'bin/clang', tools / 'bin/ld.lld',
             tools / 'bin/llvm-readelf', sdk / 'emulator/emulator',
             sdk / 'emulator/source.properties', sdk / 'platform-tools/adb',
             sdk / 'platform-tools/source.properties']
    image = sdk / f'system-images/android-{api}/google_apis/x86_64'
    paths += [p for p in image.iterdir() if p.is_file() and (p.suffix in {'.img', '.properties', '.xml'} or p.name.startswith('kernel'))]
    files = {}
    for path in paths:
        before = path.stat()
        digest = sha(path)
        after = path.stat()
        assert before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
        files[str(path)] = {'bytes': after.st_size, 'sha256': digest,
                            'mtimeNs': after.st_mtime_ns, 'resolved': str(path.resolve())}
    results = {'api': api, 'host': platform.uname()._asdict(), 'sourceFiles': files,
               'ndkVersion': (ndk / 'source.properties').read_text(),
               'emulatorVersion': subprocess.check_output([str(sdk / 'emulator/emulator'), '-version'], text=True),
               'adbVersion': subprocess.check_output([str(sdk / 'platform-tools/adb'), 'version'], text=True),
               'readOnlyBaseImages': True, 'allGuestWritableImagesBelongToTask': True,
               'scope': 'Provenance only; does not claim actual ARM execution or application/TUN integration'}
    output.write_text(json.dumps(results, indent=2) + '\n')
    print(f'Recorded API{api} SDK/NDK/base-image provenance ({len(files)} files)', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('api', type=int, choices=[26, 35])
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, default=Path('/home/misha/Android/Sdk'))
    parser.add_argument('--ndk', type=Path, default=Path('/home/misha/Android/ndk/android-ndk-r29'))
    args = parser.parse_args()
    record(args.work, args.api, args.sdk, args.ndk)
