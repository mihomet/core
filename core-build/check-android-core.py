#!/usr/bin/env python3
"""Local source/Go/NDK verification phases; invoke each through one outer flock."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

REPO = Path(__file__).resolve().parents[1]
STAGE7_COMMIT = 'da129c995a877b64ec12f7d5c2b74044b16607c9'
UPSTREAM = '0455d0d28c4526937380505153e65a843d8612e8'
PATCH_SHA = '59f4a8485cf6fbef98c4acd13749395b8cde72a81a65833622f58636e1915553'
PATCH_BYTES = 688137
ACCEPTED_PREFIX_BYTES = 566235
ACCEPTED_PREFIX_SHA = 'bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735'
STAGE7_BUNDLE = Path('/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/outputs/core-stage7-semantic-identity')
STAGE7_MANIFEST_SHA = 'b1a79bc1a8e2ed92d4451d9d04068b3fcb1c7ecc4ca30fbdd2db347307b50783'
STAGE7_READBACK_SHA = '211fa69601f310a775707aee6c5886f822f4b7cd3e42c0bed1430f806b531b8c'
STAGE6_BUNDLE = Path('/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/outputs/core-stage6-android-verification')
STAGE6_MANIFEST_SHA = 'f2bf5d210cedd08379517499a6e7f0a7ee12dcbc27a8fe819bcc0850d843bbd4'
STAGE5_BUNDLE = Path('/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/outputs/core-stage5-xray-observatory')
STAGE5_MANIFEST_SHA = '4dee5eaded17b1276a0d888a055cc91e8384cb6cfdda8aee855b8af21ecf3526'
GO_IMAGE = 'golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f'
LOCAL_CANDIDATE_VERSION = 'v1.19.34-local-stage8-da129c9'
BUILD_TIME = '2026-11-11T13:53:39+08:00'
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


def verify_manifest(root, expected):
    manifest = root / 'SHA256SUMS.json'
    assert digest(manifest) == expected, str(manifest)
    raw = manifest.read_bytes()

    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            assert key not in result, ('duplicate checksum path', key)
            result[key] = value
        return result

    checksums = json.loads(raw, object_pairs_hook=unique_pairs)
    assert type(checksums) is dict and checksums
    listed = set(checksums)
    actual = set()
    for path in root.rglob('*'):
        assert not path.is_symlink(), ('bundle symlink', str(path))
        if path.is_file() and path != manifest:
            actual.add(path.relative_to(root).as_posix())
    assert actual == listed, ('bundle manifest path set differs', sorted(actual - listed)[:5], sorted(listed - actual)[:5])
    assert manifest.stat().st_mode & 0o222 == 0, ('writable manifest', str(manifest))
    for relative, expected_hash in checksums.items():
        relative_path = Path(relative)
        assert not relative_path.is_absolute() and '..' not in relative_path.parts and relative_path.as_posix() == relative
        path = root / relative_path
        assert path.is_file() and digest(path) == expected_hash, ('bundle payload digest mismatch', relative)
        assert path.stat().st_mode & 0o222 == 0, ('writable bundle payload', relative)
    for path in [root, *[p for p in root.rglob('*') if p.is_dir()]]:
        assert path.stat().st_mode & 0o222 == 0, ('writable bundle directory', str(path))
    return {'manifestSha256': expected, 'payloadFilesVerified': len(actual),
            'allPayloadHashesMatch': True, 'allPayloadFilesReadOnly': True,
            'allDirectoriesReadOnly': True}


def prepare(work, upstream):
    work.mkdir(parents=True, exist_ok=False)
    assert not (work / 'input.json').exists(), 'Do not replace frozen inputs'
    assert command(['git', '-C', str(REPO), 'rev-parse', f'{STAGE7_COMMIT}^{{commit}}']) == STAGE7_COMMIT
    assert command(['git', '-C', str(upstream), 'rev-parse', 'HEAD']) == UPSTREAM
    patch = subprocess.check_output(['git', '-C', str(REPO), 'show',
                                     f'{STAGE7_COMMIT}:core-patch/mihomo-android-nonroot.patch'])
    assert len(patch) == PATCH_BYTES and hashlib.sha256(patch).hexdigest() == PATCH_SHA
    assert digest(REPO / 'core-patch/mihomo-android-nonroot.patch') == PATCH_SHA
    (work / 'canonical.patch').write_bytes(patch)

    stage5_readback = verify_manifest(STAGE5_BUNDLE, STAGE5_MANIFEST_SHA)
    stage6_readback = verify_manifest(STAGE6_BUNDLE, STAGE6_MANIFEST_SHA)
    stage7_readback = verify_manifest(STAGE7_BUNDLE, STAGE7_MANIFEST_SHA)
    stage7_readback_path = STAGE7_BUNDLE.parent / 'core-stage7-semantic-identity-readback.json'
    assert digest(stage7_readback_path) == STAGE7_READBACK_SHA
    stage7_readback = json.loads(stage7_readback_path.read_text())
    assert stage7_readback['result'] == 'PASS'
    assert stage7_readback['manifestSha256'] == STAGE7_MANIFEST_SHA
    assert stage7_readback['commit'] == STAGE7_COMMIT
    assert stage7_readback['canonicalSha256'] == PATCH_SHA
    stage7_binding_path = STAGE7_BUNDLE / 'source/stage7-final-build-binding.json'
    stage7_inputs_path = STAGE7_BUNDLE / 'source/stage7-source-inputs.json'
    stage7_source_readback_path = STAGE7_BUNDLE / 'source/source-readback.json'
    stage7_binding = json.loads(stage7_binding_path.read_text())
    stage7_inputs = json.loads(stage7_inputs_path.read_text())
    stage7_source_readback = json.loads(stage7_source_readback_path.read_text())
    assert stage7_binding['canonical']['bytes'] == PATCH_BYTES
    assert stage7_binding['canonical']['acceptedPrefixBytes'] == ACCEPTED_PREFIX_BYTES
    assert stage7_binding['canonical']['acceptedPrefixSha256'] == ACCEPTED_PREFIX_SHA
    assert stage7_binding['executedSource']['sourceFiles'] == 1142
    assert stage7_inputs['patchSha256'] == PATCH_SHA and len(stage7_inputs['sourceFiles']) == 1142
    assert digest(stage7_inputs_path) == stage7_binding['executedSource']['inputMapSha256']
    assert digest(stage7_source_readback_path) == stage7_binding['executedSource']['readbackSha256']
    assert stage7_source_readback['result'] == 'PASS'
    assert stage7_source_readback['canonicalSha256'] == PATCH_SHA
    assert stage7_source_readback['acceptedPrefixSha256'] == ACCEPTED_PREFIX_SHA

    archive = work / 'upstream.tar'
    archive_bytes = (STAGE7_BUNDLE / 'source/upstream-0455d0d.tar').read_bytes()
    archive_sha = hashlib.sha256(archive_bytes).hexdigest()
    assert archive_sha == stage7_source_readback['upstreamArchiveSha256']
    assert archive_sha == stage7_binding['executedSource']['baseArchiveSha256']
    archive.write_bytes(archive_bytes)
    source = work / 'source'
    source.mkdir()
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        assert all(not p.name.startswith('/') and '..' not in Path(p.name).parts for p in members)
        tar.extractall(source, filter='data')
    for extra in [['--check'], []]:
        subprocess.run(['git', '-C', str(source), 'apply', *extra, str(work / 'canonical.patch')], check=True)
    files = source_files(source)
    assert files == stage7_inputs['sourceFiles'], 'fresh stage7 patch application differs from accepted stage7 source map'
    previous = STAGE5_BUNDLE
    for size in [317723, 442443, ACCEPTED_PREFIX_BYTES]:
        name = 'accepted-stage4-prefix.patch' if size == 317723 else 'checkpoint-001-prefix.patch'
        if size == ACCEPTED_PREFIX_BYTES:
            assert patch[:size] == (previous / 'mihomo-android-nonroot.patch').read_bytes()
        else:
            assert patch[:size] == (previous / 'evidence' / name).read_bytes()

    # The old semantic control is rebuilt from the exact accepted prefix with
    # the same synthetic version as the stage8 executable. This is an explicit
    # test control, never one of the three new ABI artifacts.
    legacy_patch = work / 'legacy-prefix.patch'
    legacy_bytes = patch[:ACCEPTED_PREFIX_BYTES]
    assert hashlib.sha256(legacy_bytes).hexdigest() == ACCEPTED_PREFIX_SHA
    legacy_patch.write_bytes(legacy_bytes)
    legacy = work / 'legacy/source'
    legacy.mkdir(parents=True)
    with tarfile.open(archive) as tar:
        tar.extractall(legacy, filter='data')
    subprocess.run(['git', '-C', str(legacy), 'apply', '--check', str(legacy_patch)], check=True)
    subprocess.run(['git', '-C', str(legacy), 'apply', str(legacy_patch)], check=True)
    legacy_files = source_files(legacy)
    stage6_archives = json.loads((STAGE6_BUNDLE / 'archive-members.json').read_text())
    stage6_patch_source = stage6_archives['patched-source.tar']['fileMembers']
    assert legacy_files == stage6_patch_source, 'stage7 accepted prefix differs from stage6 patched-source archive'
    assert len(legacy_files) == 1114
    save(work / 'legacy/source-files.json', legacy_files)
    copy_stage7 = work / 'stage7-source-inputs.json'
    shutil.copyfile(STAGE7_BUNDLE / 'source/stage7-source-inputs.json', copy_stage7)
    save(work / 'source-files.json', files)
    save(work / 'input.json', {
        'stage7Commit': STAGE7_COMMIT, 'upstreamCommit': UPSTREAM,
        'patchBytes': len(patch), 'patchSha256': PATCH_SHA,
        'archiveSha256': digest(archive), 'allSourceFiles': len(files),
        'sourceFilesSha256': digest(work / 'source-files.json'),
        'stage7SourceInputsSha256': digest(copy_stage7),
        'allStage7SourcesExact': True,
        'acceptedPrefixBytes': ACCEPTED_PREFIX_BYTES,
        'acceptedPrefixSha256': ACCEPTED_PREFIX_SHA,
        'legacyControlSourceFiles': len(legacy_files),
        'legacyControlSourceFilesSha256': digest(work / 'legacy/source-files.json'),
        'stage5Bundle': str(STAGE5_BUNDLE), 'stage5ManifestSha256': digest(STAGE5_BUNDLE / 'SHA256SUMS.json'),
        'stage5PayloadReadback': stage5_readback,
        'stage6Bundle': str(STAGE6_BUNDLE), 'stage6ManifestSha256': digest(STAGE6_BUNDLE / 'SHA256SUMS.json'),
        'stage6PayloadReadback': stage6_readback,
        'stage7Bundle': str(STAGE7_BUNDLE), 'stage7ManifestSha256': digest(STAGE7_BUNDLE / 'SHA256SUMS.json'),
        'stage7PayloadReadback': stage7_readback,
        'goImage': GO_IMAGE, 'buildTime': command(['git', '-C', str(upstream), 'show', '-s', '--format=%cI', UPSTREAM]),
        'localCandidateVersion': LOCAL_CANDIDATE_VERSION, 'capability': 'mihomet.least-load.scoped-subjects',
        'capabilityRevision': 1, 'publishable': False,
    })
    print('Frozen stage8 source:', len(files), 'stage7 files;', len(legacy_files), 'same-version legacy-control files; exact stage7 prefix and bundles bound', flush=True)


def check_inputs(work):
    data = json.loads((work / 'input.json').read_text())
    assert digest(work / 'canonical.patch') == PATCH_SHA
    assert digest(REPO / 'core-patch/mihomo-android-nonroot.patch') == PATCH_SHA
    assert digest(work / 'source-files.json') == data['sourceFilesSha256']
    assert source_files(work / 'source') == json.loads((work / 'source-files.json').read_text())
    assert digest(work / 'stage7-source-inputs.json') == data['stage7SourceInputsSha256']
    assert source_files(work / 'legacy/source') == json.loads((work / 'legacy/source-files.json').read_text())
    assert digest(work / 'legacy/source-files.json') == data['legacyControlSourceFilesSha256']
    assert digest(STAGE5_BUNDLE / 'SHA256SUMS.json') == data['stage5ManifestSha256']
    assert digest(STAGE6_BUNDLE / 'SHA256SUMS.json') == data['stage6ManifestSha256']
    assert digest(STAGE7_BUNDLE / 'SHA256SUMS.json') == data['stage7ManifestSha256']
    return data


def container(work, phase, script, extra=(), timeout=3600, source_dir='source'):
    folder = work / phase
    folder.mkdir()
    name = 'mihomet-core8-' + phase.replace('_', '-') + '-' + str(os.getpid())
    args = ['docker', 'run', '--rm', '--init', '--name', name, '--cpus=2', '--memory=3g',
            '-v', f'{work}:/work', '-v', 'mihomet-core-gomodcache:/gomodcache',
            '-v', 'mihomet-core-gocache:/gocache',
            '-v', 'mihomet-core-v2ray-interop:/tmp/mihomo-vmess-interop',
            '-e', 'GOMODCACHE=/gomodcache', '-e', 'GOCACHE=/gocache',
            '-e', 'GOTOOLCHAIN=local', '-e', 'GOMAXPROCS=2', '-e', 'GOMEMLIMIT=2GiB',
            '-e', 'GOFLAGS=-p=2', *extra, '-w', f'/work/{source_dir}', GO_IMAGE, 'sh', '-ec', script]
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
