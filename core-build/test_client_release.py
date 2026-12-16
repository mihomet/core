import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from upstream import ABIS
from test_upstream import android_elf, provenance

from client_release import (REGRESSION_CLIENT, MIN_APP_VERSION, LEGACY_STABLE_CLIENT,
                            LEGACY_PUBLIC_KEY_SHA256, check_checkout, core_update_trust,
                            main, public_key_sha256, record_clients, resolve_clients,
                            validate_clients, validate_core_update_trust)

TAG = "v1.3.9"
COMMIT = "d83b8e771e80c032a7e91430af0aeacb38f0c399"
TAG_OBJECT = "5b9aefde515a737ad1ca1e6ff384a80c919b211f"
LEGACY_PUBLIC_KEY_B64 = 'MIICIjANBgkqhkiG9w0BAQEFAAOCAg8AMIICCgKCAgEArSeIeB3iARaOLRavfWdrYUOf5+UugXKu73fbVptyRCL6hRkmwoyy+0bJi0aWccxmuWY2ecuEa/vaDVAY7pyW9zGAlLTtQlJMinvFVMZL8U78IINpeSZKYc9uT8es139ZSAceChV7ChgWQG7gJ3mpQO7EcJnanMkpTtffF/ijHSQten1Yx7wnXa9aXsVhaA801GT5J3z5WxCcXLvyC/Ijwe0FVGRiad+FXzKWjAC/EfuHisBYqgD4hjA2ssMavKfjxRfTQKesGqfvRnoYlj5GhuVmL26IZkCnjvt3jUkJGsLCdsA6qoLyv6jwqWrBOlE+gK0alw7KMvbKhzzktP1dJsB2mnESQ5/zNiCCEbylAE8rUb7/3y7pKtV8bABvYlLQoE2zi8/OiU1HBx/0GlPuywfaHjg+I/pOkOm2H8cDa0sX7Vr7ikJRfdfVOjH/uhCYZtwicy0oOGF8saLKlj4qYzAB/hbI5qVrAaAbVaYt8rs9Ax1Fjc0vUAxHPnacDJ5qjw3LIDh9r9o/ZTC/7zQjEeAlTkAwlPC2sYl/bY4ix+gxRzBwP3eIoXfQHIbf1vou3vHbkoVm9qnAHTkdWe8Ztx2nlbYHDgECJJOTebkUSRiD+BI/L9hHlo1Dax2MdOYGHrJGQ3CKZTvLiUaUt/tVmdim6ag0J/4XtpZoOppaUykCAwEAAQ=='


def clients():
    return {"stable": {"repository": "mihomet/mihomet", "version": "1.3.9", "tag": TAG,
                       "commit": COMMIT, "tagObject": TAG_OBJECT}, "regression": dict(REGRESSION_CLIENT)}


def invalid_trust_manifests(manifest):
    for field, values in {
        "minAppVersion": (None, "", "1.2.1", "1.3.9", "1.3.10-beta0", "1.3.10", MIN_APP_VERSION + " "),
        "version": (None, 1, "", "v1.19.34-mihomet.1", "core-v1.19.34-beta.1", "core-v1.19.34-mihomet.1\n"),
    }.items():
        missing = copy.deepcopy(manifest)
        missing.pop(field, None)
        yield missing
        for value in values:
            data = copy.deepcopy(manifest)
            data[field] = value
            yield data
    missing = copy.deepcopy(manifest)
    missing["source"].pop("coreUpdateTrust")
    yield missing
    policy = manifest["source"]["coreUpdateTrust"]
    policies = [None, {}, dict(policy, extra=True),
                dict(policy, publicKeySha256=LEGACY_PUBLIC_KEY_SHA256),
                dict(policy, publicKeySha256=policy["publicKeySha256"][:12]),
                dict(policy, publicKeySha256=policy["publicKeySha256"].upper())]
    policies.extend(dict(policy, runtimeOnlyClients=value) for value in (
        None, {}, {"stable": "0" * 64}, {"stable": LEGACY_PUBLIC_KEY_SHA256[:12]},
        {"regression": LEGACY_PUBLIC_KEY_SHA256},
        {"stable": LEGACY_PUBLIC_KEY_SHA256, "regression": LEGACY_PUBLIC_KEY_SHA256}))
    for value in policies:
        data = copy.deepcopy(manifest)
        data["source"]["coreUpdateTrust"] = value
        yield data
    for change in ({"commit": "a" * 40}, {"tagObject": "b" * 40},
                   {"version": "1.3.10", "tag": "v1.3.10"}):
        data = copy.deepcopy(manifest)
        data["source"]["testClients"]["stable"].update(change)
        yield data


class TrustPolicyTest(unittest.TestCase):
    def test_active_public_key_and_exact_legacy_identity_define_the_policy(self):
        self.assertEqual(LEGACY_STABLE_CLIENT, clients()["stable"])
        self.assertEqual(LEGACY_PUBLIC_KEY_SHA256, public_key_sha256(LEGACY_PUBLIC_KEY_B64))
        self.assertEqual({
            "publicKeySha256": "6f4de98730d61dd7246be54164643019149516f0f94b016d9bbf4b82c62ed0d2",
            "runtimeOnlyClients": {"stable": LEGACY_PUBLIC_KEY_SHA256},
        }, core_update_trust(clients()))

    def test_other_valid_stable_identities_get_no_legacy_exception(self):
        for change in ({"commit": "a" * 40}, {"tagObject": "b" * 40},
                       {"version": "1.3.10", "tag": "v1.3.10"}):
            data = clients()
            data["stable"].update(change)
            with self.subTest(change=change):
                self.assertEqual({}, core_update_trust(data)["runtimeOnlyClients"])
        data = clients()
        data["stable"]["repository"] = "other/mihomet"
        with self.assertRaises(ValueError):
            core_update_trust(data)

    def test_minimum_cli_uses_the_shared_policy_without_github(self):
        with patch("builtins.print") as output, patch("client_release.api") as api:
            main(["min-app-version"])
        output.assert_called_once_with(MIN_APP_VERSION)
        api.assert_not_called()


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
            original = {"schema": 1, "version": "core-v1.19.34-mihomet.1", "minAppVersion": MIN_APP_VERSION,
                        "source": {"upstreamCommit": "a" * 40}, "artifacts": {}}
            path.write_text(json.dumps(original))
            with patch.dict(os.environ, {"TEST_CLIENTS": json.dumps(clients())}):
                main(["record", directory])
            expected = copy.deepcopy(original)
            expected["source"]["testClients"] = clients()
            expected["source"]["coreUpdateTrust"] = core_update_trust(clients())
            self.assertEqual(expected, json.loads(path.read_text()))
            with self.assertRaises(ValueError):
                record_clients(directory, clients())
            self.assertEqual(expected, json.loads(path.read_text()))

    def test_record_rejects_wrong_minimum_or_version_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            for field, value in (("minAppVersion", None), ("minAppVersion", "1.2.1"),
                                 ("minAppVersion", "1.3.10"), ("version", "v1.19.34-mihomet.1")):
                manifest = {"version": "core-v1.19.34-mihomet.1", "minAppVersion": MIN_APP_VERSION, "source": {}}
                manifest[field] = value
                original = json.dumps(manifest).encode()
                path.write_bytes(original)
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    record_clients(directory, clients())
                self.assertEqual(original, path.read_bytes())

    def test_record_rejects_preexisting_trust_metadata_without_replacing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            original = json.dumps({"source": {"coreUpdateTrust": {}}}).encode()
            path.write_bytes(original)
            with self.assertRaises(ValueError):
                record_clients(directory, clients())
            self.assertEqual(original, path.read_bytes())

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
        self.constants = self.app / "app/src/main/kotlin/org/mihomet/app/core/CoreConstants.kt"
        self.constants.parent.mkdir(parents=True)
        key = "".join(Path(__file__).with_name("core-update-public-key.pem").read_text().splitlines()[1:-1])
        self.set_key(key)
        (self.app / "gradle").mkdir()
        self.pin = self.app / "gradle/mihomo-core.properties"
        self.pin.write_text("production-pin\n")
        self.target = self.app / "app/src/main/jniLibs/x86_64/libmihomo.so"
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"previous core")
        self.manifest = {"schema": 1, "version": "core-v1.19.34-mihomet.1", "minAppVersion": MIN_APP_VERSION,
                         "source": {**provenance(), "testClients": clients(), "coreUpdateTrust": core_update_trust(clients())},
                         "artifacts": {}}
        for abi, (elf_class, machine) in ABIS.items():
            binary = android_elf(abi)
            filename = f"libmihomo-{abi}.so"
            (self.dist / filename).write_bytes(binary)
            self.manifest["artifacts"][abi] = {"file": filename, "sha256": hashlib.sha256(binary).hexdigest(),
                                                "size": len(binary)}
        self.write_manifest()
        self.build = self.app / "app/build.gradle.kts"
        self.build.write_text(f'versionName = "{REGRESSION_CLIENT["version"]}"\n')

    def set_key(self, key):
        self.constants.write_text(f'const val CORE_UPDATE_PUBLIC_KEY_B64 = "{key}"')

    def write_manifest(self):
        (self.dist / "manifest.json").write_text(json.dumps(self.manifest))
        (self.dist / "SHA256SUMS").write_text("".join(
            f"{a['sha256']}  {a['file']}\n" for a in self.manifest["artifacts"].values()))

    def assert_untouched(self, constants):
        self.assertEqual(constants, self.constants.read_bytes())
        self.assertEqual("production-pin\n", self.pin.read_text())
        self.assertEqual(b"previous core", self.target.read_bytes())
        self.assertEqual([self.target], list((self.app / "app/src/main/jniLibs").glob("*/libmihomo.so")))

    def test_candidate_only_injected_after_real_checkout_and_active_key_validation(self):
        constants = self.constants.read_bytes()
        with patch("client_release.subprocess.check_output", return_value=REGRESSION_CLIENT["commit"] + "\n") as git:
            self.module.prepare(self.dist, self.app, "regression")
        git.assert_called_once_with(["git", "-C", str(self.app), "rev-parse", "HEAD"], text=True)
        self.assertEqual((self.dist / "libmihomo-x86_64.so").read_bytes(), self.target.read_bytes())
        self.assertIn("checksum.x86_64=" + self.manifest["artifacts"]["x86_64"]["sha256"], self.pin.read_text())
        self.assertEqual(constants, self.constants.read_bytes())

    def test_exact_legacy_stable_is_runtime_only_without_rewriting_its_key(self):
        self.set_key(LEGACY_PUBLIC_KEY_B64)
        self.build.write_text('versionName = "1.3.9"\n')
        constants = self.constants.read_bytes()
        with patch("client_release.subprocess.check_output", return_value=COMMIT):
            self.module.prepare(self.dist, self.app, "stable")
        self.assertEqual(constants, self.constants.read_bytes())
        self.assertEqual((self.dist / "libmihomo-x86_64.so").read_bytes(), self.target.read_bytes())

    def test_other_stable_can_use_active_key_without_any_migration_permission(self):
        stable = self.manifest["source"]["testClients"]["stable"]
        stable.update(version="1.3.10", tag="v1.3.10", commit="a" * 40, tagObject="b" * 40)
        self.manifest["source"]["coreUpdateTrust"] = core_update_trust(self.manifest["source"]["testClients"])
        self.write_manifest()
        self.build.write_text('versionName = "1.3.10"\n')
        with patch("client_release.subprocess.check_output", return_value=stable["commit"]):
            self.module.prepare(self.dist, self.app, "stable")
        self.assertEqual({}, self.manifest["source"]["coreUpdateTrust"]["runtimeOnlyClients"])

    def test_old_key_is_never_allowed_for_regression_or_another_stable_identity(self):
        self.set_key(LEGACY_PUBLIC_KEY_B64)
        constants = self.constants.read_bytes()
        with patch("client_release.subprocess.check_output", return_value=REGRESSION_CLIENT["commit"]):
            with self.assertRaisesRegex(ValueError, "signing key"):
                self.module.prepare(self.dist, self.app, "regression")
        self.assert_untouched(constants)
        for field in ("commit", "tagObject"):
            self.manifest["source"]["testClients"] = clients()
            self.manifest["source"]["testClients"]["stable"][field] = "a" * 40
            self.manifest["source"]["coreUpdateTrust"] = core_update_trust(self.manifest["source"]["testClients"])
            self.write_manifest()
            self.build.write_text('versionName = "1.3.9"\n')
            commit = self.manifest["source"]["testClients"]["stable"]["commit"]
            with self.subTest(field=field), patch("client_release.subprocess.check_output", return_value=commit):
                with self.assertRaisesRegex(ValueError, "signing key"):
                    self.module.prepare(self.dist, self.app, "stable")
            self.assert_untouched(constants)

    def test_legacy_identity_cannot_hide_a_changed_checkout_or_version(self):
        self.set_key(LEGACY_PUBLIC_KEY_B64)
        constants = self.constants.read_bytes()
        for commit, version in (("a" * 40, "1.3.9"), (COMMIT, "1.3.10")):
            self.build.write_text(f'versionName = "{version}"\n')
            with self.subTest(commit=commit, version=version), patch("client_release.subprocess.check_output", return_value=commit):
                with self.assertRaisesRegex(ValueError, "commit|versionName"):
                    self.module.prepare(self.dist, self.app, "stable")
            self.assert_untouched(constants)

    def test_missing_duplicate_malformed_or_wrong_keys_fail_before_any_injection(self):
        active = self.constants.read_text()
        for constants in ('no key', active + "\n" + active,
                          'const val CORE_UPDATE_PUBLIC_KEY_B64 = "%%%"',
                          'const val CORE_UPDATE_PUBLIC_KEY_B64 = "YQ=="'):
            self.constants.write_text(constants)
            before = self.constants.read_bytes()
            with self.subTest(constants=constants[:35]), patch("client_release.subprocess.check_output", return_value=REGRESSION_CLIENT["commit"]):
                with self.assertRaisesRegex(ValueError, "signing key"):
                    self.module.prepare(self.dist, self.app, "regression")
            self.assert_untouched(before)

    def test_legacy_identity_requires_its_actual_historical_key(self):
        self.build.write_text('versionName = "1.3.9"\n')
        constants = self.constants.read_bytes()
        with patch("client_release.subprocess.check_output", return_value=COMMIT):
            with self.assertRaisesRegex(ValueError, "signing key"):
                self.module.prepare(self.dist, self.app, "stable")
        self.assert_untouched(constants)

    def test_invalid_trust_or_minimum_is_rejected_before_checkout_or_file_changes(self):
        constants = self.constants.read_bytes()
        for manifest in invalid_trust_manifests(self.manifest):
            (self.dist / "manifest.json").write_text(json.dumps(manifest))
            with self.subTest(manifest=manifest), patch("client_release.subprocess.check_output") as git:
                with self.assertRaises(ValueError):
                    self.module.prepare(self.dist, self.app, "regression")
                git.assert_not_called()
            self.assert_untouched(constants)

    def test_invalid_artifact_or_unknown_role_is_rejected_without_file_changes(self):
        constants = self.constants.read_bytes()
        with self.assertRaisesRegex(ValueError, "role"):
            self.module.prepare(self.dist, self.app, "other")
        self.assert_untouched(constants)
        self.manifest["artifacts"]["x86_64"]["sha256"] = "0" * 64
        self.write_manifest()
        with patch("client_release.subprocess.check_output") as git:
            with self.assertRaisesRegex(ValueError, "checksum"):
                self.module.prepare(self.dist, self.app, "regression")
            git.assert_not_called()
        self.assert_untouched(constants)


if __name__ == "__main__":
    unittest.main()
