"""Verification-runner negative controls; no ADB or emulator is started here."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import hashlib

ROOT = Path(__file__).parent
spec = importlib.util.spec_from_file_location('android_emulator_check', ROOT / 'check-android-emulator.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
core_spec = importlib.util.spec_from_file_location('android_core_check', ROOT / 'check-android-core.py')
core_runner = importlib.util.module_from_spec(core_spec)
core_spec.loader.exec_module(core_runner)
verify_spec = importlib.util.spec_from_file_location('android_probe_evidence_verifier', ROOT / 'verify-android-probe-evidence.py')
evidence_verifier = importlib.util.module_from_spec(verify_spec)
verify_spec.loader.exec_module(evidence_verifier)


class AndroidRunnerChecks(unittest.TestCase):
    def test_phone_service_detection_is_exact(self):
        self.assertTrue(runner.phone_service_present('Found 2 services:\n7 phone: [android.telephony.ITelephony]\n'))
        self.assertTrue(runner.phone_service_present('[7] phone: [android.telephony.ITelephony]\n'))
        self.assertTrue(runner.phone_service_present('207\tphone: [com.android.internal.telephony.ITelephony]\n'))
        self.assertFalse(runner.phone_service_present('Found 2 services:\n7 iphonesubinfo: [android.telephony.ISub]'))
        self.assertFalse(runner.phone_service_present('Found 2 services:\n8 activity: [android.app.IActivityManager]'))

    def test_api35_network_isolation_accepts_both_raw_phone_service_branches(self):
        def adb(command, stdout='', exit_code=0):
            return {'argv': ['adb', '-s', 'emulator-test', 'shell', command],
                    'stdout': stdout, 'exitCode': exit_code}

        def summary(service_text, phone, cellular, wifi='0'):
            return {'api': 35, 'wifiDisabled': True, 'wifiStateReadback': wifi,
                    'phoneServicePresent': phone, 'cellularDataControl': cellular,
                    'serviceListSha256': hashlib.sha256(service_text.encode()).hexdigest(),
                    'allConfiguredProbeAndProxyEndpointsUseOwnedLoopbackFixtures': True}

        phone_services = 'Found 2 services:\n7 phone: [android.telephony.ITelephony]\n'
        no_phone_services = 'Found 2 services:\n8 activity: [android.app.IActivityManager]\n'
        evidence_verifier.verify_network_isolation(
            summary(phone_services, True, 'disabled'),
            [adb('svc wifi disable'), adb('service list', phone_services), adb('svc data disable')])
        evidence_verifier.verify_network_isolation(
            summary(no_phone_services, False, 'unavailable-no-phone-service'),
            [adb('svc wifi disable'), adb('service list', no_phone_services)])

    def test_api35_network_isolation_rejects_raw_proof_mismatches(self):
        def adb(command, stdout='', exit_code=0):
            return {'argv': ['adb', '-s', 'emulator-test', 'shell', command],
                    'stdout': stdout, 'exitCode': exit_code}

        phone_services = 'Found 1 services:\n7 phone: [android.telephony.ITelephony]\n'
        no_phone_services = 'Found 1 services:\n8 activity: [android.app.IActivityManager]\n'
        def summary(service_text, phone, cellular, wifi='0'):
            return {'api': 35, 'wifiDisabled': True, 'wifiStateReadback': wifi,
                    'phoneServicePresent': phone, 'cellularDataControl': cellular,
                    'serviceListSha256': hashlib.sha256(service_text.encode()).hexdigest(),
                    'allConfiguredProbeAndProxyEndpointsUseOwnedLoopbackFixtures': True}

        base = [adb('svc wifi disable'), adb('service list', phone_services)]
        for label, evidence, operations in [
            ('declared service disagreement', summary(phone_services, False, 'unavailable-no-phone-service'), base),
            ('service list digest disagreement', {**summary(phone_services, True, 'disabled'), 'serviceListSha256': '0' * 64}, base + [adb('svc data disable')]),
            ('failed data disable', summary(phone_services, True, 'disabled'), base + [adb('svc data disable', exit_code=20)]),
            ('unexpected data disable', summary(no_phone_services, False, 'unavailable-no-phone-service'),
             [adb('svc wifi disable'), adb('service list', no_phone_services), adb('svc data disable')]),
            ('wifi readback', summary(phone_services, True, 'disabled', wifi='1'), base + [adb('svc data disable')]),
        ]:
            with self.subTest(label=label), self.assertRaises(AssertionError):
                evidence_verifier.verify_network_isolation(evidence, operations)

    def test_android_phase_rejects_missing_executables_before_avd(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                runner.validate_probe_inputs(Path(folder))

    def test_android_phase_accepts_only_fully_bound_candidate_control_and_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            data = {
                'localCandidateVersion': 'v1.19.34-local-stage8-test000',
                'patchSha256': 'patch-sha',
                'sourceFilesSha256': 'candidate-source-sha',
                'acceptedPrefixSha256': 'prefix-sha',
                'legacyControlSourceFilesSha256': 'legacy-source-sha',
            }
            (work / 'input.json').write_text(json.dumps(data))
            candidate_dir = work / 'build-x86_64'
            legacy_dir = work / 'legacy-control-x86_64'
            probe_dir = work / 'build-probe'
            probe_source = work / 'probe-source'
            for directory in [candidate_dir, legacy_dir, probe_dir, probe_source]:
                directory.mkdir()

            candidate_bytes, legacy_bytes, probe_bytes = b'candidate', b'legacy', b'probe'
            (candidate_dir / 'libmihomo-x86_64.so').write_bytes(candidate_bytes)
            (legacy_dir / 'libmihomo-legacy-x86_64.so').write_bytes(legacy_bytes)
            (probe_dir / 'android-core-probe').write_bytes(probe_bytes)
            probe_files = core_runner.source_files(ROOT / 'android-probe')
            for source in (ROOT / 'android-probe').glob('*.go'):
                (probe_source / source.name).write_bytes(source.read_bytes())

            (candidate_dir / 'artifact.json').write_text(json.dumps({
                'sha256': hashlib.sha256(candidate_bytes).hexdigest(),
                'version': data['localCandidateVersion'],
                'patchSha256': data['patchSha256'],
                'sourceFilesSha256': data['sourceFilesSha256'],
            }))
            (legacy_dir / 'artifact.json').write_text(json.dumps({
                'sha256': hashlib.sha256(legacy_bytes).hexdigest(),
                'version': data['localCandidateVersion'],
                'sourcePatchSha256': data['acceptedPrefixSha256'],
                'legacySourceFilesSha256': data['legacyControlSourceFilesSha256'],
            }))
            (probe_dir / 'provenance.json').write_text(json.dumps({
                'sha256': hashlib.sha256(probe_bytes).hexdigest(),
                'sourceFiles': probe_files,
            }))

            result = runner.validate_probe_inputs(work)
            self.assertEqual(result['candidateSha256'], hashlib.sha256(candidate_bytes).hexdigest())
            self.assertEqual(result['legacyControlSha256'], hashlib.sha256(legacy_bytes).hexdigest())
            self.assertEqual(result['probeSourcesExact'], True)

            (candidate_dir / 'libmihomo-x86_64.so').write_bytes(b'changed')
            with self.assertRaises(AssertionError):
                runner.validate_probe_inputs(work)

    def test_bundle_manifest_verifies_payload_digest_and_readonly_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            payload = root / 'evidence.bin'
            payload.write_bytes(b'accepted')
            manifest = root / 'SHA256SUMS.json'
            manifest.write_text(json.dumps({'evidence.bin': hashlib.sha256(b'accepted').hexdigest()}))
            payload.chmod(0o444)
            manifest.chmod(0o444)
            root.chmod(0o555)
            try:
                self.assertEqual(core_runner.verify_manifest(root, hashlib.sha256(manifest.read_bytes()).hexdigest())['payloadFilesVerified'], 1)
            finally:
                root.chmod(0o755)

    def test_bundle_manifest_refuses_payload_mutation_and_writable_file(self):
        for mode, data in [(0o444, b'altered'), (0o644, b'accepted')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                payload = root / 'evidence.bin'
                payload.write_bytes(data)
                manifest = root / 'SHA256SUMS.json'
                manifest.write_text(json.dumps({'evidence.bin': hashlib.sha256(b'accepted').hexdigest()}))
                payload.chmod(mode)
                manifest.chmod(0o444)
                root.chmod(0o555)
                try:
                    with self.assertRaises(AssertionError):
                        core_runner.verify_manifest(root, hashlib.sha256(manifest.read_bytes()).hexdigest())
                finally:
                    root.chmod(0o755)

    def test_listening_port_belongs_to_actual_owner_pid(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            port = listener.getsockname()[1]
            self.assertTrue(runner.owns_listening_ports(os.getpid(), [port]))
            child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.buffer.read()'], stdin=subprocess.PIPE)
            try:
                self.assertFalse(runner.owns_listening_ports(child.pid, [port]))
            finally:
                child.stdin.close()
                child.wait(timeout=5)

    def test_adb_never_runs_after_owner_guard_refusal(self):
        avd = runner.OwnedAVD.__new__(runner.OwnedAVD)
        avd.guarded = mock.Mock(side_effect=AssertionError('owner changed'))
        with mock.patch.object(runner.subprocess, 'run') as process:
            with self.assertRaisesRegex(AssertionError, 'owner changed'):
                avd.adb('shell', 'id')
            process.assert_not_called()

    def test_full_go_result_keeps_failures_and_test_skips(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            events = [{'Package': 'pkg/a', 'Test': 'TestRequired', 'Action': 'fail', 'Elapsed': 1},
                      {'Package': 'pkg/a', 'Action': 'fail'},
                      {'Package': 'pkg/b', 'Test': 'TestUnavailable', 'Action': 'skip'},
                      {'Package': 'pkg/b', 'Action': 'pass'},
                      {'Package': 'pkg/empty', 'Action': 'skip'}]
            (p / 'stdout.log').write_text(''.join(json.dumps(v) + '\n' for v in events))
            runner.checks.summarize_go(p, 1)
            result = json.loads((p / 'test-results.json').read_text())
            self.assertEqual(result['exitCode'], 1)
            self.assertEqual(result['packageCounts'], {'pass': 1, 'fail': 1, 'skip': 1})
            self.assertEqual(result['testCounts'], {'pass': 0, 'fail': 1, 'skip': 1})
            self.assertEqual(result['tests'][0]['Test'], 'TestRequired')


if __name__ == '__main__':
    unittest.main()
