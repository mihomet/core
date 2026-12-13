import unittest
from unittest.mock import patch
import run_device_gate as gate
import verify_installed_native as reader

class DeviceIdentityTests(unittest.TestCase):
 def test_query_device_normalizes_api_for_strict_reader(self):
  values={'ro.build.version.sdk':'35','ro.product.cpu.abi':'x86_64','ro.product.manufacturer':'Google','ro.product.model':'sdk_gphone64_x86_64','ro.product.device':'emu64xa'}
  def fake(argv,timeout,commands,raw=False):
   return {'row':{'timedOut':False},'stdout':values.get(argv[-1],'device'),'stderr':'','returncode':0}
  rows=[]
  with patch.object(gate,'run_command',side_effect=fake):
   observed=gate.query_device('emulator-5588',rows)
  self.assertEqual(observed['api'],35)
  self.assertIsInstance(observed['api'],int)
  self.assertEqual(observed['abi'],'x86_64')

 def test_query_device_rejects_nonnumeric_api(self):
  values={'ro.build.version.sdk':'thirty-five','ro.product.cpu.abi':'x86_64','ro.product.manufacturer':'Google','ro.product.model':'sdk_gphone64_x86_64','ro.product.device':'emu64xa'}
  def fake(argv,timeout,commands,raw=False):
   return {'row':{'timedOut':False},'stdout':values.get(argv[-1],'device'),'stderr':'','returncode':0}
  with patch.object(gate,'run_command',side_effect=fake):
   with self.assertRaisesRegex(RuntimeError,'not numeric'):
    gate.query_device('emulator-5588',[])

class ExistingMihomoBaselineTests(unittest.TestCase):
 def setUp(self):
  self.expected={'serial':'emulator-5588','api':35,'abi':'x86_64','manufacturer':'Google','model':'sdk_gphone64_x86_64','device':'emu64xa'}
  self.state={'listCommandExit':0,'listed':True,'pidCommandExit':0,'packagePath':'package:/data/app/org.mihomet.app/base.apk','versionName':'1.3.10','versionCode':26,'pid':'1234','pathCommandExit':0,'dumpsysExit':0}
  self.device={**self.expected,'fixturePackagePreexisting':False,'installOwnedByRunner':True,'cleanupRequested':False,'fixtureUninstalled':False,'mihomoBefore':self.state,'mihomoAfter':dict(self.state)}

 def test_gate_detects_change_before_any_successful_teardown(self):
  gate.require_unchanged_mihomet(self.state,dict(self.state),'arm64-v8a')
  for key,value in {'pid':'1235','versionName':'other','versionCode':27,'packagePath':'other','listCommandExit':1,'pathCommandExit':1,'dumpsysExit':1,'pidCommandExit':1}.items():
   with self.subTest(key=key),self.assertRaises(reader.EvidenceError):
    gate.require_unchanged_mihomet(self.state,dict(self.state,**{key:value}),'arm64-v8a')

 def test_matching_existing_app_readbacks_are_accepted(self):
  reader.validate_device(self.device,self.expected)

 def test_missing_pre_install_snapshot_cannot_be_reconstructed_afterward(self):
  self.device['mihomoBefore']={'readbackError':'pre-phase Mihomo state was not captured before fixture installation'}
  with self.assertRaisesRegex(reader.EvidenceError,'identity or PID changed'):
   reader.validate_device(self.device,self.expected)

class CleanupAndReadbackTests(unittest.TestCase):
 def test_uninstall_requires_exact_package_absence_readback(self):
  def fake(argv,timeout,commands,raw=False):
   stdout='Success\n' if 'uninstall' in argv else 'package:org.mihomet.app\n'
   return {'row':{'timedOut':False},'stdout':stdout,'stderr':'','returncode':0}
  with patch.object(gate,'run_command',side_effect=fake):
   self.assertTrue(gate.uninstall_owned_fixture('emulator-5588',[]))

 def test_uninstall_fails_if_exact_fixture_package_remains(self):
  def fake(argv,timeout,commands,raw=False):
   stdout='Success\n' if 'uninstall' in argv else 'package:'+gate.PACKAGE+'\n'
   return {'row':{'timedOut':False},'stdout':stdout,'stderr':'','returncode':0}
  with patch.object(gate,'run_command',side_effect=fake):
   with self.assertRaisesRegex(RuntimeError,'remains installed'):
    gate.uninstall_owned_fixture('emulator-5588',[])

 def test_readback_failure_changes_terminal_phase_receipt_to_fail(self):
  import json,tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td); phase=root/'phase-result.json'; phase.write_text(json.dumps({'status':'PASS','apkSha256':'abc'}))
   self.assertTrue(gate.mark_phase_readback_failure(root,ValueError('bad evidence')))
   result=json.loads(phase.read_text())
   self.assertEqual(result['status'],'FAIL')
   self.assertEqual(result['readbackError'],'bad evidence')
   self.assertEqual(result['apkSha256'],'abc')

class InstrumentationCommandShapeTests(unittest.TestCase):
 def test_runner_writes_flat_command_and_reader_accepts_it(self):
  import json,tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td)
   command={'argv':['adb','-s','emulator-5588','shell','am','instrument','-w',gate.PACKAGE+'/.Stage9Instrumentation'],'exitCode':0,'timedOut':False,'stdout':'INSTRUMENTATION_RESULT: boundedCleanup=true\nINSTRUMENTATION_RESULT: childReaped=true\nINSTRUMENTATION_RESULT: streamsDrained=true\nINSTRUMENTATION_RESULT: exitCode=0\nINSTRUMENTATION_RESULT: probeExitCode=0\nINSTRUMENTATION_RESULT: result=PASS\nINSTRUMENTATION_RESULT: package='+gate.PACKAGE+'\nINSTRUMENTATION_RESULT: version=v1.19.34-local-stage8-da129c9\nINSTRUMENTATION_RESULT: abi=x86_64\nINSTRUMENTATION_RESULT: uid=10123\nINSTRUMENTATION_RESULT: effectiveUid=10123\nINSTRUMENTATION_CODE: 0\n','stderr':''}
   path=root/'instrumentation-command.json'; gate.write_instrumentation_command(path,command)
   self.assertEqual(set(json.loads(path.read_text())),set(command))
   (root/'stage9-summary.json').write_text(json.dumps({'result':'PASS','uid':10123,'effectiveUid':10123,'probeExitCode':0,'version':'v1.19.34-local-stage8-da129c9','abi':'x86_64'}))
   reader.validate_instrumentation(json.loads(path.read_text()),{'abi':'x86_64','serial':'emulator-5588'},root)

 def test_reader_rejects_nested_runner_command_shape(self):
  import tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td)
   nested={'command':{'argv':['adb']},'stdout':'','stderr':''}
   with self.assertRaises(reader.EvidenceError): reader.validate_instrumentation(nested,{'abi':'x86_64'},root)

class InstalledPathTests(unittest.TestCase):
 def test_accepts_package_manager_base_apk_path(self):
  self.assertTrue(gate.valid_installed_package_path('package:/data/app/~~random/org.mihomet.corequalification.stage9-random/base.apk\n'))

 def test_rejects_empty_or_non_package_managed_path(self):
  self.assertFalse(gate.valid_installed_package_path(''))
  self.assertFalse(gate.valid_installed_package_path('package:/data/user/0/org.mihomet.corequalification.stage9/files/probe'))

class ArchiveIntegrityTests(unittest.TestCase):
 def archive(self,omit=None,extra=()):
  buf=gate.io.BytesIO()
  with gate.tarfile.open(fileobj=buf,mode='w') as tar:
   for name in reader.DEVICE_FILES+extra:
    if name==omit: continue
    member=gate.tarfile.TarInfo(name); member.size=2
    tar.addfile(member,gate.io.BytesIO(b'{}'))
  return buf.getvalue()

 def test_export_needs_clean_end_and_all_raw_results(self):
  import tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td); data=self.archive()
   self.assertEqual(gate.extract_tar(data,root/'ok')['files'],len(reader.DEVICE_FILES))
   diagnostic=b"tar: can't open 'stage9-work/unread-profile.yaml': Permission denied\n"
   for index,bad in enumerate((data[:-1],data[:1024]+diagnostic+data[1024:],data[:1024]+diagnostic.ljust(512,b'\0')+data[1024:],data+b'tar: had errors'.ljust(512,b'\0'),data[:len(reader.DEVICE_FILES)*1024+512],self.archive('stage9-work/result.json'))):
    with self.subTest(index=index),self.assertRaises(RuntimeError): gate.extract_tar(bad,root/str(index))

 def test_guest_cannot_supply_the_host_instrumentation_receipt(self):
  import tempfile,pathlib
  with tempfile.TemporaryDirectory() as td:
   data=self.archive(extra=('instrumentation-command.json',))
   with self.assertRaisesRegex(RuntimeError,'unexpected evidence path'):
    gate.extract_tar(data,pathlib.Path(td)/'export')

 def test_runner_combines_real_export_layout_with_its_own_command(self):
  import argparse,contextlib,json,tempfile,pathlib
  from test_verify_installed_native import make_tree,EXPECTED,MIHOMO
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td); guest=root/'guest'; make_tree(guest)
   guest_cmd=json.loads((guest/'instrumentation-command.json').read_text())
   buf=gate.io.BytesIO()
   with gate.tarfile.open(fileobj=buf,mode='w') as archive:
    for path in ('stage9-summary.json','stage9-probe-result.json','stage9-work'):
     archive.add(guest/path,arcname=path)
   apk=root/'test.apk'; apk.write_bytes(b'unit-test')
   out=root/'host'
   args=argparse.Namespace(evidence_dir=out,apk=apk,expected_apk_sha256=gate.sha(apk),expected_probe_sha256=EXPECTED['probeSha256'],serial=EXPECTED['serial'],keep_installed=False,
    **{'expected_'+k:EXPECTED[k] for k in ('api','abi','manufacturer','model','device')})
   def fake(argv,timeout,commands,raw=False):
    if raw:
     self.assertEqual(argv[-3:],['stage9-summary.json','stage9-probe-result.json','stage9-work'])
     stdout=buf.getvalue()
    elif 'instrument' in argv: stdout=guest_cmd['stdout']
    elif 'path' in argv: stdout='package:/data/app/'+gate.PACKAGE+'/base.apk\n'
    elif 'install' in argv or 'uninstall' in argv: stdout='Success\n'
    elif 'list' in argv: stdout=''
    else: self.fail(argv)
    row={'argv':argv,'exitCode':0,'timedOut':False}; commands.append(row)
    return {'row':row,'returncode':0,'stdout':stdout,'stderr':b'' if raw else ''}
   with patch.object(gate,'query_device',return_value=EXPECTED),patch.object(gate,'mihomo_state',return_value=MIHOMO),patch.object(gate,'run_command',side_effect=fake),contextlib.redirect_stdout(gate.io.StringIO()):
    self.assertEqual(gate.execute(args),0)
   self.assertEqual((out/'instrumentation-command.json').read_bytes(),(out/'device-files/instrumentation-command.json').read_bytes())
   self.assertEqual(json.loads((out/'readback.json').read_text())['status'],'PASS')

 def test_missing_application_needs_independent_inventory_and_emulator_abi(self):
  absent={'listCommandExit':0,'listed':False,'pidCommandExit':1,'packagePath':'','pid':None,'versionName':None,'versionCode':None,'pathCommandExit':1,'dumpsysExit':0}
  reader.validate_baseline(absent,'x86_64')
  for change in ({'listCommandExit':1},{'pidCommandExit':None},{'listed':True},{'pid':'44'}):
   with self.assertRaises(reader.EvidenceError): reader.validate_baseline(dict(absent,**change),'x86_64')
  with self.assertRaises(reader.EvidenceError): reader.validate_baseline(absent,'arm64-v8a')

if __name__=='__main__': unittest.main()
