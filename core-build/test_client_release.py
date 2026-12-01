import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from client_release import REGRESSION_CLIENT, check_checkout, main, record_clients, resolve_clients, validate_clients

TAG = "v1.3.9"
COMMIT = "d83b8e771e80c032a7e91430af0aeacb38f0c399"
TAG_OBJECT = "5b9aefde515a737ad1ca1e6ff384a80c919b211f"


def clients():
    return {"stable": {"repository": "mihomet/mihomet", "version": "1.3.9", "tag": TAG,
                       "commit": COMMIT, "tagObject": TAG_OBJECT}, "regression": dict(REGRESSION_CLIENT)}


class ClientReleaseTest(unittest.TestCase):
    def setUp(self):
        self.responses = {
            "repos/mihomet/mihomet/releases/latest": {"tag_name": TAG, "draft": False, "prerelease": False,
                                                     "target_commitish": "do-not-check-out-this-moving-branch"},
            f"repos/mihomet/mihomet/git/ref/tags/{TAG}": {
                "ref": f"refs/tags/{TAG}", "object": {"type": "tag", "sha": TAG_OBJECT}},
            f"repos/mihomet/mihomet/git/tags/{TAG_OBJECT}": {
                "sha": TAG_OBJECT, "tag": TAG, "object": {"type": "commit", "sha": COMMIT},
                "verification": {"verified": True, "reason": "valid"}},
        }

    def test_resolves_only_the_verified_annotated_tag_and_retains_newer_regression_pin(self):
        self.assertEqual(clients(), resolve_clients(self.responses.__getitem__))
        self.assertNotEqual(COMMIT, REGRESSION_CLIENT["commit"])

    def test_invalid_stable_release_fails_before_following_a_remote_ref(self):
        release = self.responses["repos/mihomet/mihomet/releases/latest"]
        for field, value in (("draft", True), ("prerelease", True), ("draft", None),
                             ("tag_name", "v1.4.0-beta.1"), ("tag_name", "v01.3.9"),
                             ("tag_name", "main"), ("tag_name", "v1.3.9\ncommit=bad"),
                             ("tag_name", "../../other/repo"), ("tag_name", None)):
            with self.subTest(field=field, value=value):
                responses = copy.deepcopy(self.responses)
                responses["repos/mihomet/mihomet/releases/latest"] = dict(release, **{field: value})
                with self.assertRaises(ValueError):
                    resolve_clients(responses.__getitem__)

    def test_rejects_lightweight_mismatched_or_malformed_tag_refs(self):
        for field, value in (("type", "commit"), ("type", None), ("sha", "main"),
                             ("sha", "a" * 40 + "\nnext=bad")):
            responses = copy.deepcopy(self.responses)
            responses[f"repos/mihomet/mihomet/git/ref/tags/{TAG}"]["object"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                resolve_clients(responses.__getitem__)
        self.responses[f"repos/mihomet/mihomet/git/ref/tags/{TAG}"]["ref"] = "refs/heads/main"
        with self.assertRaises(ValueError):
            resolve_clients(self.responses.__getitem__)

    def test_verified_must_be_boolean_true_and_have_a_valid_reason(self):
        for verification in ({}, {"verified": False, "reason": "unsigned"},
                             {"verified": "true", "reason": "valid"},
                             {"verified": 1, "reason": "valid"},
                             {"verified": True, "reason": "unknown_key"}):
            self.responses[f"repos/mihomet/mihomet/git/tags/{TAG_OBJECT}"]["verification"] = verification
            with self.subTest(verification=verification), self.assertRaises(ValueError):
                resolve_clients(self.responses.__getitem__)

    def test_verified_tag_cannot_point_to_another_tag_or_malformed_commit(self):
        for change in ({"sha": "a" * 40}, {"tag": "v1.3.8"},
                       {"object": {"type": "tag", "sha": COMMIT}},
                       {"object": {"type": "commit", "sha": "main"}}):
            responses = copy.deepcopy(self.responses)
            responses[f"repos/mihomet/mihomet/git/tags/{TAG_OBJECT}"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve_clients(responses.__getitem__)

    def test_api_failure_is_never_replaced_with_a_branch_or_stale_app(self):
        def unavailable(path):
            raise RuntimeError("API unavailable")
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            resolve_clients(unavailable)

    def test_provenance_cannot_change_repository_regression_pin_or_release_version(self):
        mutations = [lambda c: c.pop("regression"), lambda c: c.update(other={}),
                     lambda c: c["stable"].update(repository="attacker/mihomet"),
                     lambda c: c["regression"].update(commit=COMMIT),
                     lambda c: c["stable"].update(version="1.3.8"),
                     lambda c: c["stable"].update(commit="refs/heads/main"),
                     lambda c: c["stable"].update(tagObject=""),
                     lambda c: c["stable"].update(unexpected="metadata")]
        for mutate in mutations:
            data = clients()
            mutate(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                validate_clients(data)

    def test_cli_emits_only_validated_full_shas_and_single_line_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "output"
            with patch("client_release.resolve_clients", return_value=clients()):
                with patch.dict(os.environ, {"GITHUB_OUTPUT": str(path)}):
                    main(["resolve"])
            output = dict(line.split("=", 1) for line in path.read_text().splitlines())
            self.assertEqual(clients(), json.loads(output["clients"]))
            self.assertEqual(COMMIT, output["stable_commit"])
            self.assertEqual(REGRESSION_CLIENT["commit"], output["regression_commit"])

    def test_records_both_clients_without_changing_existing_manifest_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            original = {"schema": 1, "minAppVersion": "1.2.1", "source": {"upstreamCommit": "a" * 40}, "artifacts": {}}
            path.write_text(json.dumps(original))
            with patch.dict(os.environ, {"TEST_CLIENTS": json.dumps(clients())}):
                main(["record", directory])
            expected = copy.deepcopy(original)
            expected["source"]["testClients"] = clients()
            self.assertEqual(expected, json.loads(path.read_text()))
            with self.assertRaises(ValueError):
                record_clients(directory, clients())
            self.assertEqual(expected, json.loads(path.read_text()))

    def test_existing_compatibility_attestation_cannot_be_relabelled(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps({"source": {}, "compatibility": {}}))
            with self.assertRaises(ValueError):
                record_clients(directory, clients())

    def test_checkout_must_match_both_resolved_commit_and_client_version(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory)
            (app / "app").mkdir()
            build = app / "app/build.gradle.kts"
            build.write_text('    versionName = "1.3.9"\n')
            with patch("client_release.subprocess.check_output", return_value=COMMIT + "\n") as git:
                check_checkout(app, clients()["stable"])
                self.assertEqual(["git", "-C", str(app), "rev-parse", "HEAD"], git.call_args.args[0])
                for text in ('versionName = "1.3.8"', '', 'versionName = "1.3.9"\nversionName = "1.4.0"'):
                    build.write_text(text)
                    with self.assertRaises(ValueError):
                        check_checkout(app, clients()["stable"])
            with patch("client_release.subprocess.check_output", return_value=REGRESSION_CLIENT["commit"]):
                with self.assertRaisesRegex(ValueError, "commit"):
                    check_checkout(app, clients()["stable"])

    def test_cli_usage_is_closed(self):
        for args in ([], ["resolve", "arbitrary/ref"], ["record"], ["anything"]):
            with self.subTest(args=args), self.assertRaises(SystemExit):
                main(args)


class PrepareSmokeTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("prepare_smoke_app", Path(__file__).with_name("prepare-smoke-app.py"))
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dist, self.app = self.root / "dist", self.root / "app"
        self.dist.mkdir()
        constants = self.app / "app/src/main/kotlin/org/mihomet/app/core/CoreConstants.kt"
        constants.parent.mkdir(parents=True)
        key = "".join(Path(__file__).with_name("core-update-public-key.pem").read_text().splitlines()[1:-1])
        constants.write_text(f'const val CORE_UPDATE_PUBLIC_KEY_B64 = "{key}"')
        self.constants = constants
        (self.app / "gradle").mkdir()
        self.pin = self.app / "gradle/mihomo-core.properties"
        self.pin.write_text("production-pin\n")
        (self.dist / "libmihomo-x86_64.so").write_bytes(b"candidate")
        manifest = {"version": "core-v1.19.34-mihomet.1", "source": {"testClients": clients()},
                    "artifacts": {"x86_64": {"file": "libmihomo-x86_64.so", "sha256": "hash", "size": 9}}}
        (self.dist / "manifest.json").write_text(json.dumps(manifest))

    def test_candidate_only_injected_after_checkout_and_trust_key_validation(self):
        with patch.object(self.module, "verify"), patch.object(self.module, "check_checkout") as check:
            self.module.prepare(self.dist, self.app, "stable")
            check.assert_called_once_with(self.app, clients()["stable"])
        self.assertEqual(b"candidate", (self.app / "app/src/main/jniLibs/x86_64/libmihomo.so").read_bytes())
        self.assertIn("checksum.x86_64=hash", self.pin.read_text())

    def test_mismatched_checkout_or_signing_key_leaves_production_pin_untouched(self):
        with patch.object(self.module, "verify"), patch.object(self.module, "check_checkout", side_effect=ValueError("commit")):
            with self.assertRaises(ValueError):
                self.module.prepare(self.dist, self.app, "stable")
        self.assertEqual("production-pin\n", self.pin.read_text())
        for constants in ('const val CORE_UPDATE_PUBLIC_KEY_B64 = "YQ=="', 'no key'):
            self.constants.write_text(constants)
            with patch.object(self.module, "verify"), patch.object(self.module, "check_checkout"):
                with self.assertRaisesRegex(ValueError, "signing key"):
                    self.module.prepare(self.dist, self.app, "regression")
            self.assertEqual("production-pin\n", self.pin.read_text())


if __name__ == "__main__":
    unittest.main()
