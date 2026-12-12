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

ROOT = Path(__file__).parent
spec = importlib.util.spec_from_file_location('android_emulator_check', ROOT / 'check-android-emulator.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class AndroidRunnerChecks(unittest.TestCase):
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
