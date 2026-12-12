#!/usr/bin/env python3
"""Build one unsigned local API26 candidate ABI from frozen accepted inputs."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess

spec = importlib.util.spec_from_file_location('core_check', Path(__file__).with_name('check-android-core.py'))
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


def inspect_elf(path, abi, ndk, folder):
    readelf = ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf'
    output = subprocess.check_output([str(readelf), '--file-header', '--program-headers',
                                      '--dynamic', '--notes', '--version-info', str(path)], text=True)
    (folder / 'elf-readelf.txt').write_text(output)
    data = path.read_bytes()
    expected = {'arm64-v8a': (2, 183, 'linker64'), 'armeabi-v7a': (1, 40, 'linker'),
                'x86_64': (2, 62, 'linker64')}[abi]
    assert data[:6] == b'\x7fELF' + bytes([expected[0], 1])
    assert int.from_bytes(data[18:20], 'little') == expected[1]
    interpreter = re.search(r'Requesting program interpreter: ([^\]]+)', output).group(1)
    assert interpreter == '/system/bin/' + expected[2]
    needed = re.findall(r'Shared library: \[([^\]]+)\]', output)
    assert needed and set(needed) <= {'libc.so', 'libm.so', 'libdl.so', 'liblog.so'}, needed
    assert 'libc.so' in needed and 'libc.so.6' not in needed
    note = subprocess.check_output([str(readelf), '--hex-dump=.note.android.ident', str(path)], text=True)
    (folder / 'elf-android-note.txt').write_text(note)
    # Decode the ELF section dump, not an arbitrary Android string in .rodata.
    section = bytearray()
    for line in note.splitlines():
        match = re.match(r'\s*0x[0-9a-fA-F]+\s+(.*)', line)
        if not match:
            continue
        for word in match.group(1).split()[:4]:
            if not re.fullmatch(r'[0-9a-fA-F]{8}', word):
                break
            section.extend(bytes.fromhex(word))
    namesz = int.from_bytes(section[:4], 'little')
    descsz = int.from_bytes(section[4:8], 'little')
    note_type = int.from_bytes(section[8:12], 'little')
    assert namesz == 8 and section[12:20] == b'Android\0' and note_type == 1
    assert descsz >= 4
    api = int.from_bytes(section[20:24], 'little')
    assert api == 26, (api, note)
    return {'elfClass': expected[0], 'machine': expected[1], 'interpreter': interpreter,
            'neededLibraries': needed, 'androidApiFromElfNote': api,
            'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
            'ndkReadelfSha256': checks.digest(readelf)}


def build(work, abi, ndk):
    inputs = checks.check_inputs(work)
    ndk = ndk.resolve()
    toolchain = ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin'
    arch, arm, cc = checks.ABIS[abi]
    phase = 'build-' + abi
    env = ['-v', f'{ndk}:/ndk:ro', '-e', 'CGO_ENABLED=1', '-e', 'GOOS=android',
           '-e', f'GOARCH={arch}', '-e', f'CC=/ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/{cc}']
    if arm:
        env.extend(['-e', f'GOARM={arm}'])
    version = inputs['localCandidateVersion']
    assert re.fullmatch(r'v1\.19\.34-local-stage8-[0-9a-f]{7}', version)
    stamp = inputs['buildTime']
    script = f'''go version >&2
      go env -json > /work/{phase}/go-env.json
      go list -m -json all > /work/{phase}/modules.json
      "$CC" --version > /work/{phase}/clang-version.txt
      "$CC" -dM -E -x c /dev/null > /work/{phase}/clang-macros.txt
      go build -mod=readonly -p 2 -tags with_gvisor -trimpath -buildvcs=false \\
        -ldflags '-X github.com/metacubex/mihomo/constant.Version={version} -X github.com/metacubex/mihomo/constant.BuildTime={stamp} -w -s -buildid=' \\
        -o /work/{phase}/libmihomo-{abi}.so .
      go version -m /work/{phase}/libmihomo-{abi}.so > /work/{phase}/go-build-info.txt'''
    code = checks.container(work, phase, script, extra=env)
    if code:
        raise SystemExit(code)
    folder = work / phase
    macros = (folder / 'clang-macros.txt').read_text()
    assert '#define __ANDROID_MIN_SDK_VERSION__ 26' in macros or '#define __ANDROID_API__ 26' in macros
    path = folder / f'libmihomo-{abi}.so'
    result = inspect_elf(path, abi, ndk, folder)
    result.update({'abi': abi, 'stage7Commit': inputs['stage7Commit'], 'patchSha256': inputs['patchSha256'],
                   'sourceFilesSha256': inputs['sourceFilesSha256'], 'version': version, 'buildTime': stamp,
                   'ndk': str(ndk), 'ndkSourceProperties': (ndk / 'source.properties').read_text(),
                   'compilerDriver': cc, 'compilerDriverSha256': checks.digest(toolchain / cc),
                   'compilerBinarySha256': checks.digest((toolchain / 'clang').resolve()),
                   'goImage': checks.GO_IMAGE,
                   'androidApiLinkInputs': {str(p.relative_to(ndk)): checks.digest(p)
                     for p in (ndk / ('toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/' +
                      {'arm64-v8a':'aarch64-linux-android','armeabi-v7a':'arm-linux-androideabi','x86_64':'x86_64-linux-android'}[abi] + '/26')).iterdir()
                     if p.name in {'crtbegin_dynamic.o','crtend_android.o','libc.so','libm.so','libdl.so','liblog.so'}},
                   'tags': ['with_gvisor'], 'CGO_ENABLED': 1,
                   'GOOS': 'android', 'GOARCH': arch, 'GOARM': arm or None, 'publishable': False})
    checks.check_inputs(work)
    dist = checks.REPO / 'core-build/dist/stage8-local'
    dist.mkdir(parents=True, exist_ok=True)
    destination = dist / path.name
    assert not destination.exists(), 'Do not replace previous artifact identity'
    shutil.copy2(path, destination)
    assert checks.digest(destination) == result['sha256']
    checks.save(folder / 'artifact.json', result)
    print(json.dumps(result, indent=2), flush=True)


def build_legacy_control(work, ndk):
    """Build stage6 semantics from the exact accepted prefix with the stage8 version.

    This x86_64 Android ELF is only a same-path/same-version admission control;
    it is never included in the three new ABI candidate set or app packaging.
    """
    inputs = checks.check_inputs(work)
    ndk = ndk.resolve()
    toolchain = ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin'
    phase = 'legacy-control-x86_64'
    cc = 'x86_64-linux-android26-clang'
    env = ['-v', f'{ndk}:/ndk:ro', '-e', 'CGO_ENABLED=1', '-e', 'GOOS=android',
           '-e', 'GOARCH=amd64', '-e', f'CC=/ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/{cc}']
    version, stamp = inputs['localCandidateVersion'], inputs['buildTime']
    assert re.fullmatch(r'v1\.19\.34-local-stage8-[0-9a-f]{7}', version)
    script = f'''go version >&2
      go env -json > /work/{phase}/go-env.json
      go list -m -json all > /work/{phase}/modules.json
      "$CC" --version > /work/{phase}/clang-version.txt
      "$CC" -dM -E -x c /dev/null > /work/{phase}/clang-macros.txt
      go build -mod=readonly -p 2 -tags with_gvisor -trimpath -buildvcs=false \\
        -ldflags '-X github.com/metacubex/mihomo/constant.Version={version} -X github.com/metacubex/mihomo/constant.BuildTime={stamp} -w -s -buildid=' \\
        -o /work/{phase}/libmihomo-legacy-x86_64.so .
      go version -m /work/{phase}/libmihomo-legacy-x86_64.so > /work/{phase}/go-build-info.txt'''
    code = checks.container(work, phase, script, extra=env, source_dir='legacy/source')
    if code:
        raise SystemExit(code)
    folder = work / phase
    macros = (folder / 'clang-macros.txt').read_text()
    assert '#define __ANDROID_MIN_SDK_VERSION__ 26' in macros or '#define __ANDROID_API__ 26' in macros
    path = folder / 'libmihomo-legacy-x86_64.so'
    result = inspect_elf(path, 'x86_64', ndk, folder)
    result.update({
        'purpose': 'stage8 Android same-path/same-version old-semantics control only',
        'stage7Commit': inputs['stage7Commit'],
        'sourcePatchBytes': inputs['acceptedPrefixBytes'],
        'sourcePatchSha256': inputs['acceptedPrefixSha256'],
        'legacySourceFilesSha256': inputs['legacyControlSourceFilesSha256'],
        'version': version,
        'buildTime': stamp,
        'ndk': str(ndk),
        'ndkSourceProperties': (ndk / 'source.properties').read_text(),
        'compilerDriver': cc,
        'compilerDriverSha256': checks.digest(toolchain / cc),
        'compilerBinarySha256': checks.digest((toolchain / 'clang').resolve()),
        'goImage': checks.GO_IMAGE,
        'androidApiLinkInputs': {str(p.relative_to(ndk)): checks.digest(p)
          for p in (ndk / 'toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/x86_64-linux-android/26').iterdir()
          if p.name in {'crtbegin_dynamic.o', 'crtend_android.o', 'libc.so', 'libm.so', 'libdl.so', 'liblog.so'}},
        'tags': ['with_gvisor'],
        'CGO_ENABLED': 1,
        'GOOS': 'android',
        'GOARCH': 'amd64',
        'publishable': False,
    })
    checks.check_inputs(work)
    dist = checks.REPO / 'core-build/dist/stage8-controls'
    dist.mkdir(parents=True, exist_ok=True)
    destination = dist / path.name
    assert not destination.exists(), 'Do not replace previous control identity'
    shutil.copy2(path, destination)
    assert checks.digest(destination) == result['sha256']
    checks.save(folder / 'artifact.json', result)
    print(json.dumps(result, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('abi', choices=[*checks.ABIS, 'legacy-control-x86_64'])
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--ndk', type=Path, default=Path('/home/misha/Android/ndk/android-ndk-r29'))
    args = parser.parse_args()
    if args.abi == 'legacy-control-x86_64':
        build_legacy_control(args.work.resolve(), args.ndk)
    else:
        build(args.work.resolve(), args.abi, args.ndk)
