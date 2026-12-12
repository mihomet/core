#!/usr/bin/env python3
"""Local source/Go/NDK verification phases; invoke each through one outer flock."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile

REPO = Path(__file__).resolve().parents[1]
COMMIT = '4c0cb30a180a1c72339d0684acee0153c90ca3bb'
UPSTREAM = '0455d0d28c4526937380505153e65a843d8612e8'
PATCH_SHA = 'bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735'
GO_IMAGE = 'golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f'
ABIS = {'arm64-v8a': ('arm64', '', 'aarch64-linux-android26-clang'),
        'armeabi-v7a': ('arm', '7', 'armv7a-linux-androideabi26-clang'),
        'x86_64': ('amd64', '', 'x86_64-linux-android26-clang')}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def command(args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def source_files(source):
    return {str(p.relative_to(source)): digest(p) for p in sorted(source.rglob('*'))
            if p.is_file()}


def prepare(work, upstream):
    work.mkdir(parents=True, exist_ok=True)
    assert not (work / 'input.json').exists(), 'Do not replace frozen inputs'
    assert command(['git', '-C', str(REPO), 'rev-parse', 'HEAD']) == COMMIT
    patch = subprocess.check_output(['git', '-C', str(REPO), 'show',
                                     f'{COMMIT}:core-patch/mihomo-android-nonroot.patch'])
    assert len(patch) == 566235 and hashlib.sha256(patch).hexdigest() == PATCH_SHA
    (work / 'canonical.patch').write_bytes(patch)
    source = work / 'source'
    source.mkdir()
    archive = work / 'upstream.tar'
    with archive.open('wb') as target:
        subprocess.run(['git', '-C', str(upstream), 'archive', UPSTREAM], stdout=target, check=True)
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        assert all(not p.name.startswith('/') and '..' not in Path(p.name).parts for p in members)
        tar.extractall(source, filter='data')
    for extra in [['--check'], []]:
        subprocess.run(['git', '-C', str(source), 'apply', *extra, str(work / 'canonical.patch')], check=True)
    previous = Path('/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/outputs/core-stage5-xray-observatory')
    assert digest(previous / 'SHA256SUMS.json') == '4dee5eaded17b1276a0d888a055cc91e8384cb6cfdda8aee855b8af21ecf3526'
    stage5 = json.loads((previous / 'evidence/stage5-final-input.json').read_text())
    files = source_files(source)
    for path, sha in stage5['allPatchedPaths'].items():
        assert files[path] == sha, path
    for size in [317723, 442443]:
        name = 'accepted-stage4-prefix.patch' if size == 317723 else 'checkpoint-001-prefix.patch'
        assert patch[:size] == (previous / 'evidence' / name).read_bytes()
    save(work / 'source-files.json', files)
    save(work / 'input.json', {
        'acceptedCommit': COMMIT, 'upstreamCommit': UPSTREAM,
        'patchBytes': len(patch), 'patchSha256': PATCH_SHA,
        'archiveSha256': digest(archive), 'allSourceFiles': len(files),
        'sourceFilesSha256': digest(work / 'source-files.json'),
        'all89PatchedPathsExact': True, 'acceptedPrefixesExact': [317723, 442443, 566235],
        'stage5Evidence': str(previous), 'stage5ManifestSha256': digest(previous / 'SHA256SUMS.json'),
        'goImage': GO_IMAGE, 'buildTime': command(['git', '-C', str(upstream), 'show', '-s', '--format=%cI', UPSTREAM]),
        'localCandidateVersion': 'v1.19.34-local-stage6-4c0cb30', 'publishable': False,
    })
    print('Frozen accepted source:', len(files), 'files; 89 patched paths and prefixes exact', flush=True)


def check_inputs(work):
    data = json.loads((work / 'input.json').read_text())
    assert digest(work / 'canonical.patch') == PATCH_SHA
    assert digest(REPO / 'core-patch/mihomo-android-nonroot.patch') == PATCH_SHA
    assert digest(work / 'source-files.json') == data['sourceFilesSha256']
    assert source_files(work / 'source') == json.loads((work / 'source-files.json').read_text())
    return data


def container(work, phase, script, extra=(), timeout=3600):
    folder = work / phase
    folder.mkdir()
    name = 'mihomet-core6-' + phase.replace('_', '-') + '-' + str(os.getpid())
    args = ['docker', 'run', '--rm', '--init', '--name', name, '--cpus=2', '--memory=3g',
            '-v', f'{work}:/work', '-v', 'mihomet-core-gomodcache:/gomodcache',
            '-v', 'mihomet-core-gocache:/gocache',
            '-v', 'mihomet-core-v2ray-interop:/tmp/mihomo-vmess-interop',
            '-e', 'GOMODCACHE=/gomodcache', '-e', 'GOCACHE=/gocache',
            '-e', 'GOTOOLCHAIN=local', '-e', 'GOMAXPROCS=2', '-e', 'GOMEMLIMIT=2GiB',
            '-e', 'GOFLAGS=-p=2', *extra, '-w', '/work/source', GO_IMAGE, 'sh', '-ec', script]
    save(folder / 'command.json', {'argv': args, 'timeoutSeconds': timeout,
                                  'startedAt': datetime.datetime.now(datetime.timezone.utc).isoformat()})
    print('Started', phase, 'container', name, flush=True)
    try:
        with (folder / 'stdout.log').open('wb') as out, (folder / 'stderr.log').open('wb') as err:
            result = subprocess.run(args, stdout=out, stderr=err, timeout=timeout)
        code = result.returncode
    except subprocess.TimeoutExpired:
        subprocess.run(['docker', 'stop', '--time', '10', name], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        code = 124
    save(folder / 'process-result.json', {'exitCode': code, 'finishedAt': datetime.datetime.now(datetime.timezone.utc).isoformat()})
    return code


def summarize_go(folder, exit_code):
    packages, tests, outputs = {}, [], 0
    for line in (folder / 'stdout.log').read_text().splitlines():
        event = json.loads(line)
        action, package = event.get('Action'), event.get('Package')
        if action == 'output':
            outputs += 1
        if action in {'pass', 'fail', 'skip'}:
            item = {k: event[k] for k in ['Package', 'Test', 'Action', 'Elapsed'] if k in event}
            if 'Test' in event:
                tests.append(item)
            else:
                packages[package] = item
    report = {'exitCode': exit_code, 'packages': packages, 'tests': tests, 'outputEvents': outputs,
              'packageCounts': {action: sum(p['Action'] == action for p in packages.values()) for action in ['pass', 'fail', 'skip']},
              'testCounts': {action: sum(t['Action'] == action for t in tests) for action in ['pass', 'fail', 'skip']},
              'fullSuite': True, 'excludedTests': [], 'forcedCount': 1}
    save(folder / 'test-results.json', report)
    print(json.dumps({k: report[k] for k in ['exitCode', 'packageCounts', 'testCounts']}), flush=True)


def upstream_tests(work, phase):
    check_inputs(work)
    tags = '-tags with_gvisor' if phase == 'with_gvisor' else ''
    script = f'''go version >&2
    go env -json > /work/{phase}/go-env.json
    go list -m -json all > /work/{phase}/modules.json
    go test -mod=readonly -count=1 {tags} -p 2 -timeout=20m -json ./...'''
    code = container(work, phase, script)
    summarize_go(work / phase, code)
    check_inputs(work)
    raise SystemExit(code)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['prepare', 'ordinary', 'with_gvisor'])
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--upstream', type=Path, default=Path('/tmp/mihomo-upstream-1.19.34'))
    args = parser.parse_args()
    if args.phase == 'prepare':
        prepare(args.work.resolve(), args.upstream)
    else:
        upstream_tests(args.work.resolve(), args.phase)


if __name__ == '__main__':
    main()
