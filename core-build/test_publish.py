import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_client_release import clients, invalid_trust_manifests
from client_release import MIN_APP_VERSION, core_update_trust
from test_smoke import smoke, transcript

PUBLISH = Path(__file__).with_name("publish.py")
TAG = "core-v1.19.34-mihomet.1"


class PublishProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dist = self.root / "core-build/dist"
        self.dist.mkdir(parents=True)
        self.manifest = {
            "version": TAG, "minAppVersion": MIN_APP_VERSION,
            "source": {"upstreamTag": "v1.19.34", "upstreamCommit": "a" * 40,
                       "patchSha256": hashlib.sha256((PUBLISH.parents[1] / "core-patch/mihomo-android-nonroot.patch").read_bytes()).hexdigest(),
                       "buildCommit": "c" * 40, "androidApi": 26, "testClients": clients(),
                       "coreUpdateTrust": core_update_trust(clients())},
            "artifacts": {abi: {} for abi in ("arm64-v8a", "armeabi-v7a", "x86_64")},
        }
        reports = []
        for role in smoke.ROLES:
            for api in smoke.APIS:
                output = transcript(role)
                reports.append({
                    "schema": 1, "clientRole": role, "client": clients()[role], "api": api, "abi": "x86_64",
                    "candidateManifestSha256": smoke.candidate_digest(self.manifest),
                    "logSha256": smoke.digest(output.encode()), "tests": smoke.parse_results(output, role),
                    "apks": {"app-x86_64-debug.apk": "a" * 64, "app-debug-androidTest.apk": "b" * 64},
                })
        self.manifest["compatibility"] = {"android": reports}
        self.path = self.dist / "manifest.json"
        self.path.write_text(json.dumps(self.manifest))
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        environment = patch.dict(os.environ, {"GITHUB_SHA": "c" * 40, "RUNNER_TEMP": str(self.root),
                                               "UPSTREAM_VERSION": "v1.19.34", "UPSTREAM_COMMIT": "a" * 40})
        environment.start()
        self.addCleanup(environment.stop)

    def execute(self):
        with patch("sys.argv", [str(PUBLISH), TAG]):
            runpy.run_path(str(PUBLISH), run_name="__main__")

    def test_release_notes_identify_both_exact_clients_without_changing_release_assets(self):
        def api(path, **kwargs):
            if "/releases/tags/" in path:
                return None
            return {"object": {"type": "commit", "sha": "c" * 40}}
        with patch("upstream.verify"), patch("upstream.api", side_effect=api):
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
                self.execute()
        self.assertEqual([], list(self.root.rglob("core-smoke.log")))
        notes = (self.root / "core-release-notes.md").read_text()
        for client in clients().values():
            self.assertIn(client["commit"], notes)
            self.assertIn(client["version"], notes)
        self.assertIn(clients()["stable"]["tagObject"], notes)
        self.assertIn(f"version **{MIN_APP_VERSION}** or newer", notes)
        self.assertIn("requires a new Mihomet APK", notes)
        self.assertIn("runtime-tested", notes)
        self.assertIn("not install-compatible", notes)
        command = run.call_args.args[0]
        self.assertEqual(["gh", "release", "create", TAG], command[:4])
        self.assertIn("--verify-tag", command)
        self.assertEqual({"libmihomo-arm64-v8a.so", "libmihomo-armeabi-v7a.so", "libmihomo-x86_64.so",
                          "SHA256SUMS", "manifest.json", "manifest.json.sig"},
                         {Path(arg).name for arg in command if arg.startswith("core-build/dist/")})

    def test_missing_provenance_fails_before_any_github_mutation(self):
        self.manifest["source"].pop("testClients")
        self.path.write_text(json.dumps(self.manifest))
        with patch("upstream.verify"), patch("upstream.api") as api, patch("subprocess.run") as run:
            with self.assertRaises(KeyError):
                self.execute()
            api.assert_not_called()
            run.assert_not_called()

    def assert_rejected_before_github(self, manifest):
        self.path.write_text(json.dumps(manifest))
        with patch("upstream.verify") as verify, patch("upstream.api") as api:
            with patch("subprocess.run") as run, patch("subprocess.check_output") as output:
                with self.assertRaises(ValueError):
                    self.execute()
                verify.assert_called_once_with(Path("core-build/dist"), TAG)
                self.assertEqual("true", os.environ["REQUIRE_SIGNATURE"])
                api.assert_not_called()
                run.assert_not_called()
                output.assert_not_called()

    def test_signed_manifest_without_all_four_reports_is_rejected_before_github(self):
        original = self.manifest["compatibility"]["android"]
        for compatibility in (None, {}, {"android": None}, {"android": []},
                              {"android": original[:3]}, {"android": [None, *original[1:]]},
                              {"android": [original[0]] * 4},
                              {"android": original + [original[0]]}):
            manifest = copy.deepcopy(self.manifest)
            if compatibility is None:
                manifest.pop("compatibility")
            else:
                manifest["compatibility"] = compatibility
            with self.subTest(compatibility=compatibility):
                self.assert_rejected_before_github(manifest)

    def test_signed_reports_must_match_candidate_client_and_count_policy(self):
        changes = [{"candidateManifestSha256": "0" * 64}, {"client": clients()["stable"]},
                   {"api": 34}, {"abi": "arm64-v8a"}, {"schema": True}, {"api": True},
                   {"logSha256": "not-a-hash"}, {"apks": {}},
                   {"apks": {"app-x86_64-debug.apk": "c" * 64, "app-debug-androidTest.apk": "b" * 64}},
                   {"tests": {"run": 58, "passed": 57, "skipped": 1, "suites": {}}}]
        for change in changes:
            manifest = copy.deepcopy(self.manifest)
            manifest["compatibility"]["android"][-1].update(change)
            with self.subTest(change=change):
                self.assert_rejected_before_github(manifest)
        manifest = copy.deepcopy(self.manifest)
        manifest["source"]["patchSha256"] = "0" * 64
        self.assert_rejected_before_github(manifest)

    def test_invalid_migration_policy_or_minimum_fails_before_github_even_with_rebound_reports(self):
        for manifest in invalid_trust_manifests(self.manifest):
            for report in manifest["compatibility"]["android"]:
                report["candidateManifestSha256"] = smoke.candidate_digest(manifest)
                report["client"] = manifest["source"]["testClients"][report["clientRole"]]
            with self.subTest(manifest=manifest):
                self.assert_rejected_before_github(manifest)

    def test_signed_summary_cannot_inflate_suite_counts_or_skip_compatibility_tests(self):
        def disguise_missing_compatibility_pass(result):
            suites = result["suites"]
            suites["org.mihomet.app.CoreCompatibilityInstrumentedTest"]["passed"] -= 1
            suites["org.mihomet.app.OtherRegressionTest"]["passed"] += 1

        changes = [disguise_missing_compatibility_pass,
                   lambda r: r.update(passed=True), lambda r: r.update(run=999),
                   lambda r: r.update(passed=999), lambda r: r.update(skipped=-1),
                   lambda r: r["suites"]["org.mihomet.app.CoreCompatibilityInstrumentedTest"].update(passed=3),
                   lambda r: r["suites"]["org.mihomet.app.CoreCompatibilityInstrumentedTest"].update(passed=True)]
        for change in changes:
            manifest = copy.deepcopy(self.manifest)
            change(manifest["compatibility"]["android"][-1]["tests"])
            with self.subTest(change=change):
                self.assert_rejected_before_github(manifest)

    def test_rebound_signed_reports_cannot_disguise_a_different_build_source(self):
        for field, value in (("buildCommit", "d" * 40), ("upstreamCommit", "e" * 40),
                             ("patchSha256", "f" * 64), ("androidApi", 35)):
            manifest = copy.deepcopy(self.manifest)
            manifest["source"][field] = value
            for report in manifest["compatibility"]["android"]:
                report["candidateManifestSha256"] = smoke.candidate_digest(manifest)
            with self.subTest(field=field):
                self.assert_rejected_before_github(manifest)

    def test_existing_release_still_cannot_be_overwritten(self):
        with patch("upstream.verify"), patch("upstream.api", return_value={"id": 123}):
            with patch("subprocess.run") as run, self.assertRaisesRegex(ValueError, "already exists"):
                self.execute()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
