import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sign_manifest import sign_manifest
from upstream import ABIS, ASSETS, inspect_android_elf, plan, resolve, stable_version, verify, verify_source


def android_elf(abi, version="v1.19.34-mihomet.1", alignment=None, api=26):
    elf_class, machine = ABIS[abi]
    data = bytearray(4096)
    data[:7] = b"\x7fELF" + bytes([elf_class, 1, 1])
    if elf_class == 1:
        struct.pack_into("<HHIIIIIHHHHHH", data, 16, 3, machine, 1, 0, 52, 0, 0x5000200, 52, 32, 3, 0, 0, 0)
        headers = [(1, 0, 0, 0, len(data), len(data), 5, alignment or 4096),
                   (3, 256, 256, 256, 19, 19, 4, 1), (4, 320, 320, 320, 24, 24, 4, 4)]
        for i, header in enumerate(headers):
            struct.pack_into("<8I", data, 52 + i * 32, *header)
        data[256:275] = b"/system/bin/linker\0"
    else:
        struct.pack_into("<HHIQQQIHHHHHH", data, 16, 3, machine, 1, 0, 64, 0, 0, 64, 56, 3, 0, 0, 0)
        headers = [(1, 5, 0, 0, 0, len(data), len(data), alignment or 16384),
                   (3, 4, 256, 256, 256, 21, 21, 1), (4, 4, 320, 320, 320, 24, 24, 4)]
        for i, header in enumerate(headers):
            struct.pack_into("<IIQQQQQQ", data, 64 + i * 56, *header)
        data[256:277] = b"/system/bin/linker64\0"
    struct.pack_into("<III8sI", data, 320, 8, 4, 1, b"Android\0", api)
    data[512:512 + len(version)] = version.encode()
    return data


def provenance():
    return {"upstreamTag": "v1.19.34", "upstreamCommit": "a" * 40, "buildCommit": "c" * 40,
            "patchSha256": "b" * 64, "androidApi": 26}


class ReleasePlanTest(unittest.TestCase):
    def setUp(self):
        self.upstream = {"tag_name": "v1.19.34", "draft": False, "prerelease": False}
        self.complete = {"draft": False, "assets": [{"name": name, "state": "uploaded"} for name in ASSETS]}

    def test_stable_release_uses_matching_core_version_and_tag(self):
        result = plan(self.upstream, None)
        self.assertEqual("core-v1.19.34-mihomet.1", result["tag"])
        self.assertEqual("v1.19.34-mihomet.1", result["version"])
        self.assertTrue(result["build"])

    def test_schedule_skips_completed_release_but_manual_smoke_can_rebuild(self):
        self.assertFalse(plan(self.upstream, self.complete, scheduled=True)["build"])
        self.assertTrue(plan(self.upstream, self.complete)["build"])

    def test_never_replaces_partial_existing_release(self):
        with self.assertRaises(ValueError):
            plan(self.upstream, {"draft": False, "assets": []}, scheduled=True)

    def test_no_prereleases_drafts_or_shell_fragments(self):
        for tag in ("v1.19.34-beta.1", "main", "v1.19.34\nnext=true", "v1.19.34;echo x"):
            with self.assertRaises(ValueError):
                stable_version(tag)
        for field in ("draft", "prerelease"):
            with self.assertRaises(ValueError):
                plan(dict(self.upstream, **{field: True}), None)
        with self.assertRaises(ValueError):
            plan(self.upstream, None, "core-v1.19.33-mihomet.3")


class ReleaseResolutionTest(unittest.TestCase):
    upstream = "v1.19.35"
    first = "core-v1.19.35-mihomet.1"
    second = "core-v1.19.35-mihomet.2"

    def resolve(self, event="workflow_dispatch", revision="", publish=False, latest=first, ref="", version=upstream):
        def api(path, **kwargs):
            if path.startswith("repos/MetaCubeX/mihomo/releases/"):
                return {"tag_name": version}
            if path == f"repos/MetaCubeX/mihomo/git/ref/tags/{version}":
                return {"object": {"type": "commit", "sha": "a" * 40}}
            if path == "repos/mihomet/core/releases/latest":
                return {"tag_name": latest}
            if path.startswith("repos/mihomet/core/releases/tags/"):
                if path.rsplit("/", 1)[-1] in {self.first, latest}:
                    return {"assets": [{"name": name, "state": "uploaded"} for name in ASSETS]}
                return None
            self.fail(path)

        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "output"
            # Exercise the historical revision-two fixture independently of the current pin.
            (Path(work) / "candidate-version.txt").write_text(self.second[5:])
            env = {"GITHUB_EVENT_NAME": event, "GITHUB_OUTPUT": str(output), "GITHUB_REF": ref,
                   "INPUT_UPSTREAM_TAG": version if event == "workflow_dispatch" else "",
                   "INPUT_CORE_REVISION": revision, "INPUT_PUBLISH": str(publish).lower()}
            with patch.dict(os.environ, env, clear=True), patch("upstream.api", side_effect=api), \
                    patch("upstream.__file__", str(Path(work) / "upstream.py")), patch("builtins.print"):
                resolve()
            return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def test_same_candidate_for_manual_test_and_publish_with_revision_one_already_released(self):
        for publish in (False, True):
            for revision in ("", "2"):
                result = self.resolve(revision=revision, publish=publish)
                self.assertEqual((self.second, self.second[5:], "true", str(publish).lower()),
                                 tuple(result[k] for k in ("tag", "version", "build", "publish")))
        self.assertEqual("false", self.resolve(publish=True, latest=self.second)["build"])
        self.assertEqual("true", self.resolve(latest=self.second)["build"])
        self.assertEqual("false", self.resolve(revision="1", publish=True)["build"])

    def test_schedule_only_builds_new_upstreams_and_cannot_increment_fork_revisions(self):
        self.assertEqual("false", self.resolve("schedule")["build"])
        self.assertEqual("false", self.resolve("schedule", latest=self.second)["build"])
        self.assertEqual("false", self.resolve("schedule", version="v1.19.33")["build"])
        new = self.resolve("schedule", version="v1.19.36")
        self.assertEqual(("true", "core-v1.19.36-mihomet.1"), (new["build"], new["tag"]))

    def test_invalid_revisions_and_old_manual_publications_are_refused(self):
        for value in ("0", "01", "-2", "2.0", "2\nnext=true", "+2", "２"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.resolve(revision=value)
        with self.assertRaises(ValueError):
            self.resolve(revision="2", publish=True, latest="core-v1.19.35-mihomet.10")
        with self.assertRaises(ValueError):
            self.resolve("push", ref="refs/tags/core-v1.19.35-mihomet.0")
        self.assertEqual(self.second, self.resolve("push", ref="refs/tags/" + self.second)["tag"])


class ArtifactVerifierTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dist = Path(self.temp.name)
        self.manifest = {"schema": 1, "version": "core-v1.19.34-mihomet.1", "source": provenance(), "artifacts": {}}
        for abi, (elf_class, machine) in ABIS.items():
            data = android_elf(abi)
            filename = f"libmihomo-{abi}.so"
            (self.dist / filename).write_bytes(data)
            self.manifest["artifacts"][abi] = {"file": filename, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        self.write_manifest()

    def write_manifest(self):
        (self.dist / "manifest.json").write_text(json.dumps(self.manifest))
        (self.dist / "SHA256SUMS").write_text("".join(
            f"{a['sha256']}  {a['file']}\n" for a in self.manifest["artifacts"].values()))

    def test_complete_unsigned_candidate_is_allowed_only_for_smoke(self):
        with patch.dict(os.environ, {"REQUIRE_SIGNATURE": "false"}), patch("builtins.print") as output:
            verify(self.dist, self.manifest["version"])
        self.assertIn("unsigned candidate; not publishable", output.call_args.args[0])
        self.assertNotIn("signature verified", output.call_args.args[0])

    def test_corruption_is_rejected(self):
        with (self.dist / "libmihomo-arm64-v8a.so").open("ab") as handle:
            handle.write(b"corruption")
        with self.assertRaises(ValueError):
            verify(self.dist, self.manifest["version"])

    def test_wrong_architecture_is_rejected_even_with_matching_checksum(self):
        filename = self.dist / "libmihomo-x86_64.so"
        data = bytearray(filename.read_bytes())
        data[18:20] = (183).to_bytes(2, "little")
        filename.write_bytes(data)
        self.manifest["artifacts"]["x86_64"]["sha256"] = hashlib.sha256(data).hexdigest()
        self.write_manifest()
        with self.assertRaises(ValueError):
            verify(self.dist, self.manifest["version"])

    def test_manifest_must_match_release_tag(self):
        with self.assertRaises(ValueError):
            verify(self.dist, "core-v1.19.33-mihomet.3")

    def test_publishing_requires_a_signature(self):
        with patch.dict(os.environ, {"REQUIRE_SIGNATURE": "true"}), patch("upstream.subprocess.run") as openssl:
            openssl.side_effect = FileNotFoundError("missing signature")
            with self.assertRaises(FileNotFoundError):
                verify(self.dist, self.manifest["version"])
            self.assertIn("-verify", openssl.call_args[0][0])

    def test_android_elf_rejects_wrong_api_and_page_alignment_on_all_abis(self):
        for abi in ABIS:
            self.assertEqual(26, inspect_android_elf(android_elf(abi), abi)["androidApi"])
            for data in (android_elf(abi, api=27), android_elf(abi, alignment=2048),
                         android_elf(abi)[:330], bytearray(64)):
                with self.subTest(abi=abi), self.assertRaises(ValueError):
                    inspect_android_elf(data, abi)
        for abi in ("arm64-v8a", "x86_64"):
            with self.assertRaisesRegex(ValueError, "alignment"):
                inspect_android_elf(android_elf(abi, alignment=4096), abi)

    def test_checksums_file_cannot_be_missing_stale_or_duplicate(self):
        sums = self.dist / "SHA256SUMS"
        good = sums.read_text()
        for data in ("", good + good.splitlines()[0] + "\n", good.replace(good[:64], "0" * 64)):
            sums.write_text(data)
            with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
                verify(self.dist, self.manifest["version"])

    def test_source_must_match_the_tag_and_actual_build(self):
        verify_source(provenance(), self.manifest["version"], "c" * 40, "b" * 64)
        for change in ({"androidApi": 35}, {"androidApi": True}, {"upstreamTag": "v1.19.33"},
                       {"buildCommit": "bad"}, {"upstreamCommit": None}):
            with self.assertRaises(ValueError):
                verify_source(dict(provenance(), **change), self.manifest["version"])
        with self.assertRaisesRegex(ValueError, "build commit"):
            verify_source(provenance(), self.manifest["version"], "d" * 40, "b" * 64)
        with self.assertRaisesRegex(ValueError, "patch"):
            verify_source(provenance(), self.manifest["version"], "c" * 40, "d" * 64)


class ManifestSignerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.key = self.directory / "encrypted-key.pem"
        self.public_key = self.directory / "public-key.pem"
        self.manifest = self.directory / "manifest.json"
        self.signature = self.directory / "manifest.json.sig"
        self.manifest.write_text('{"version":"test"}\n')
        self.password = "test-only-passphrase"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
             "-aes-256-cbc", "-pass", "env:TEST_KEY_PASSWORD", "-out", str(self.key)],
            env=dict(os.environ, TEST_KEY_PASSWORD=self.password),
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["openssl", "pkey", "-in", str(self.key), "-passin", "env:TEST_KEY_PASSWORD",
             "-pubout", "-out", str(self.public_key)],
            env=dict(os.environ, TEST_KEY_PASSWORD=self.password),
            check=True,
            capture_output=True,
        )

    def test_signs_encrypted_key_and_verifies_signature(self):
        with patch.dict(os.environ, {"CORE_MANIFEST_KEY_PASSWORD": self.password}):
            sign_manifest(self.key, self.manifest, self.signature)
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(self.public_key), "-signature",
             str(self.signature), str(self.manifest)], check=True, capture_output=True,
        )

    def test_missing_or_wrong_password_fails_without_echoing_it(self):
        for password in (None, "incorrect-test-passphrase"):
            environment = os.environ.copy()
            environment.pop("CORE_MANIFEST_KEY_PASSWORD", None)
            if password is not None:
                environment["CORE_MANIFEST_KEY_PASSWORD"] = password
            with patch.dict(os.environ, environment, clear=True):
                with self.assertRaisesRegex(ValueError, "CORE_MANIFEST_KEY_PASSWORD") as error:
                    sign_manifest(self.key, self.manifest, self.signature)
            self.assertNotIn("incorrect-test-passphrase", str(error.exception))


    def test_missing_password_is_distinguished_from_incorrect_password_without_key_material(self):
        for password, reason in (("", "missing CORE_MANIFEST_KEY_PASSWORD"),
                                 ("incorrect-test-passphrase", "cannot unlock")):
            with self.subTest(password=bool(password)), patch.dict(os.environ, {"CORE_MANIFEST_KEY_PASSWORD": password}):
                with self.assertRaisesRegex(ValueError, reason) as error:
                    sign_manifest(self.key, self.manifest, self.signature)
            self.assertNotIn("incorrect-test-passphrase", str(error.exception))
            self.assertNotIn("BEGIN ENCRYPTED", str(error.exception))

    def test_malformed_secret_diagnostic_does_not_echo_its_value(self):
        for value, reason in ((b"private-test-token-not-pem", "not a recognized PEM"),
                              (b"-----BEGIN PRIVATE KEY-----\\nprivate-test-token\\n-----END PRIVATE KEY-----", "could not be used"),
                              (b"-----BEGIN PUBLIC KEY-----\nprivate-test-token\n-----END PUBLIC KEY-----", "contains a public key"),
                              (b"-----BEGIN PGP PRIVATE KEY BLOCK-----\nprivate-test-token", "contains an OpenPGP key"),
                              (b"-----BEGIN OPENSSH PRIVATE KEY-----\nprivate-test-token", "contains an OpenSSH key")):
            self.key.write_bytes(value)
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason) as error:
                sign_manifest(self.key, self.manifest, self.signature)
            self.assertNotIn("private-test-token", str(error.exception))

    def test_wrapped_original_keys_sign_through_stdin_without_changing_the_source(self):
        plain = self.directory / "plain-key.pem"
        subprocess.run(["openssl", "pkey", "-in", str(self.key), "-passin", "env:TEST_KEY_PASSWORD",
                        "-out", str(plain)], env=dict(os.environ, TEST_KEY_PASSWORD=self.password),
                       check=True, capture_output=True)
        for pem, password in ((plain.read_bytes(), ""), (self.key.read_bytes(), self.password)):
            for format_name, value in (("base64", base64.b64encode(pem)),
                                       ("base64-lines", base64.encodebytes(pem)),
                                       ("escaped-lf", pem.replace(b"\n", b"\\n")),
                                       ("escaped-crlf", pem.replace(b"\n", b"\\r\\n"))):
                self.key.write_bytes(value)
                original_run = subprocess.run
                with self.subTest(encrypted=bool(password), format=format_name):
                    with patch.dict(os.environ, {"CORE_MANIFEST_KEY_PASSWORD": password}):
                        with patch("sign_manifest.subprocess.run", wraps=original_run) as run:
                            sign_manifest(self.key, self.manifest, self.signature)
                    command = run.call_args.args[0]
                    self.assertEqual("/dev/stdin", command[command.index("-sign") + 1])
                    self.assertEqual(hashlib.sha256(pem.strip()).hexdigest(),
                                     hashlib.sha256(run.call_args.kwargs["input"].strip()).hexdigest())
                    self.assertEqual(value, self.key.read_bytes())
                    subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.public_key),
                                    "-signature", str(self.signature), str(self.manifest)],
                                   check=True, capture_output=True)

    def test_unencrypted_original_key_still_signs_without_a_password(self):
        plain = self.directory / "plain-key.pem"
        subprocess.run(["openssl", "pkey", "-in", str(self.key), "-passin", "env:TEST_KEY_PASSWORD",
                        "-out", str(plain)], env=dict(os.environ, TEST_KEY_PASSWORD=self.password),
                       check=True, capture_output=True)
        with patch.dict(os.environ, {"CORE_MANIFEST_KEY_PASSWORD": ""}):
            sign_manifest(plain, self.manifest, self.signature)
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.public_key), "-signature",
                        str(self.signature), str(self.manifest)], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
