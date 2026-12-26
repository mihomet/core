import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_client_release import clients, invalid_trust_manifests
from client_release import MIN_APP_VERSION, core_update_trust

COMPATIBILITY_SUITE = "org.mihomet.app.CoreCompatibilityInstrumentedTest"
CONVERTER_SUITE = "org.mihomet.app.ConverterCoreValidationInstrumentedTest"

spec = importlib.util.spec_from_file_location("run_smoke", Path(__file__).with_name("run-smoke.py"))
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def event(suite, test, code):
    return (f"INSTRUMENTATION_STATUS: class={suite}\nINSTRUMENTATION_STATUS: test={test}\n"
            f"INSTRUMENTATION_STATUS_CODE: {code}\n")


def transcript(role="stable", skipped_suite=None):
    suites = dict(smoke.MANDATORY_SUITES)
    if role == "regression":
        suites.update(smoke.REGRESSION_SUITES)
        suites["org.mihomet.app.OtherRegressionTest"] = 57 - sum(suites.values())
    output = ""
    for suite, count in suites.items():
        for index in range(count):
            output += event(suite, f"test{index}", 1)
            output += event(suite, f"test{index}", -4 if suite == skipped_suite else 0)
    if role == "regression":
        output += event("org.mihomet.app.XrayLoopbackInstrumentedTest", "optIn", 1)
        output += event("org.mihomet.app.XrayLoopbackInstrumentedTest", "optIn", -4)
    total = sum(suites.values()) + (1 if role == "regression" else 0)
    return output + f"INSTRUMENTATION_RESULT: stream=\nTime: 10\n\nOK ({total} tests)\n\nINSTRUMENTATION_CODE: -1\n"


class SmokeResultsTest(unittest.TestCase):
    def test_stable_native_matrix_requires_all_standalone_suites(self):
        client = {"version": "1.4.0"}
        args = smoke.instrumentation_args("stable", client, "a" * 64)
        self.assertEqual(["-e", "coreLane", "new", "-e", "expectedCoreSha256", "a" * 64], args[3:])
        self.assertEqual(9, len(args[2].split(",")))
        self.assertNotIn("Tunnel", args[2])
        self.assertEqual([], smoke.instrumentation_args("stable", {"version": "1.3.9"}, ""))
        self.assertEqual([], smoke.instrumentation_args("regression", {"version": "1.3.10-beta1"}, ""))
        with self.assertRaisesRegex(ValueError, "Mandatory Android suite"):
            smoke.parse_results(transcript(), "stable", client)
        raw = ""
        for suite, count in smoke.STABLE_CORE_SUITES.items():
            for n in range(count):
                raw += event(suite, str(n), 1) + event(suite, str(n), 0)
        raw += "OK (18 tests)\nINSTRUMENTATION_CODE: -1\n"
        self.assertEqual(18, smoke.parse_results(raw, "stable", client)["passed"])
        with self.assertRaisesRegex(ValueError, "Mandatory Android suite"):
            smoke.parse_results(raw.replace("STATUS_CODE: 0", "STATUS_CODE: -4", 1), "stable", client)

    def test_requires_real_completed_config_core_and_probe_suites(self):
        result = smoke.parse_results(transcript(), "stable")
        self.assertEqual(6, result["passed"])
        self.assertEqual(0, result["skipped"])
        self.assertEqual(3, result["suites"]["org.mihomet.app.ConfigGeneratorOnDeviceSmokeTest"]["passed"])
        self.assertNotIn(COMPATIBILITY_SUITE, result["suites"])
        self.assertNotIn(CONVERTER_SUITE, result["suites"])

    def test_regression_keeps_58_test_floor_and_both_extra_suites_with_optional_wire_skip(self):
        result = smoke.parse_results(transcript("regression"), "regression")
        self.assertEqual(58, result["run"])
        self.assertEqual(57, result["passed"])
        self.assertEqual(1, result["skipped"])
        self.assertEqual(1, result["suites"][CONVERTER_SUITE]["passed"])
        self.assertEqual(4, result["suites"][COMPATIBILITY_SUITE]["passed"])

    def test_empty_zero_or_fake_summary_cannot_pass(self):
        for output in ("", "OK (0 tests)", "OK (58 tests)\nINSTRUMENTATION_CODE: -1\n",
                       "INSTRUMENTATION_CODE: -1\nOK (0 tests)\n", "OK (6 tests)" + transcript()):
            with self.subTest(output=output[:40]), self.assertRaises(ValueError):
                smoke.parse_results(output, "stable")

    def test_omitted_or_renamed_mandatory_suite_is_rejected(self):
        for suite in (*smoke.MANDATORY_SUITES, *smoke.REGRESSION_SUITES):
            with self.subTest(suite=suite), self.assertRaisesRegex(ValueError, "Mandatory"):
                smoke.parse_results(transcript("regression").replace(suite, "org.mihomet.app.UnrelatedTest"), "regression")

    def test_mandatory_assumption_skips_are_not_success(self):
        for suite in (*smoke.MANDATORY_SUITES, *smoke.REGRESSION_SUITES):
            with self.subTest(suite=suite), self.assertRaisesRegex(ValueError, "Mandatory"):
                smoke.parse_results(transcript("regression", skipped_suite=suite), "regression")

    def test_missing_failure_duplicate_start_and_truncated_completion_are_rejected(self):
        valid = transcript()
        first_start = event(next(iter(smoke.MANDATORY_SUITES)), "test0", 1)
        first_end = event(next(iter(smoke.MANDATORY_SUITES)), "test0", 0)
        outputs = [valid.replace(first_start, "", 1), valid.replace(first_end, "", 1),
                   first_start + valid, valid + first_end,
                   valid + "INSTRUMENTATION_STATUS: class=org.mihomet.app.UnfinishedTest\n",
                   valid.replace("INSTRUMENTATION_STATUS_CODE: 0", "INSTRUMENTATION_STATUS_CODE: -2", 1),
                   valid.replace("INSTRUMENTATION_STATUS_CODE: 0", "INSTRUMENTATION_STATUS_CODE: 2", 1),
                   valid.replace("INSTRUMENTATION_STATUS: class=", "INSTRUMENTATION_STATUS: missing=", 1),
                   valid.replace("OK (6 tests)", "OK (7 tests)"),
                   valid.replace("INSTRUMENTATION_CODE: -1", "INSTRUMENTATION_CODE: 0")]
        for output in outputs:
            with self.subTest(output=output[:70]), self.assertRaises(ValueError):
                smoke.parse_results(output, "stable")

    def test_reported_crash_or_failure_cannot_hide_behind_ok_summary(self):
        for marker in ("FAILURES!!!", "INSTRUMENTATION_FAILED", "Process crashed", "shortMsg=oops"):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                smoke.parse_results(transcript() + marker, "stable")

    def test_run_and_pass_floors_are_independently_required_for_regression(self):
        valid = transcript("regression")
        optional = "org.mihomet.app.XrayLoopbackInstrumentedTest"
        no_wire = valid.replace(event(optional, "optIn", 1) + event(optional, "optIn", -4), "")
        no_wire = no_wire.replace("OK (58 tests)", "OK (57 tests)")
        other = "org.mihomet.app.OtherRegressionTest"
        fewer_passes = valid.replace(event(other, "test0", 0), event(other, "test0", -4))
        for output in (no_wire, fewer_passes):
            with self.subTest(output=output[-100:]), self.assertRaisesRegex(ValueError, "58-test"):
                smoke.parse_results(output, "regression")
        with self.assertRaises(ValueError):
            smoke.parse_results(transcript(), "untrusted")

    def test_four_compatibility_successes_cannot_be_replaced_by_other_tests(self):
        for successes in range(4):
            output = transcript("regression")
            for index in range(successes, 4):
                for code in (1, 0):
                    output = output.replace(event(COMPATIBILITY_SUITE, f"test{index}", code),
                                            event("org.mihomet.app.OtherRegressionTest", f"replacement{index}", code))
            with self.subTest(successes=successes), self.assertRaisesRegex(ValueError, "Mandatory"):
                smoke.parse_results(output, "regression")

    def test_any_compatibility_skip_fails_even_after_four_successes(self):
        for code in (-3, -4):
            output = event(COMPATIBILITY_SUITE, "extra", 1) + event(COMPATIBILITY_SUITE, "extra", code)
            output += transcript("regression")
            if code == -4:
                output = output.replace("OK (58 tests)", "OK (59 tests)")
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "Mandatory"):
                smoke.parse_results(output, "regression")

    def test_old_pinned_client_is_rejected_for_regression_but_not_stable(self):
        output = transcript("regression")
        for index in range(4):
            output = output.replace(event(COMPATIBILITY_SUITE, f"test{index}", 1)
                                    + event(COMPATIBILITY_SUITE, f"test{index}", 0), "")
        output = output.replace("OK (58 tests)", "OK (54 tests)")
        with self.assertRaisesRegex(ValueError, "Mandatory"):
            smoke.parse_results(output, "regression")
        result = smoke.parse_results(output, "stable")
        self.assertEqual((54, 53), (result["run"], result["passed"]))

    def test_nonmandatory_ignored_test_does_not_count_as_a_run_or_success(self):
        output = event("org.mihomet.app.OptionalTest", "ignored", -3) + transcript()
        result = smoke.parse_results(output, "stable")
        self.assertEqual((6, 6, 1), (result["run"], result["passed"], result["skipped"]))


class SmokeRunnerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        self.apks = self.root / "apks"
        self.apks.mkdir()
        self.binary = b"candidate core"
        self.manifest = {"schema": 1, "version": "core-v1.19.34-mihomet.1", "minAppVersion": MIN_APP_VERSION,
                         "source": {"testClients": clients(), "coreUpdateTrust": core_update_trust(clients())},
                         "artifacts": {"x86_64": {"sha256": smoke.digest(self.binary), "size": len(self.binary)}}}
        (self.apks / "manifest.json").write_text(json.dumps(self.manifest))
        with zipfile.ZipFile(self.apks / "app-x86_64-debug.apk", "w") as apk:
            apk.writestr("lib/x86_64/libmihomo.so", self.binary)
        (self.apks / "app-debug-androidTest.apk").write_bytes(b"tests")
        self.environment = patch.dict(os.environ, {"ANDROID_HOME": "/fake/android-sdk"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def command_result(self, command, **kwargs):
        return subprocess.CompletedProcess(command, 0, stdout=transcript("regression") if "instrument" in command else "", stderr="")

    def test_runner_uses_raw_statuses_on_explicit_emulator_and_binds_actual_apk_core(self):
        with patch.object(smoke.subprocess, "check_output", side_effect=["emulator-5554\n", "26\n", "x86_64\n"]):
            with patch.object(smoke.subprocess, "run", side_effect=self.command_result) as run:
                smoke.run(self.apks, "regression", 26)
        report = json.loads(Path("core-smoke.json").read_text())
        self.assertEqual(clients()["regression"], report["client"])
        self.assertEqual(57, report["tests"]["passed"])
        self.assertEqual(smoke.candidate_digest(self.manifest), report["candidateManifestSha256"])
        self.assertEqual(smoke.digest(Path("core-smoke.log").read_bytes()), report["logSha256"])
        for call in run.call_args_list:
            self.assertEqual(["-s", "emulator-5554"], call.args[0][1:3])
        instrument = run.call_args_list[-1].args[0]
        self.assertIn("-r", instrument)
        self.assertEqual(600, run.call_args_list[-1].kwargs["timeout"])

    def test_wrong_api_abi_or_physical_serial_cannot_install_anything(self):
        for response in (["192.168.1.150:6666\n"], ["emulator-5554", "35", "x86_64"],
                         ["emulator-5554", "26", "arm64-v8a"]):
            with self.subTest(response=response):
                with patch.object(smoke.subprocess, "check_output", side_effect=response):
                    with patch.object(smoke.subprocess, "run") as run, self.assertRaises(ValueError):
                        smoke.run(self.apks, "stable", 26)
                    run.assert_not_called()
                self.assertFalse(Path("core-smoke.json").exists())

    def test_wrong_embedded_core_is_rejected_before_any_adb_call(self):
        self.manifest["artifacts"]["x86_64"]["sha256"] = "0" * 64
        (self.apks / "manifest.json").write_text(json.dumps(self.manifest))
        with patch.object(smoke.subprocess, "check_output") as adb, self.assertRaisesRegex(ValueError, "exact candidate"):
            smoke.run(self.apks, "stable", 26)
        adb.assert_not_called()

    def test_instrumentation_failure_or_timeout_preserves_diagnostics_and_no_stale_success(self):
        for failure in (subprocess.CompletedProcess([], 1, transcript("regression"), "failed"),
                        subprocess.TimeoutExpired([], 600, output=b"partial device output"),
                        subprocess.CompletedProcess([], 0, "OK (0 tests)", "")):
            Path("core-smoke.json").write_text("stale previous success")
            def command(command, **kwargs):
                if "instrument" not in command:
                    return subprocess.CompletedProcess(command, 0)
                if isinstance(failure, Exception):
                    raise failure
                return failure
            with self.subTest(failure=failure):
                with patch.object(smoke.subprocess, "check_output", side_effect=["emulator-5554", "26", "x86_64"]):
                    with patch.object(smoke.subprocess, "run", side_effect=command):
                        with self.assertRaises((ValueError, RuntimeError, subprocess.CalledProcessError)):
                            smoke.run(self.apks, "regression", 26)
                self.assertFalse(Path("core-smoke.json").exists())
                self.assertTrue(Path("core-smoke.log").read_text())

    def test_runner_rejects_invalid_trust_before_any_adb_call(self):
        self.manifest["source"]["coreUpdateTrust"]["runtimeOnlyClients"]["regression"] = "0" * 64
        (self.apks / "manifest.json").write_text(json.dumps(self.manifest))
        with patch.object(smoke.subprocess, "check_output") as adb, patch.object(smoke.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "trust policy"):
                smoke.run(self.apks, "regression", 26)
        adb.assert_not_called()
        run.assert_not_called()
        self.assertFalse(Path("core-smoke.json").exists())

    def test_only_supported_roles_apis_and_exactly_one_apk_are_allowed(self):
        for role, api in (("other", 26), ("stable", 34)):
            with self.assertRaises(ValueError):
                smoke.run(self.apks, role, api)
        (self.apks / "copy").mkdir()
        (self.apks / "copy/app-x86_64-debug.apk").write_bytes(b"extra")
        with self.assertRaisesRegex(ValueError, "Expected one"):
            smoke.run(self.apks, "stable", 26)


class EvidenceGateTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        self.manifest_path = self.dist / "manifest.json"
        self.manifest = {"schema": 1, "version": "core-v1.19.34-mihomet.1", "minAppVersion": MIN_APP_VERSION,
                         "source": {"testClients": clients(), "coreUpdateTrust": core_update_trust(clients())}, "artifacts": {}}
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.evidence_root = self.root / "evidence"
        self.evidence_root.mkdir()
        for role in smoke.ROLES:
            for api in smoke.APIS:
                root = self.evidence_root / f"core-smoke-{role}-api-{api}"
                root.mkdir()
                output = transcript(role)
                (root / "core-smoke.log").write_text(output)
                report = {"schema": 1, "clientRole": role, "client": clients()[role], "api": api, "abi": "x86_64",
                          "candidateManifestSha256": smoke.candidate_digest(self.manifest),
                          "logSha256": smoke.digest(output.encode()), "tests": smoke.parse_results(output, role),
                          "apks": {"app-x86_64-debug.apk": "a" * 64, "app-debug-androidTest.apk": "b" * 64}}
                (root / "core-smoke.json").write_text(json.dumps(report))
        self.target = self.evidence_root / "core-smoke-regression-api-35"

    def test_all_four_exact_results_are_attached_to_the_manifest_before_signing(self):
        smoke.attach(self.dist, self.evidence_root)
        manifest = json.loads(self.manifest_path.read_text())
        expected = copy.deepcopy(self.manifest)
        expected["compatibility"] = manifest["compatibility"]
        self.assertEqual(expected, manifest)
        reports = manifest["compatibility"]["android"]
        self.assertEqual({("stable", 26), ("stable", 35), ("regression", 26), ("regression", 35)},
                         {(r["clientRole"], r["api"]) for r in reports})
        with self.assertRaisesRegex(ValueError, "already"):
            smoke.attach(self.dist, self.evidence_root)

    def test_attached_reports_remain_valid_without_raw_logs_after_json_reformatting(self):
        smoke.attach(self.dist, self.evidence_root)
        manifest = json.loads(self.manifest_path.read_text())
        formatted = json.loads(json.dumps(manifest, sort_keys=True))
        smoke.validate_compatibility(formatted)
        self.assertEqual(clients(), smoke.validate_compatibility(formatted))
        formatted["artifacts"] = {"changed": {"sha256": "0" * 64}}
        with self.assertRaises(ValueError):
            smoke.validate_compatibility(formatted)

    def test_missing_or_altered_log_or_report_fails_without_touching_manifest(self):
        original = self.manifest_path.read_bytes()
        path = self.target / "core-smoke.json"
        original_report = path.read_bytes()
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            smoke.attach(self.dist, self.evidence_root)
        path.write_bytes(original_report)
        (self.target / "core-smoke.log").write_text("OK (58 tests)\n")
        with self.assertRaises(ValueError):
            smoke.attach(self.dist, self.evidence_root)
        self.assertEqual(original, self.manifest_path.read_bytes())

    def test_wrong_client_candidate_api_abi_or_relabelled_summaries_fail_closed(self):
        path = self.target / "core-smoke.json"
        original = json.loads(path.read_text())
        original_manifest = self.manifest_path.read_bytes()
        mutations = [{"client": clients()["stable"]}, {"clientRole": "stable"}, {"api": 26}, {"abi": "arm64-v8a"},
                     {"candidateManifestSha256": "0" * 64}, {"schema": 2}, {"tests": {"passed": 58}},
                     {"apks": {}}, {"apks": {"app-x86_64-debug.apk": "not-a-hash", "app-debug-androidTest.apk": "a" * 64}}]
        for change in mutations:
            path.write_text(json.dumps(dict(original, **change)))
            with self.subTest(change=change), self.assertRaises(ValueError):
                smoke.attach(self.dist, self.evidence_root)
            self.assertEqual(original_manifest, self.manifest_path.read_bytes())

    def test_invalid_migration_policy_is_rejected_even_with_rebound_reports(self):
        for manifest in invalid_trust_manifests(self.manifest):
            self.manifest_path.write_text(json.dumps(manifest))
            before = self.manifest_path.read_bytes()
            for role in smoke.ROLES:
                for api in smoke.APIS:
                    path = self.evidence_root / f"core-smoke-{role}-api-{api}" / "core-smoke.json"
                    report = json.loads(path.read_text())
                    report["candidateManifestSha256"] = smoke.candidate_digest(manifest)
                    report["client"] = manifest["source"]["testClients"][role]
                    path.write_text(json.dumps(report))
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                smoke.attach(self.dist, self.evidence_root)
            self.assertEqual(before, self.manifest_path.read_bytes())

    def test_migration_policy_is_bound_to_the_original_candidate_reports(self):
        changed = copy.deepcopy(self.manifest)
        changed["source"]["testClients"]["stable"]["commit"] = "a" * 40
        changed["source"]["coreUpdateTrust"] = core_update_trust(changed["source"]["testClients"])
        self.assertNotEqual(smoke.candidate_digest(self.manifest), smoke.candidate_digest(changed))
        self.manifest_path.write_text(json.dumps(changed))
        before = self.manifest_path.read_bytes()
        with self.assertRaisesRegex(ValueError, "candidate/client/ABI"):
            smoke.attach(self.dist, self.evidence_root)
        self.assertEqual(before, self.manifest_path.read_bytes())

    def test_rehashing_a_fake_ok_log_is_not_evidence(self):
        output = "OK (58 tests)\nINSTRUMENTATION_CODE: -1\n"
        (self.target / "core-smoke.log").write_text(output)
        path = self.target / "core-smoke.json"
        report = json.loads(path.read_text())
        report["logSha256"] = smoke.digest(output.encode())
        path.write_text(json.dumps(report))
        with self.assertRaises(ValueError):
            smoke.attach(self.dist, self.evidence_root)

    def test_cli_cannot_silently_skip_the_evidence_gate(self):
        for args in ([], ["run"], ["attach", str(self.dist)], ["other", "a", "b"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                smoke.main(args)


if __name__ == "__main__":
    unittest.main()
