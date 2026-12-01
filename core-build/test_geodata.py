import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from geodata import FILES, download_geodata


class GeodataTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.assets = Path(self.temporary.name) / "assets"
        self.payloads = {name: name.encode() + b"x" * 1_000_001 for name in FILES}

    def write_download(self, command, **kwargs):
        directory = Path(command[command.index("--dir") + 1])
        for name, data in self.payloads.items():
            (directory / name).write_bytes(data)
            checksum = hashlib.sha256(data).hexdigest()
            (directory / f"{name}.sha256sum").write_text(f"{checksum}  {name}\n")
        return subprocess.CompletedProcess(command, 0)

    def preserve_existing_assets(self):
        self.assets.mkdir()
        for name in FILES:
            (self.assets / name).write_bytes(b"previous verified database")

    def assert_existing_assets_preserved(self):
        for name in FILES:
            self.assertEqual(b"previous verified database", (self.assets / name).read_bytes())

    def test_installs_both_verified_databases_without_packaging_checksum_files(self):
        with patch("geodata.subprocess.run", side_effect=self.write_download) as run:
            download_geodata(self.assets)
        self.assertEqual(set(FILES), {path.name for path in self.assets.iterdir()})
        for name in FILES:
            self.assertEqual(self.payloads[name], (self.assets / name).read_bytes())
        command = run.call_args.args[0]
        self.assertEqual("MetaCubeX/meta-rules-dat", command[command.index("--repo") + 1])
        self.assertEqual(4, command.count("--pattern"))
        self.assertEqual(180, run.call_args.kwargs["timeout"])

    def test_retries_transient_timeout_then_verifies_the_new_download(self):
        def download(command, **kwargs):
            if run.call_count == 1:
                raise subprocess.TimeoutExpired(command, 180)
            return self.write_download(command, **kwargs)
        with patch("geodata.subprocess.run", side_effect=download) as run, patch("geodata.time.sleep") as sleep:
            download_geodata(self.assets)
        self.assertEqual(2, run.call_count)
        sleep.assert_called_once_with(1)
        self.assertEqual(self.payloads[FILES[0]], (self.assets / FILES[0]).read_bytes())

    def test_download_failure_is_bounded_and_preserves_existing_assets(self):
        self.preserve_existing_assets()
        with patch("geodata.subprocess.run", side_effect=subprocess.CalledProcessError(1, ["gh"])) as run:
            with patch("geodata.time.sleep") as sleep, self.assertRaisesRegex(RuntimeError, "three attempts"):
                download_geodata(self.assets)
        self.assertEqual(3, run.call_count)
        self.assertEqual([1, 2], [call.args[0] for call in sleep.call_args_list])
        self.assert_existing_assets_preserved()

    def test_bad_checksum_in_second_database_prevents_either_replacement(self):
        self.preserve_existing_assets()
        def download(command, **kwargs):
            result = self.write_download(command, **kwargs)
            directory = Path(command[command.index("--dir") + 1])
            (directory / f"{FILES[1]}.sha256sum").write_text(f"{'0' * 64}  {FILES[1]}\n")
            return result
        with patch("geodata.subprocess.run", side_effect=download), self.assertRaisesRegex(ValueError, "mismatch"):
            download_geodata(self.assets)
        self.assert_existing_assets_preserved()

    def test_rejects_truncated_data_even_with_a_matching_checksum(self):
        self.payloads[FILES[0]] = b"truncated"
        with patch("geodata.subprocess.run", side_effect=self.write_download), self.assertRaisesRegex(ValueError, "size"):
            download_geodata(self.assets)
        self.assertFalse(self.assets.exists())

    def test_rejects_missing_or_malformed_checksum_without_touching_assets(self):
        for checksum in (None, "", "not-a-sha256  geoip.metadb", f"{'0' * 64}  unexpected-file"):
            with self.subTest(checksum=checksum):
                def download(command, **kwargs):
                    result = self.write_download(command, **kwargs)
                    directory = Path(command[command.index("--dir") + 1])
                    path = directory / f"{FILES[0]}.sha256sum"
                    if checksum is None:
                        path.unlink()
                    else:
                        path.write_text(checksum)
                    return result
                with patch("geodata.subprocess.run", side_effect=download):
                    with self.assertRaises((ValueError, FileNotFoundError)):
                        download_geodata(self.assets)
                self.assertFalse(self.assets.exists())


if __name__ == "__main__":
    unittest.main()
