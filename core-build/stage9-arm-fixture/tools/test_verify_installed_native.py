#!/usr/bin/env python3
import copy, importlib.util, json, pathlib, tempfile, unittest

HERE=pathlib.Path(__file__).resolve().parent
SPEC=importlib.util.spec_from_file_location('stage9_verify',HERE/'verify_installed_native.py')
VERIFY=importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(VERIFY)
ABI='x86_64'; CORE_SHA=VERIFY.CORE[ABI][0]; PROBE_SHA='b100c9bbc6ff8711146530c36d556f9a00957e59a37eab9205f0eecd79dd63eb'
PACKAGE=VERIFY.PACKAGE; CONTEXT='u:r:untrusted_app:s0:c123,c456'
NATIVE=f'/data/app/~~owned/{PACKAGE}/lib/x86_64'
CORE=f'{NATIVE}/libmihomo-x86_64.so'; PROBE=f'{NATIVE}/libstage9probe.so'
EXPECTED={'serial':'emulator-5588','api':35,'abi':ABI,'manufacturer':'Google','model':'sdk_gphone64_x86_64','device':'generic_x86_64','probeSha256':PROBE_SHA}
MIHOMO={'listCommandExit':0,'listed':False,'pidCommandExit':1,'packagePath':'','versionName':None,'versionCode':None,'pid':None,'pathCommandExit':0,'dumpsysExit':0}
DEVICE={'serial':EXPECTED['serial'],'api':35,'abi':ABI,'manufacturer':'Google','model':'sdk_gphone64_x86_64','device':'generic_x86_64','fixturePackagePreexisting':False,'installOwnedByRunner':True,'cleanupRequested':True,'fixtureUninstalled':True,'mihomoBefore':MIHOMO,'mihomoAfter':copy.deepcopy(MIHOMO)}

def row(name,**fields): return {'case':name,**fields}

def valid_records():
 task_affinity=[{'tid':4242,'allowedList':'0-1','allowedCpus':[0,1]}]
 before={'pid':4242,'parentPID':4000,'startTicks':98765,'uid':10123,'effectiveUID':10123,'selinuxContext':CONTEXT,'openFDCount':3,'fdTargets':[{'fd':0,'target':'/dev/null'},{'fd':1,'target':'pipe:[1]'},{'fd':2,'target':'pipe:[2]'}],'childPids':'','taskCount':1,'taskAffinities':task_affinity,'cpuAffinityAllowedList':'0-1','gomaxprocs':2,'gomemlimitBytes':536870912,'numCPUVisible':2,'statusReadError':''}
 baseline=[{'fd':0,'target':'/dev/null'},{'fd':1,'target':'pipe:[1]'},{'fd':2,'target':'pipe:[2]'}]
 empty_diff={'added':[],'removed':[],'changed':[]}
 affinity_control={'platformAllowsRestriction':True,'applied':False,'originalAllowedList':'0-1','requestedCpuList':'0,1','observedTaskAffinities':task_affinity,'finalVerification':{'platformAllowsRestriction':True,'applied':False,'originalAllowedList':'0-1','requestedCpuList':'0,1','observedTaskAffinities':task_affinity}}
 install={'case':'installed-native-synthetic-pass','mode':'installed-native','fixturePackage':PACKAGE,'uid':10123,'effectiveUID':10123,'probePath':PROBE,'probeMode':'-rwxr-xr-x','probeWritable':False,'nativeLibraryDir':NATIVE,'nativeLibraryDirMode':'drwxr-xr-x','nativeLibraryDirWritable':False,'coreMode':'-rwxr-xr-x','coreWritable':False,'coreSha256':CORE_SHA,'scopedCostFallbackTCPUDP':True,'boundedCleanup':True,'affinityControl':affinity_control,'resourcesBefore':before,'resourcesAfter':copy.deepcopy(before),'standaloneOnly':True}
 a_members=['display primary Ω (2)','display equal Ω','display cost x9']
 b_members=['scope β runtime']
 def traffic(name,adapter,members):
  deltas={label:([2,2] if label==adapter else [0,0]) for label in ('primary','alternate','observer-only','fallback','replacement')}
  return row(name+'-tcp-udp',expectedAdapter=adapter,tcpEchoDelta=2,udpEchoDelta=2,actualReturnedAdapterProvedByDistinctOwnedRelay=True,perAdapterTCPUDPDelta=deltas)
 rows=[
  install,
  row('capabilities',exitCode=0,deadline=False,reaped=True),
  row('version',argv=['-v'],exitCode=0,elapsedMs=1,reaped=True,deadline=False,ownedProcessFDDelta={'beforeCount':3,'afterCount':3,'beforeTargets':baseline,'afterTargets':baseline,'diff':empty_diff}),
  row('installed-native-cli-resource-audit',openFDCount=3,fdTargets=baseline,fdTargetDiff=empty_diff),
  row('authenticated-version',CLIequalsREST=True),
  row('installed-native-basic-burst-resource-audit',openFDCount=3,fdTargets=baseline,fdTargetDiff=empty_diff),
  row('installed-native-semantic-resource-audit',openFDCount=3,fdTargets=baseline,fdTargetDiff=empty_diff),
  row('installed-native-resource-audit',resourcesBefore=before,resourcesAfter=copy.deepcopy(before),fdTargetDiff=empty_diff),
  row('semantic-scope-a-start',pid=5001,ppid=4242,startTicks=98766,uid=10123,effectiveUid=10123,selinuxContext=CONTEXT,exe=CORE,mappedExecutableSha256=CORE_SHA,expectedExecutableSha256=CORE_SHA,deadlineSeconds=90,resources={'GOMAXPROCS':2,'GOMEMLIMIT':'512MiB','affinity':[0,1],'taskAffinities':[{'tid':5001,'allowedList':'0-1','allowedCpus':[0,1]}]}),
  row('semantic-scope-a-stop',pid=5001,ppid=4242,startTicks=98766,uid=10123,effectiveUid=10123,selinuxContext=CONTEXT,deadline=False,reaped=True,exitCode=0,waitError='<nil>',shutdownEscalated=False,signalError='',logCloseError=''),
  row('semantic-scope-a-membership',runtimeMembers=a_members),traffic('semantic-scope-a','primary',a_members),
  row('semantic-scope-b-membership',runtimeMembers=b_members),traffic('semantic-scope-b','alternate',b_members),
  row('semantic-old-identity-tcp-udp',expectedAdapter='primary',tcpEchoDelta=2,udpEchoDelta=2,actualReturnedAdapterProvedByDistinctOwnedRelay=True,perAdapterTCPUDPDelta={'primary':[2,2],'alternate':[0,0],'observer-only':[0,0],'fallback':[0,0],'replacement':[0,0]}),
  row('semantic-old-route-survives-refusal-tcp-udp',expectedAdapter='primary',tcpEchoDelta=2,udpEchoDelta=2,actualReturnedAdapterProvedByDistinctOwnedRelay=True,perAdapterTCPUDPDelta={'primary':[2,2],'alternate':[0,0],'observer-only':[0,0],'fallback':[0,0],'replacement':[0,0]}),
  row('semantic-new-identity-tcp-udp',expectedAdapter='replacement',tcpEchoDelta=2,udpEchoDelta=2,actualReturnedAdapterProvedByDistinctOwnedRelay=True,perAdapterTCPUDPDelta={'primary':[0,0],'alternate':[0,0],'observer-only':[0,0],'fallback':[0,0],'replacement':[2,2]}),
  row('semantic-explicit-fallback',primaryTCPDelta=0,primaryUDPDelta=0,alternateTCPDelta=0,alternateUDPDelta=0,fallbackTCPDelta=2,fallbackUDPDelta=2,controlledEchoTCPDelta=2,controlledEchoUDPDelta=2),
  row('semantic-same-name-replacement',reloadStatus=204,newEndpointProbeObserved=True,applicationTCPUDPOnReplacement=True,retiredOldEndpointProbeDeltaAfterReload=0,oldTargetPort=41001,newTargetPort=41002),
  row('semantic-same-name-rejected-update',status=400,oldRouteStillCarriesTCPUDP=True,response={'message':'required-capabilities[1]: unsupported contract revision'}),
  row('semantic-observer-removed',reloadStatus=204,lastLeaseRetired=True,replacementProbeDeltaAfterRemoval=0),
  row('semantic-direct-reject-runtime',runtimeMembers=['named direct A','named direct B','named reject'],directHTTPMeasurements=2,controlledEchoTCPDelta=2,controlledEchoUDPDelta=2,fallbackTCPDelta=0,fallbackUDPDelta=0,directSubjectsRemainDistinct=True,rejectSubjectDoesNotReceiveApplicationTraffic=True),
  row('basic-mixed-dns-routes',mixedL3L7=True,primaryTCPDelta=1,primaryUDPDelta=1,fallbackTCPDelta=0,fallbackUDPDelta=0,directTCPDelta=1,directUDPDelta=1,tcpEchoDelta=2,udpEchoDelta=2),
  *[row(name,argv=['-t','-d','/private/home','-f','/private/config.yaml'],exitCode=code,deadline=False,reaped=True,ownedProcessFDDelta={'beforeCount':3,'afterCount':3,'beforeTargets':baseline,'afterTargets':baseline,'diff':empty_diff}) for name,code in {'legacy':0,'known-revisions':0,'scoped-only-requirement-no-map':0,'unknown-requirement':1,'future-revision':1,'future-scoped-revision':1,'malformed-requirement':1,'requirement-schema':1,'quoted-revision':1,'duplicate-requirement':1,'unsupported-mode':1,'unsupported-method':1,'unprotected-connectivity':1,'malformed-yaml':1,'mapping-missing-scoped-admission':1,'mapping-missing-finite-admission':1,'mapping-requires-optin-admission':1,'scoped-only-no-mapping-admission':0,'scoped-direct-reject-positive':0,'scoped-ambiguous-runtime-alias-rejected':1,'scoped-duplicate-original-tag-rejected':1,'scoped-expanded-group-target-rejected':1,'scoped-multiuser-expansion-rejected':1,'scoped-endpoint-expansion-rejected':1}.items()],
  *[row(name,exitCode=code,accepted=(code==0),expectedError='typed contract refusal',errorMatched=True,networkRequestDelta=0,networkStarted=False) for name,code in {'scoped-direct-reject-positive':0,'scoped-ambiguous-runtime-alias-rejected':1,'scoped-duplicate-original-tag-rejected':1,'scoped-expanded-group-target-rejected':1,'scoped-multiuser-expansion-rejected':1,'scoped-endpoint-expansion-rejected':1}.items()],
  row('PASS',allOwnedCoreProcessesReaped=True,standaloneOnly=True),
 ]
 return rows

def make_tree(root):
 native_dir=NATIVE; core=CORE; probe=PROBE
 summary={'result':'PASS','exitCode':0,'probeExitCode':0,'uid':10123,'effectiveUid':10123,'childUid':10123,'childEffectiveUid':10123,'package':PACKAGE,'version':'v1.19.34-local-stage8-da129c9','abi':ABI,'selinuxContext':CONTEXT,'nativeLibraryDir':native_dir,'installedApk':f'/data/app/~~owned/{PACKAGE}/base.apk','core':core,'coreSize':VERIFY.CORE[ABI][1],'coreSha256':CORE_SHA,'probe':probe,'probeSha256':PROBE_SHA,'stdout':f'{native_dir}/probe.stdout','stderr':f'{native_dir}/probe.stderr','stdoutBytes':0,'stdoutTotalBytes':0,'stdoutTruncated':False,'stderrBytes':0,'stderrTotalBytes':0,'stderrTruncated':False,'childReaped':True,'streamsDrained':True,'boundedCleanup':True,'elapsedMs':1234}
 records=valid_records()
 raw={'result':'PASS','exitCode':0,'mode':'installed-native','fixturePackage':PACKAGE,'uid':10123,'effectiveUID':10123,'coreSha256':CORE_SHA,'selectedPath':core,'capabilities':{'meta':True,'schemaVersion':1,'implementation':'mihomet-core','version':'v1.19.34-local-stage8-da129c9','capabilities':[{'id':x,'revision':1} for x in ('mihomet.least-load.native-bounded-burst','mihomet.reality.mldsa65-verify','mihomet.least-load.xray-observatory-finite','mihomet.least-load.scoped-subjects')]},'records':records}
 (root/'stage9-work').mkdir(parents=True)
 (root/'stage9-summary.json').write_text(json.dumps(summary))
 (root/'stage9-probe-result.json').write_text(json.dumps(raw))
 (root/'stage9-work/result.json').write_text(json.dumps(raw))
 (root/'stage9-work/progress.json').write_text(json.dumps(records))
 request={'method':'GET','path':'/body','headers':{'User-Agent':['stage9-test'],'Sec-Fetch-Mode':['navigate']},'tls':False}
 runtime_evidence={'requests':[request],'relayHits':{'primary/tcp/45001':18,'primary/udp/45002':18},'dnsQueries':1,'defaultTLSVerificationNeverDisabled':True,'testRootIsExplicitProcessEnv':True,'serverTLSErrors':[],'stallLifetimes':[],'bodyCancelled':1}
 semantic_evidence={'requests':[request],'relayHits':{'primary/tcp/45001':6,'primary/udp/45002':6,'alternate/tcp/45003':2,'alternate/udp/45004':2,'replacement/tcp/45005':2,'replacement/udp/45006':2,'fallback/tcp/45007':2,'fallback/udp/45008':2},'dnsQueries':0,'defaultTLSVerificationNeverDisabled':True,'testRootIsExplicitProcessEnv':True,'serverTLSErrors':[],'stallLifetimes':[],'bodyCancelled':0}
 (root/'stage9-work/loopback-runtime-evidence.json').write_text(json.dumps(runtime_evidence))
 (root/'stage9-work/loopback-semantic-evidence.json').write_text(json.dumps(semantic_evidence))
 (root/'instrumentation-command.json').write_text(json.dumps({'argv':['adb','-s',EXPECTED['serial'],'shell','am','instrument','-w',PACKAGE+'/.Stage9Instrumentation'],'exitCode':0,'timedOut':False,'stdout':'INSTRUMENTATION_RESULT: boundedCleanup=true\nINSTRUMENTATION_RESULT: childReaped=true\nINSTRUMENTATION_RESULT: streamsDrained=true\nINSTRUMENTATION_RESULT: exitCode=0\nINSTRUMENTATION_RESULT: probeExitCode=0\nINSTRUMENTATION_RESULT: result=PASS\nINSTRUMENTATION_RESULT: package='+PACKAGE+'\nINSTRUMENTATION_RESULT: version=v1.19.34-local-stage8-da129c9\nINSTRUMENTATION_RESULT: abi='+ABI+'\nINSTRUMENTATION_RESULT: uid=10123\nINSTRUMENTATION_RESULT: effectiveUid=10123\nINSTRUMENTATION_CODE: 0\n','stderr':''}))
 return summary,raw

class InstalledNativeReaderTests(unittest.TestCase):
 def fresh(self):
  temp=tempfile.TemporaryDirectory(); root=pathlib.Path(temp.name); summary,raw=make_tree(root); return temp,root,summary,raw
 def validate(self,root,device=DEVICE,expected=EXPECTED): return VERIFY.validate_tree(root,expected,device)
 def test_valid_x86_evidence_shape(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); self.assertEqual(self.validate(r)['status'],'PASS')
 def test_implementation_must_use_exact_downstream_id(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup)
  raw['capabilities']['implementation']='mihomo-core'
  self._write_raw(r,raw)
  self.assertRaisesRegex(VERIFY.EvidenceError,'implementation mismatch',self.validate,r)
 def test_instrumentation_terminal_code_and_fixture_identity_are_mandatory(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); path=r/'instrumentation-command.json'; good=json.loads(path.read_text())
  for mutate in (lambda x:x.update(stdout=x['stdout'].replace('INSTRUMENTATION_CODE: 0','INSTRUMENTATION_CODE: 1')),lambda x:x.update(stdout=x['stdout'].replace('result=PASS','result=FAIL')),lambda x:x.update(stdout=x['stdout'].replace('probeExitCode=0','probeExitCode=1')),lambda x:x.update(timedOut=True)):
   bad=copy.deepcopy(good); mutate(bad); path.write_text(json.dumps(bad))
   with self.assertRaises(VERIFY.EvidenceError): self.validate(r)
  path.write_text(json.dumps(good))
  nested={'command':good,'stdout':good['stdout'],'stderr':good['stderr']}
  path.write_text(json.dumps(nested))
  with self.assertRaises(VERIFY.EvidenceError): self.validate(r)

 def test_scoped_admission_requires_process_and_diagnostic_rows(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup)
  rows=raw['records']
  execution=next(x for x in rows if x.get('case')=='scoped-ambiguous-runtime-alias-rejected' and 'argv' in x)
  rows.remove(execution); self._write_raw(r,raw)
  self.assertRaisesRegex(VERIFY.EvidenceError,'process receipt failed',self.validate,r)
  rows.append(execution); diagnostic=next(x for x in rows if x.get('case')=='scoped-ambiguous-runtime-alias-rejected' and 'expectedError' in x)
  rows.remove(diagnostic); self._write_raw(r,raw)
  self.assertRaisesRegex(VERIFY.EvidenceError,'exact diagnostic/no-network proof',self.validate,r)

 def test_exact_mapping_admission_command_required(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup)
  for base in ('mapping-missing-scoped','mapping-missing-finite','mapping-requires-optin','scoped-only-no-mapping'):
   execution=next(row for row in raw['records'] if row['case']==base+'-admission')
   original=execution.copy()
   for change in ({'case':base},{'argv':['-v']},{'deadline':True},{'reaped':False}):
    with self.subTest(base=base,change=change):
     execution.update(change); self._write_raw(r,raw)
     self.assertRaisesRegex(VERIFY.EvidenceError,'process receipt failed',self.validate,r)
     execution.update(original)

 def test_probe_identity_must_match_java_on_both_snapshots(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup)
  for name in ('resourcesBefore','resourcesAfter'):
   snap=raw['records'][0][name]; original=snap.copy()
   for update in ({'selinuxContext':CONTEXT+chr(0)},{'selinuxContext':'u:r:untrusted_app:s0:c7'},{'uid':2000},{'effectiveUID':0}):
    with self.subTest(name=name,update=update):
     snap.update(update); self._write_raw(r,raw)
     self.assertRaisesRegex(VERIFY.EvidenceError,'probe UID or SELinux context',self.validate,r)
     snap.update(original)

 def test_instrumentation_cannot_hide_failure_or_wrong_device_behind_pass(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup)
  path=r/'instrumentation-command.json'; good=json.loads(path.read_text())
  for extra in ('INSTRUMENTATION_RESULT: shortMsg=Process crashed.', 'INSTRUMENTATION_RESULT: stream=FAILURES!!!', 'INSTRUMENTATION_STATUS: numtests=0','INSTRUMENTATION_CODE: 0','INSTRUMENTATION_RESULT: result=PASS'):
   with self.subTest(extra=extra):
    path.write_text(json.dumps(dict(good,stdout=extra+chr(10)+good['stdout'])))
    self.assertRaises(VERIFY.EvidenceError,self.validate,r)
  for argv in (good['argv'][-2:],['adb','-s','emulator-5554',*good['argv'][3:]]):
   path.write_text(json.dumps(dict(good,argv=argv)))
   self.assertRaisesRegex(VERIFY.EvidenceError,'exact fixture entry point',self.validate,r)

 def test_wrong_package_rejected(self):
  t,r,s,_=self.fresh(); self.addCleanup(t.cleanup); s['package']='org.mihomet.app'; (r/'stage9-summary.json').write_text(json.dumps(s)); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_wrong_core_hash_rejected(self):
  t,r,s,_=self.fresh(); self.addCleanup(t.cleanup); s['coreSha256']='0'*64; (r/'stage9-summary.json').write_text(json.dumps(s)); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_core_path_outside_installed_native_dir_rejected(self):
  t,r,s,raw=self.fresh(); self.addCleanup(t.cleanup); s['core']='/data/user/0/'+PACKAGE+'/files/libmihomo-x86_64.so'; raw['selectedPath']=s['core']; (r/'stage9-summary.json').write_text(json.dumps(s)); self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'expected files in installed nativeLibraryDir',self.validate,r)
 def test_truncated_child_output_rejected(self):
  t,r,s,_=self.fresh(); self.addCleanup(t.cleanup); s['stdoutTotalBytes']=1024*1024+1; s['stdoutTruncated']=True; (r/'stage9-summary.json').write_text(json.dumps(s)); self.assertRaisesRegex(VERIFY.EvidenceError,'capture was truncated',self.validate,r)
 def test_shell_uid_rejected(self):
  t,r,s,raw=self.fresh(); self.addCleanup(t.cleanup); s['uid']=s['effectiveUid']=s['childUid']=s['childEffectiveUid']=2000; (r/'stage9-summary.json').write_text(json.dumps(s)); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_missing_native_file_rejected(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); (r/'stage9-work/result.json').unlink(); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_effectively_writable_image_rejected(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); raw['records'][0]['coreWritable']=True; (r/'stage9-probe-result.json').write_text(json.dumps(raw)); (r/'stage9-work/result.json').write_text(json.dumps(raw)); (r/'stage9-work/progress.json').write_text(json.dumps(raw['records'])); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_copied_data_image_rejected(self):
  t,r,s,raw=self.fresh(); self.addCleanup(t.cleanup); s['nativeLibraryDir']='/data/user/0/'+PACKAGE+'/files'; s['core']=s['nativeLibraryDir']+'/libmihomo-x86_64.so'; raw['selectedPath']=s['core']; (r/'stage9-summary.json').write_text(json.dumps(s)); (r/'stage9-probe-result.json').write_text(json.dumps(raw)); (r/'stage9-work/result.json').write_text(json.dumps(raw)); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_wrong_abi_rejected(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); device=dict(DEVICE,abi='arm64-v8a'); self.assertRaises(VERIFY.EvidenceError,self.validate,r,device=device)
 def test_wrong_api_rejected(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); device=dict(DEVICE,api=26); self.assertRaises(VERIFY.EvidenceError,self.validate,r,device=device)
 def test_preexisting_fixture_rejected(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); device=dict(DEVICE,fixturePackagePreexisting=True); self.assertRaises(VERIFY.EvidenceError,self.validate,r,device=device)
 def test_changed_mihomo_pid_rejected(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); device=dict(DEVICE,mihomoAfter={'versionName':None,'pid':'901'}); self.assertRaises(VERIFY.EvidenceError,self.validate,r,device=device)
 def test_failed_mihomo_readback_rejected(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); failed=dict(MIHOMO,listCommandExit=1); device=dict(DEVICE,mihomoBefore=failed,mihomoAfter=copy.deepcopy(failed)); self.assertRaisesRegex(VERIFY.EvidenceError,'readback did not complete',self.validate,r,device=device)
 def test_requested_cleanup_must_be_confirmed(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); device=dict(DEVICE,fixtureUninstalled=False); self.assertRaisesRegex(VERIFY.EvidenceError,'removal of its owned fixture',self.validate,r,device=device)
 def test_allowed_affinity_must_be_applied_to_all_probe_tasks(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); install=raw['records'][0]; install['resourcesAfter']['taskAffinities'][0].update(allowedList='0-2',allowedCpus=[0,1,2]); self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'exceeded the inherited two-CPU set',self.validate,r)
 def test_platform_denial_is_explicit_and_uses_two_gomaxprocs(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); install=raw['records'][0]; ctl=install['affinityControl']; ctl['platformAllowsRestriction']=False; ctl['restrictionError']='operation not permitted'; ctl.pop('finalVerification'); ctl['observedTaskAffinities'][0]={'tid':4242,'allowedList':'0-3','allowedCpus':[0,1,2,3]}
  for key in ('resourcesBefore','resourcesAfter'):
   install[key]['cpuAffinityAllowedList']='0-3'; install[key]['taskAffinities']=[{'tid':4242,'allowedList':'0-3','allowedCpus':[0,1,2,3]}]
  self._write_raw(r,raw); self.assertEqual(self.validate(r)['status'],'PASS')
 def test_child_must_inherit_restricted_affinity_when_available(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-scope-a-start'); row['resources']['affinity']=[0,1,2]; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'core child did not inherit',self.validate,r)
 def test_core_child_must_inherit_ordinary_app_uid(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-scope-a-start'); row['uid']=2000; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'UID/EUID differs',self.validate,r)
 def test_core_child_must_map_exact_installed_core(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-scope-a-start'); row['mappedExecutableSha256']='0'*64; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'mapped core executable identity mismatch',self.validate,r)
 def test_core_child_must_have_matching_clean_stop_receipt(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-scope-a-stop'); row['reaped']=False; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'did not exit cleanly',self.validate,r)
 def test_unreaped_child_rejected(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); raw['records'][-1]['allOwnedCoreProcessesReaped']=False; (r/'stage9-probe-result.json').write_text(json.dumps(raw)); (r/'stage9-work/result.json').write_text(json.dumps(raw)); (r/'stage9-work/progress.json').write_text(json.dumps(raw['records'])); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_missing_command_fd_delta_rejected(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); del next(x for x in raw['records'] if x.get('case')=='version')['ownedProcessFDDelta']; self._write_raw(r,raw); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_mismatched_phase_fd_diff_rejected(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); next(x for x in raw['records'] if x.get('case')=='installed-native-cli-resource-audit')['fdTargetDiff']['added']=[{'fd':12,'target':'pipe:[12]'}]; self._write_raw(r,raw); self.assertRaises(VERIFY.EvidenceError,self.validate,r)
 def test_persistent_pipe_fd_rejected(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup)
  install=raw['records'][0]; leaked={'fd':12,'target':'pipe:[12]'}; install['resourcesAfter']['fdTargets'].append(leaked); install['resourcesAfter']['openFDCount']+=1
  audit=next(row for row in raw['records'] if row.get('case')=='installed-native-resource-audit'); audit['resourcesAfter']=copy.deepcopy(install['resourcesAfter']); audit['fdTargetDiff']={'added':[leaked],'removed':[],'changed':[]}
  self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'retained or changed FDs',self.validate,r)
 def test_semantic_loopback_counters_must_cover_route_receipts(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); p=r/'stage9-work/loopback-semantic-evidence.json'; d=json.loads(p.read_text()); d['relayHits']['primary/tcp/45001']=1; p.write_text(json.dumps(d)); self.assertRaisesRegex(VERIFY.EvidenceError,'below the receipts',self.validate,r)
 def test_runtime_navigation_headers_are_required_in_raw_requests(self):
  t,r,_,_=self.fresh(); self.addCleanup(t.cleanup); p=r/'stage9-work/loopback-runtime-evidence.json'; d=json.loads(p.read_text()); d['requests'][0]['headers'].pop('Sec-Fetch-Mode'); p.write_text(json.dumps(d)); self.assertRaisesRegex(VERIFY.EvidenceError,'navigation headers',self.validate,r)
 def test_replacement_requires_old_endpoint_retirement(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-same-name-replacement'); row['retiredOldEndpointProbeDeltaAfterReload']=1; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'old endpoint retirement',self.validate,r)
 def test_rejected_update_must_preserve_old_route(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-same-name-rejected-update'); row['oldRouteStillCarriesTCPUDP']=False; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'preserve the working old TCP/UDP route',self.validate,r)
 def test_direct_reject_requires_controlled_traffic(self):
  t,r,_,raw=self.fresh(); self.addCleanup(t.cleanup); row=next(x for x in raw['records'] if x.get('case')=='semantic-direct-reject-runtime'); row['controlledEchoUDPDelta']=0; self._write_raw(r,raw); self.assertRaisesRegex(VERIFY.EvidenceError,'DIRECT/REJECT control',self.validate,r)
 def _write_raw(self,root,raw):
  for rel,value in (('stage9-probe-result.json',raw),('stage9-work/result.json',raw),('stage9-work/progress.json',raw['records'])):
   (root/rel).write_text(json.dumps(value))

if __name__=='__main__': unittest.main(verbosity=2)
