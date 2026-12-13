import unittest
from unittest.mock import patch
import run_owned_x86_avd as runner
import owned_avd

class OwnedTransportTests(unittest.TestCase):
 def test_no_adb_call_without_matching_live_port_owner(self):
  import json,tempfile,pathlib
  with tempfile.TemporaryDirectory() as td,patch.dict(owned_avd.os.environ,{},clear=True),patch.object(runner,'run') as command:
   with self.assertRaises(RuntimeError): runner.adb('emulator-5554','get-state')
   path=pathlib.Path(td)/'owner.json'
   path.write_text(json.dumps({'serial':'emulator-5554','port':5554,'pid':101,'startTicks':'456'}))
   owned_avd.os.environ['STAGE9_AVD_OWNER']=str(path)
   with patch.object(owned_avd,'start_ticks',return_value='456') as ticks,patch.object(owned_avd,'owns_ports',return_value=False) as ports,patch.object(pathlib.Path,'resolve',return_value=runner.SDK/'emulator/qemu/linux-x86_64/qemu-system-x86_64'):
    with self.assertRaises(RuntimeError): runner.adb('emulator-5556','get-state')
    with self.assertRaises(RuntimeError): runner.adb('emulator-5554','emu','kill')
    ports.return_value=True; ticks.return_value='999'
    with self.assertRaises(RuntimeError): runner.adb('emulator-5554','get-state')
    command.assert_not_called()
    ticks.return_value='456'; command.return_value={'exitCode':0}
    result=runner.adb('emulator-5554','get-state')
    command.assert_called_once_with([str(runner.ADB),'-s','emulator-5554','get-state'],20)
    self.assertEqual(result['ownedPID'],101)

class ApkBuilderProvenanceTests(unittest.TestCase):
 def test_accepts_matching_builder_source_hash(self):
  import hashlib,tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   path=pathlib.Path(td)/'build_apk.py'; path.write_text('pinned apk builder')
   digest=hashlib.sha256(path.read_bytes()).hexdigest()
   self.assertEqual(runner.require_apk_builder({'apkBuilderScriptSha256':digest},path),digest)

 def test_rejects_apk_from_different_builder_source(self):
  import tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   path=pathlib.Path(td)/'build_apk.py'; path.write_text('current apk builder')
   with self.assertRaisesRegex(RuntimeError,'different build_apk.py'):
    runner.require_apk_builder({'apkBuilderScriptSha256':'0'*64},path)

class HostAffinityTests(unittest.TestCase):
 def test_selects_first_two_allowed_cpus_deterministically(self):
  self.assertEqual(runner.select_host_cpu_set([9, 2, 5, 9]), [2, 5])

 def test_preserves_single_allowed_cpu(self):
  self.assertEqual(runner.select_host_cpu_set([7]), [7])

 def test_rejects_empty_or_invalid_cpu_set(self):
  for allowed in ([],[-1, 2]):
   with self.subTest(allowed=allowed):
    with self.assertRaises(RuntimeError): runner.select_host_cpu_set(allowed)

 def test_apply_limit_records_and_enforces_two_host_cpus(self):
  with patch.object(runner.os,'sched_getaffinity',side_effect=[{8,3,5},{3,5}]), patch.object(runner.os,'sched_setaffinity') as set_affinity:
   evidence=runner.apply_host_cpu_limit()
  set_affinity.assert_called_once_with(0,{3,5})
  self.assertEqual(evidence['observedRunnerCpuList'],[3,5])
  self.assertTrue(evidence['childrenInheritAffinityBeforeExec'])

 def test_apply_limit_fails_closed_if_kernel_denies_affinity(self):
  with patch.object(runner.os,'sched_getaffinity',return_value={0,1,2}), patch.object(runner.os,'sched_setaffinity',side_effect=OSError('denied')):
   with self.assertRaisesRegex(RuntimeError,'could not enforce'):
    runner.apply_host_cpu_limit()

if __name__=='__main__': unittest.main()
