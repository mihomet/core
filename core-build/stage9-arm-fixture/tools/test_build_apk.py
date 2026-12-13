import importlib.util
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[3]
SPEC=importlib.util.spec_from_file_location('stage9_build_apk',ROOT/'core-build/stage9-arm-fixture/tools/build_apk.py')
BUILD=importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(BUILD)

DEBUG_OUTPUT="""Verifies
Verified using v2 scheme (APK Signature Scheme v2): true
Number of signers: 1
Signer #1 certificate DN: C=US, O=Android, CN=Android Debug
Signer #1 certificate SHA-256 digest: c66de7c61ba7bf976369b16d0d920635e2d241ef9299ed0958838500049559ce
"""

class BuildFailureReceiptTests(unittest.TestCase):
 def test_failure_receipt_preserves_terminal_failed_command(self):
  commands=[{'argv':['apksigner','verify'],'exitCode':0}]
  failed=SimpleNamespace(returncode=1,stdout='partial output',stderr='alignment failed')
  with patch.object(BUILD.subprocess,'run',return_value=failed):
   with self.assertRaises(BUILD.BuildCommandError) as raised:
    commands.append(BUILD.run(['zipalign','-c']))
  receipt=BUILD.failed_build_receipt({'status':'running','commands':[]},commands,raised.exception)
  self.assertEqual(receipt['status'],'FAIL')
  self.assertIn('alignment failed',receipt['error'])
  self.assertEqual(receipt['commands'],[commands[0],raised.exception.command])
  self.assertEqual(receipt['commands'][1]['exitCode'],1)
  self.assertEqual(receipt['commands'][1]['stdout'],'partial output')
  self.assertEqual(receipt['commands'][1]['stderr'],'alignment failed')
  self.assertIsInstance(receipt['finishedAtUnix'],float)

class ProbeBuilderProvenanceTests(unittest.TestCase):
 def test_accepts_matching_probe_builder_hash(self):
  import tempfile,hashlib
  with tempfile.TemporaryDirectory() as td:
   path=pathlib.Path(td)/'build_probes.py'; path.write_text('pinned builder')
   digest=hashlib.sha256(path.read_bytes()).hexdigest()
   self.assertEqual(BUILD.require_probe_builder({'builderScriptSha256':digest},path),digest)

 def test_rejects_stale_probe_builder_hash(self):
  import tempfile
  with tempfile.TemporaryDirectory() as td:
   path=pathlib.Path(td)/'build_probes.py'; path.write_text('current builder')
   with self.assertRaisesRegex(RuntimeError,'different build_probes.py'):
    BUILD.require_probe_builder({'builderScriptSha256':'0'*64},path)

class BuilderInputOrderingTests(unittest.TestCase):
 def test_keystore_is_initialized_before_receipt_hashing(self):
  source=pathlib.Path(BUILD.__file__).read_text(encoding='utf-8')
  self.assertLess(source.index("keystore=pathlib.Path.home()/'.android/debug.keystore'"),source.index("receipt['inputs']="))
  self.assertIn("'debugKeystoreSha256':sha(keystore)",source)

class ActualApkBadgingTests(unittest.TestCase):
 VALID="package: name='org.mihomet.corequalification.stage9' versionCode='1'\napplication-debuggable\nuses-permission: name='android.permission.INTERNET'\n"

 def test_accepts_isolated_debuggable_internet_fixture(self):
  BUILD.validate_badging(self.VALID)

 def test_rejects_non_debuggable_apk(self):
  with self.assertRaisesRegex(RuntimeError,'not debuggable'):
   BUILD.validate_badging(self.VALID.replace('application-debuggable\n',''))

 def test_rejects_wrong_package_or_launcher(self):
  with self.assertRaisesRegex(RuntimeError,'package name mismatch'):
   BUILD.validate_badging(self.VALID.replace('org.mihomet.corequalification.stage9','org.mihomet.app'))
  with self.assertRaisesRegex(RuntimeError,'launcher'):
   BUILD.validate_badging(self.VALID+'launchable-activity: name=\'Main\'\n')

 def test_rejects_missing_internet_permission(self):
  with self.assertRaisesRegex(RuntimeError,'INTERNET'):
   BUILD.validate_badging(self.VALID.replace("uses-permission: name='android.permission.INTERNET'\n",''))

class DebugSignerTests(unittest.TestCase):
 def test_accepts_single_v2_android_debug_signer_and_records_digest(self):
  self.assertEqual(BUILD.parse_debug_signer(DEBUG_OUTPUT),{'certificateDn':'C=US, O=Android, CN=Android Debug','certificateSha256':'c66de7c61ba7bf976369b16d0d920635e2d241ef9299ed0958838500049559ce','signatureScheme':'v2'})

 def test_rejects_non_debug_signer(self):
  with self.assertRaisesRegex(RuntimeError,'not the Android debug certificate'):
   BUILD.parse_debug_signer(DEBUG_OUTPUT.replace('CN=Android Debug','CN=Release'))

 def test_rejects_multiple_signers(self):
  with self.assertRaisesRegex(RuntimeError,'exactly one signer'):
   BUILD.parse_debug_signer(DEBUG_OUTPUT.replace('Number of signers: 1','Number of signers: 2'))

 def test_rejects_missing_certificate_digest(self):
  output='\n'.join(line for line in DEBUG_OUTPUT.splitlines() if 'SHA-256 digest' not in line)
  with self.assertRaisesRegex(RuntimeError,'digest is missing'):
   BUILD.parse_debug_signer(output)

if __name__=='__main__': unittest.main()
