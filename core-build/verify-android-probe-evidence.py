#!/usr/bin/env python3
"""Assert the actual standalone Android records; declarations are not route proof."""
import argparse
import hashlib
import json
from pathlib import Path


def verify(work, api):
    phase = work / f'android-api{api}'
    data = json.loads((phase / 'guest-evidence/result.json').read_text())
    artifact = json.loads((work / 'build-x86_64/artifact.json').read_text())
    owner = json.loads((phase / 'owner.json').read_text())
    teardown = json.loads((phase / 'teardown.json').read_text())
    operations = json.loads((phase / 'adb-operations.json').read_text())
    records = data['records']
    assert data['exitCode'] == 0 and data['coreSha256'] == artifact['sha256']
    assert data['goOS'] == 'android' and data['goArch'] == 'amd64' and data['uid'] == 2000
    assert data['version'] == artifact['version']
    assert records[-1]['case'] == 'PASS' and records[-1]['allOwnedCoreProcessesReaped']
    assert not any(r['case'] in {'FAIL', 'emergency-child-reap'} for r in records)
    for row in operations:
        assert row['argv'][1:3] == ['-s', owner['serial']]
        assert row['ownedPID'] == owner['pid'] and row['ownedStartTicks'] == owner['startTicks']
    assert teardown['normalEmulatorConsoleShutdown'] and teardown['reaped'] and teardown['exitCode'] == 0
    starts = [r for r in records if r['case'].endswith('-start')]
    stops = [r for r in records if r['case'].endswith('-stop')]
    assert starts and len(starts) == len(stops)
    assert {r['pid'] for r in starts} == {r['pid'] for r in stops}
    for row in starts:
        assert row['mappedExecutableSha256'] == artifact['sha256']
    for row in stops:
        assert row['exitCode'] == 0 and row['reaped'] and row['waitError'] == '<nil>'
    routes = [r for r in records if r['case'].endswith('-routes')]
    assert len(routes) == 8, routes
    for row in routes:
        assert row['actualCoreTCP'] and row['actualCoreUDP']
        if row['expectedPrimary']:
            assert row['primaryTCPDelta'] > 0 and row['primaryUDPDelta'] > 0, row
        else:
            assert row['primaryTCPDelta'] == 0 and row['primaryUDPDelta'] == 0, row
            assert row['fallbackTCPDelta'] > 0 and row['fallbackUDPDelta'] > 0, row
        assert row['tcpEchoDelta'] == row['primaryTCPDelta'] + row['fallbackTCPDelta'] + row['directTCPDelta']
        assert row['udpEchoDelta'] == row['primaryUDPDelta'] + row['fallbackUDPDelta'] + row['directUDPDelta']
        if row['mixedL3L7']:
            assert row['directTCPDelta'] > 0 and row['directUDPDelta'] > 0, row
    by_name = {r['case']: r for r in records}
    assert by_name['basic-get-no-drain-measurements']['bodyCancelledDelta'] > 0
    assert by_name['burst-get-body-timeout-measurements']['bodyCancelledDelta'] > 0
    assert by_name['default-ca-rejects-fixture-measurements']['serverTLSErrorsDelta'] > 0
    for row in records:
        if row['case'].endswith('-measurements'):
            assert row['measurementTCPDelta'] > 0
    fixture = json.loads((phase / 'guest-evidence/loopback-fixture-evidence.json').read_text())
    assert fixture['dnsQueries'] > 0 and fixture['defaultTLSVerificationNeverDisabled']
    assert any('bad certificate' in error or 'unknown certificate' in error for error in fixture['serverTLSErrors'])
    assert by_name['tun-no-package-filters']['productionPatchExecuted']
    assert by_name['tun-package-filter-required']['packageFiltersRemainError']
    rejections = [r for r in records if r['case'].endswith('-rejected-update')]
    assert len(rejections) == len(routes)
    for row in rejections:
        message = row['response']['message']
        assert row['status'] == 400 and message == 'required-capabilities[0]: unsupported capability'
        assert row['liveTCP'] and row['liveUDP']
        name = row['case'].removesuffix('-rejected-update')
        assert Path(row['path']).parent.name == name + '-home'
        assert (phase / 'guest-evidence' / (name + '-home') / 'bad-update.yaml').is_file()
    legacy = [r for r in records if r['case'].endswith('-legacy-after-reload')]
    assert len(legacy) == len(routes) and all(r['actualLegacyTCP'] and r['actualLegacyUDP'] for r in legacy)
    result = {'result': 'PASS actual Android standalone scope', 'api': api,
              'binarySha256': artifact['sha256'], 'serial': owner['serial'],
              'actualMappedCoreStarts': len(starts), 'normalCoreExitZero': len(stops),
              'perCaseRoutes': routes, 'allAdbOperationsExplicitOwnedSerial': len(operations),
              'normalEmulatorExitZero': True, 'fullAppOrTunDatapathClaim': False,
              'recordsSha256': hashlib.sha256((phase / 'guest-evidence/result.json').read_bytes()).hexdigest()}
    (phase / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('api', type=int, choices=[26, 35])
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    verify(args.work, args.api)
