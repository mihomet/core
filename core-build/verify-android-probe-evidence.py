#!/usr/bin/env python3
"""Assert actual stage8 standalone Android records; declarations are not route proof."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

runner_spec = importlib.util.spec_from_file_location(
    'stage8_emulator_runner', Path(__file__).with_name('check-android-emulator.py'))
runner = importlib.util.module_from_spec(runner_spec)
runner_spec.loader.exec_module(runner)

CAPABILITIES = {
    'mihomet.least-load.native-bounded-burst',
    'mihomet.reality.mldsa65-verify',
    'mihomet.least-load.xray-observatory-finite',
    'mihomet.least-load.scoped-subjects',
}


def verify_network_isolation(isolation, operations):
    assert isolation['api'] == 35
    assert isolation['wifiDisabled'] and isolation['wifiStateReadback'] == '0'
    assert isolation['allConfiguredProbeAndProxyEndpointsUseOwnedLoopbackFixtures']
    wifi_ops = [r for r in operations if r['argv'][-1] == 'svc wifi disable']
    service_ops = [r for r in operations if r['argv'][-1] == 'service list']
    data_ops = [r for r in operations if r['argv'][-1] == 'svc data disable']
    assert len(wifi_ops) == len(service_ops) == 1
    assert wifi_ops[0]['exitCode'] == service_ops[0]['exitCode'] == 0
    service_text = service_ops[0]['stdout']
    detected_phone = runner.phone_service_present(service_text)
    assert isolation['phoneServicePresent'] is detected_phone
    assert isolation['serviceListSha256'] == hashlib.sha256(service_text.encode()).hexdigest()
    if detected_phone:
        assert isolation['cellularDataControl'] == 'disabled'
        assert len(data_ops) == 1 and data_ops[0]['exitCode'] == 0
    else:
        assert isolation['cellularDataControl'] == 'unavailable-no-phone-service'
        assert not data_ops


def verify(work, api):
    phase = work / f'android-api{api}'
    data_path = phase / 'guest-evidence/result.json'
    data = json.loads(data_path.read_text())
    artifact = json.loads((work / 'build-x86_64/artifact.json').read_text())
    legacy = json.loads((work / 'legacy-control-x86_64/artifact.json').read_text())
    owner = json.loads((phase / 'owner.json').read_text())
    teardown = json.loads((phase / 'teardown.json').read_text())
    operations = json.loads((phase / 'adb-operations.json').read_text())
    records = data['records']
    assert data['exitCode'] == 0 and data['coreSha256'] == artifact['sha256']
    assert data['legacyControlSha256'] == legacy['sha256']
    assert data['goOS'] == 'android' and data['goArch'] == 'amd64' and data['uid'] == 2000
    assert data['version'] == artifact['version'] == legacy['version']
    assert artifact['sha256'] != legacy['sha256']
    assert data['selectedPath'] == owner['guestDirectory'] + '/core'
    caps = data['capabilities']
    assert caps['version'] == artifact['version'] and caps['schemaVersion'] == 1
    cap_rows = caps['capabilities']
    assert {row['id'] for row in cap_rows} == CAPABILITIES
    assert len(cap_rows) == len(CAPABILITIES) and all(row['revision'] == 1 for row in cap_rows)
    assert records[-1]['case'] == 'PASS' and records[-1]['allOwnedCoreProcessesReaped']
    assert not any(r['case'] in {'FAIL', 'emergency-child-reap'} for r in records)
    for row in operations:
        assert row['argv'][1:3] == ['-s', owner['serial']]
        assert row['ownedPID'] == owner['pid'] and row['ownedStartTicks'] == owner['startTicks']
    if api == 35:
        isolation = json.loads((phase / 'network-isolation.json').read_text())
        verify_network_isolation(isolation, operations)
    assert teardown['normalEmulatorConsoleShutdown'] and teardown['reaped'] and teardown['exitCode'] == 0
    starts = [r for r in records if r['case'].endswith('-start')]
    stops = [r for r in records if r['case'].endswith('-stop')]
    assert starts and len(starts) == len(stops)
    assert {r['pid'] for r in starts} == {r['pid'] for r in stops}
    for row in starts:
        assert row['mappedExecutableSha256'] == artifact['sha256']
    for row in stops:
        assert row['exitCode'] == 0 and row['reaped'] and row['waitError'] == '<nil>'

    selected = [r for r in records if r['case'].endswith('-selected-image')]
    expected_selection = [
        ('selected-old-new-old-0-selected-image', legacy['sha256'], False),
        ('selected-old-new-old-1-selected-image', artifact['sha256'], True),
        ('selected-old-new-old-2-selected-image', legacy['sha256'], False),
        ('selected-new-old-new-0-selected-image', artifact['sha256'], True),
        ('selected-new-old-new-1-selected-image', legacy['sha256'], False),
        ('selected-new-old-new-2-selected-image', artifact['sha256'], True),
    ]
    assert [(r['case'], r['sha256'], r['scopedSubjectsRevision1']) for r in selected] == expected_selection
    for name, _, new_image in expected_selection:
        prefix = name.removesuffix('-selected-image')
        mapped = next(r for r in records if r['case'] == prefix + '-mapped-admission')
        legacy_admission = next(r for r in records if r['case'] == prefix + '-legacy-admission')
        assert mapped['reaped'] and (mapped['exitCode'] == 0) == new_image
        assert legacy_admission['reaped'] and legacy_admission['exitCode'] == 0
    summary = next(r for r in records if r['case'] == 'selected-capability-admission')
    assert summary['samePath'] and summary['sameVersion']
    assert summary['oldNewOld'] == [False, True, False]
    assert summary['newOldNew'] == [True, False, True]
    for name in ['new-unknown-requirement', 'new-future-scoped-revision',
                 'new-duplicate-requirement', 'new-requirement-schema',
                 'mapping-missing-scoped-admission', 'mapping-missing-finite-admission',
                 'mapping-requires-optin-admission']:
        row = next(r for r in records if r['case'] in {name, name + '-admission'})
        assert row['reaped'] and row['exitCode'] not in (0, 124), row
    standalone = next(r for r in records if r['case'] == 'scoped-only-no-mapping-admission')
    assert standalone['reaped'] and standalone['exitCode'] == 0
    for name, admitted, diagnostic in [
        ('scoped-direct-reject-positive', True, ''),
        ('scoped-ambiguous-runtime-alias-rejected', False,
         'each runtime adapter must represent exactly one original tag'),
        ('scoped-duplicate-original-tag-rejected', False,
         'invalid or duplicate original tag/runtime name'),
        ('scoped-expanded-group-target-rejected', False,
         'unresolved runtime adapter in initial membership'),
        ('scoped-multiuser-expansion-rejected', False, 'unknown field \\"users\\"'),
        ('scoped-endpoint-expansion-rejected', False, 'unknown field \\"endpoints\\"'),
    ]:
        scoped_rows = [r for r in records if r['case'] == name]
        row = next(r for r in scoped_rows if 'accepted' in r)
        process = next(r for r in scoped_rows if 'reaped' in r)
        assert row['accepted'] is admitted and row['networkStarted'] is False and row['errorMatched'] is True
        assert row['expectedError'] == diagnostic
        assert row['networkRequestDelta'] == 0, row
        if diagnostic:
            assert diagnostic in row['diagnostics'], row
        assert process['exitCode'] == row['exitCode']
        assert (row['exitCode'] == 0) is admitted and process['reaped'], row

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

    for name, expected_adapter in [('semantic-scope-a-tcp-udp', 'primary'),
                                   ('semantic-scope-b-tcp-udp', 'alternate')]:
        row = next(r for r in records if r['case'] == name)
        assert row['expectedAdapter'] == expected_adapter
        assert row['actualReturnedAdapterProvedByDistinctOwnedRelay']
        assert row['tcpEchoDelta'] == row['udpEchoDelta'] == 2
        deltas = row['perAdapterTCPUDPDelta']
        assert deltas[expected_adapter][0] == deltas[expected_adapter][1] == 2
        for label, delta in deltas.items():
            if label != expected_adapter:
                assert delta == [0, 0], (name, label, delta)
    fallback = next(r for r in records if r['case'] == 'semantic-explicit-fallback')
    assert fallback['primaryTCPDelta'] == fallback['primaryUDPDelta'] == 0
    assert fallback['alternateTCPDelta'] == fallback['alternateUDPDelta'] == 0
    assert fallback['fallbackTCPDelta'] == fallback['fallbackUDPDelta'] == 2
    assert fallback['controlledEchoTCPDelta'] == fallback['controlledEchoUDPDelta'] == 2

    replacement = next(r for r in records if r['case'] == 'semantic-same-name-replacement')
    assert replacement['reloadStatus'] == 204
    assert replacement['runtimeNamePreserved'] == 'stable runtime Ω'
    assert replacement['oldSemanticTag'] != replacement['newSemanticTag']
    assert replacement['newEndpointProbeObserved'] and replacement['applicationTCPUDPOnReplacement']
    assert replacement['retiredOldEndpointProbeDeltaAfterReload'] == 0
    removed = next(r for r in records if r['case'] == 'semantic-observer-removed')
    assert removed['reloadStatus'] == 204 and removed['lastLeaseRetired']
    assert removed['replacementProbeDeltaAfterRemoval'] == 0
    direct_reject = next(r for r in records if r['case'] == 'semantic-direct-reject-runtime')
    assert set(direct_reject['runtimeMembers']) == {'named direct A', 'named direct B', 'named reject'}
    assert direct_reject['directHTTPMeasurements'] >= 2
    assert direct_reject['controlledEchoTCPDelta'] == direct_reject['controlledEchoUDPDelta'] == 2
    assert direct_reject['fallbackTCPDelta'] == direct_reject['fallbackUDPDelta'] == 0
    assert direct_reject['directSubjectsRemainDistinct'] and direct_reject['rejectSubjectDoesNotReceiveApplicationTraffic']

    by_name = {r['case']: r for r in records}
    assert by_name['basic-get-no-drain-measurements']['bodyCancelledDelta'] > 0
    assert by_name['burst-get-body-timeout-measurements']['bodyCancelledDelta'] > 0
    assert by_name['default-ca-rejects-fixture-measurements']['serverTLSErrorsDelta'] > 0
    for row in records:
        if row['case'].endswith('-measurements'):
            assert row['measurementTCPDelta'] > 0
    runtime_fixture = json.loads((phase / 'guest-evidence/loopback-runtime-evidence.json').read_text())
    semantic_fixture = json.loads((phase / 'guest-evidence/loopback-semantic-evidence.json').read_text())
    assert runtime_fixture['dnsQueries'] > 0 and runtime_fixture['defaultTLSVerificationNeverDisabled']
    assert semantic_fixture['defaultTLSVerificationNeverDisabled']
    assert any('bad certificate' in error or 'unknown certificate' in error
               for error in runtime_fixture['serverTLSErrors'])
    assert by_name['tun-no-package-filters']['productionPatchExecuted']
    assert by_name['tun-package-filter-required']['packageFiltersRemainError']
    route_names = {r['case'].removesuffix('-routes') for r in routes}
    rejections = [r for r in records if r['case'].endswith('-rejected-update')
                 and r['case'].removesuffix('-rejected-update') in route_names]
    assert len(rejections) == len(routes)
    for row in rejections:
        message = row['response']['message']
        assert row['status'] == 400 and message == 'required-capabilities[0]: unsupported capability'
        assert row['liveTCP'] and row['liveUDP']
        name = row['case'].removesuffix('-rejected-update')
        assert Path(row['path']).parent.name == name + '-home'
        assert (phase / 'guest-evidence' / (name + '-home') / 'bad-update.yaml').is_file()
    semantic_rejection = by_name['semantic-same-name-rejected-update']
    assert semantic_rejection['status'] == 400
    assert semantic_rejection['response']['message'] == 'required-capabilities[1]: unsupported contract revision'
    assert semantic_rejection['oldRouteStillCarriesTCPUDP']
    legacy_routes = [r for r in records if r['case'].endswith('-legacy-after-reload')]
    assert len(legacy_routes) == len(routes) and all(r['actualLegacyTCP'] and r['actualLegacyUDP'] for r in legacy_routes)
    result = {'result': 'PASS actual Android standalone scope', 'api': api,
              'binarySha256': artifact['sha256'], 'legacyControlSha256': legacy['sha256'],
              'version': artifact['version'], 'serial': owner['serial'],
              'actualMappedCoreStarts': len(starts), 'normalCoreExitZero': len(stops),
              'perCaseRoutes': routes, 'semanticRoutes': [
                  next(r for r in records if r['case'] == name)
                  for name in ['semantic-scope-a-tcp-udp', 'semantic-scope-b-tcp-udp']],
              'allAdbOperationsExplicitOwnedSerial': len(operations),
              'normalEmulatorExitZero': True, 'fullAppOrTunDatapathClaim': False,
              'recordsSha256': hashlib.sha256(data_path.read_bytes()).hexdigest()}
    (phase / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('api', type=int, choices=[26, 35])
    parser.add_argument('--work', required=True, type=Path)
    args = parser.parse_args()
    verify(args.work, args.api)
