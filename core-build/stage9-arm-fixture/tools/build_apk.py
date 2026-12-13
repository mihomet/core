#!/usr/bin/env python3
"""Package one signed stage9 fixture APK using only cached JDK/Android SDK tools."""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, re, shutil, subprocess, tempfile, time, zipfile

ROOT=pathlib.Path(__file__).resolve().parents[3]
FIXTURE=ROOT/'core-build/stage9-arm-fixture/fixture/src/main'
STAGE8=pathlib.Path('/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/outputs/core-stage8-android-qualification')
STAGE8_MANIFEST_SHA='2d0d61f1bbc1a7b3ee917b2a520639796921d8240ef118d50203675e45e52bcc'
STAGE8_RECEIPT=pathlib.Path('/home/misha/Projects/mihomet-collaboration/goals-2026-12-11/core-stage8-review/final-delivery-readback/receipt.json')
STAGE8_RECEIPT_SHA='00dbbede199cf50ee248218678c1f7127d401d63858e031b871e2b0e6300db90'
CORE={
 'arm64-v8a':('arm64-v8a/libmihomo-arm64-v8a.so','libmihomo-arm64-v8a.so','5ae1a1a01cca25e6bd50e92cfb000fd685c6ee1d14fafb46e0cbe40c4a0cd8b9',64425856),
 'x86_64':('x86_64/libmihomo-x86_64.so','libmihomo-x86_64.so','60a55a595be03e87b13d78a4be52c0d83fae779d61ced8ebd09e20503825131d',69268384),
}

def sha(path:pathlib.Path)->str:
 h=hashlib.sha256()
 with path.open('rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
 return h.hexdigest()

def require_probe_builder(receipt:dict,builder_path:pathlib.Path)->str:
 expected=sha(builder_path)
 if receipt.get('builderScriptSha256')!=expected:
  raise RuntimeError('probe build receipt was produced by a different build_probes.py source')
 return expected

def validate_badging(output:str)->None:
 if "package: name='org.mihomet.corequalification.stage9'" not in output:
  raise RuntimeError('APK package name mismatch')
 if 'application-debuggable' not in output:
  raise RuntimeError('APK manifest is not debuggable')
 if 'launchable-activity:' in output:
  raise RuntimeError('fixture unexpectedly has a launcher')
 if 'android.permission.INTERNET' not in output:
  raise RuntimeError('fixture missing only required INTERNET permission')

def parse_debug_signer(output:str)->dict:
 if re.search(r'(?m)^Verifies\s*$',output) is None: raise RuntimeError('APK signature verification did not report Verifies')
 if re.search(r'(?m)^Verified using v2 scheme \(APK Signature Scheme v2\): true$',output) is None:
  raise RuntimeError('APK is not verified with signature scheme v2')
 count=re.search(r'(?m)^Number of signers: ([0-9]+)$',output)
 if count is None or count.group(1)!='1': raise RuntimeError('APK must have exactly one signer')
 dn=re.search(r'(?m)^Signer #1 certificate DN: (.+)$',output)
 if dn is None or re.search(r'(?:^|, )CN=Android Debug(?:,|$)',dn.group(1)) is None:
  raise RuntimeError('APK signer is not the Android debug certificate')
 digest=re.search(r'(?m)^Signer #1 certificate SHA-256 digest: ([0-9a-fA-F]{64})$',output)
 if digest is None: raise RuntimeError('APK signer certificate SHA-256 digest is missing')
 return {'certificateDn':dn.group(1),'certificateSha256':digest.group(1).lower(),'signatureScheme':'v2'}

class BuildCommandError(RuntimeError):
 def __init__(self, command:dict):
  self.command=command
  argv=command['argv']
  stderr=command['stderr']
  super().__init__(f"command failed ({command['exitCode']}): {argv[0]} {argv[1:]}\n{stderr[-4000:]}")

def run(argv:list[str], cwd:pathlib.Path|None=None, logbase:pathlib.Path|None=None, env:dict|None=None)->dict:
 start=time.time()
 p=subprocess.run(argv,cwd=cwd,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 row={'argv':argv,'exitCode':p.returncode,'elapsedSeconds':round(time.time()-start,3),'stdout':p.stdout,'stderr':p.stderr}
 if logbase:
  logbase.with_suffix('.stdout.log').write_text(p.stdout)
  logbase.with_suffix('.stderr.log').write_text(p.stderr)
 if p.returncode: raise BuildCommandError(row)
 return row

def failed_build_receipt(receipt:dict,commands:list[dict],error:Exception)->dict:
 failed_command=getattr(error,'command',None)
 if isinstance(failed_command,dict):
  commands=[*commands,failed_command]
 receipt['status']='FAIL'
 receipt['error']=str(error)
 receipt['commands']=list(commands)
 receipt['finishedAtUnix']=time.time()
 return receipt

def main()->int:
 ap=argparse.ArgumentParser()
 ap.add_argument('--abi',choices=sorted(CORE),required=True)
 ap.add_argument('--probe-dir',type=pathlib.Path,required=True)
 ap.add_argument('--output-dir',type=pathlib.Path,required=True)
 ap.add_argument('--sdk',type=pathlib.Path,default=pathlib.Path('/home/misha/Android/Sdk'))
 ap.add_argument('--jdk',type=pathlib.Path,default=pathlib.Path('/home/misha/.jdks/jdk-21'))
 args=ap.parse_args()
 out=args.output_dir.resolve(); out.mkdir(parents=True,exist_ok=False)
 receipt={'status':'running','abi':args.abi,'apkBuilderScriptSha256':sha(pathlib.Path(__file__).resolve()),'sourceRoot':str(FIXTURE),'stage8Bundle':str(STAGE8),'stage8ManifestSha256':None,'stage8ReceiptSha256':None,'commands':[],'inputs':{},'apk':None}
 commands=receipt['commands']
 try:
  manifest=STAGE8/'SHA256SUMS.json'
  if sha(manifest)!=STAGE8_MANIFEST_SHA: raise RuntimeError('accepted stage8 manifest SHA mismatch')
  if sha(STAGE8_RECEIPT)!=STAGE8_RECEIPT_SHA: raise RuntimeError('accepted stage8 independent receipt SHA mismatch')
  receipt['stage8ManifestSha256']=sha(manifest); receipt['stage8ReceiptSha256']=sha(STAGE8_RECEIPT)
  if not (args.probe_dir/'probe-build.json').is_file(): raise RuntimeError('fresh cross-ABI probe-build.json missing')
  probe_receipt=json.loads((args.probe_dir/'probe-build.json').read_text())
  if probe_receipt.get('status')!='PASS': raise RuntimeError('probe build receipt is not PASS')
  expected_probe_builder=require_probe_builder(probe_receipt,ROOT/'core-build/stage9-arm-fixture/tools/build_probes.py')
  current_probe_sources={p.name:sha(p) for p in sorted((ROOT/'core-build/android-probe').glob('*.go'))}
  if probe_receipt.get('sourceFiles')!=current_probe_sources or probe_receipt.get('sourceFilesAfter')!=current_probe_sources:
   raise RuntimeError('probe build source map does not equal current source')
  java_source=(FIXTURE/'java/org/mihomet/corequalification/stage9/Stage9Instrumentation.java').read_text()
  arm_probe=probe_receipt.get('artifacts',{}).get('arm64-v8a',{}).get('sha256')
  x86_probe=probe_receipt.get('artifacts',{}).get('x86_64',{}).get('sha256')
  if not arm_probe or not x86_probe or f'ARM64_PROBE_SHA = \"{arm_probe}\"' not in java_source or f'X86_64_PROBE_SHA = \"{x86_probe}\"' not in java_source:
   raise RuntimeError('Java installed-probe hash constants do not match current fresh probe build')
  probe_row=probe_receipt.get('artifacts',{}).get(args.abi)
  if not probe_row: raise RuntimeError(f'probe build receipt lacks {args.abi}')
  probe=pathlib.Path(probe_row['path'])
  if sha(probe)!=probe_row['sha256']: raise RuntimeError('probe build artifact hash mismatch')
  core_rel,core_name,expected_core_sha,expected_size=CORE[args.abi]
  core=STAGE8/'evidence/build'/core_rel
  if not core.is_file() or core.stat().st_size!=expected_size or sha(core)!=expected_core_sha:
   raise RuntimeError(f'accepted core input identity mismatch for {args.abi}')
  source_files=[FIXTURE/'AndroidManifest.xml',FIXTURE/'java/org/mihomet/corequalification/stage9/Stage9Instrumentation.java',*sorted((FIXTURE/'res').rglob('*'))]
  source_files=[p for p in source_files if p.is_file()]
  keystore=pathlib.Path.home()/'.android/debug.keystore'
  receipt['inputs']={'corePath':str(core),'coreBytes':core.stat().st_size,'coreSha256':sha(core),'probePath':str(probe),'probeBytes':probe.stat().st_size,'probeSha256':sha(probe),'probeBuildReceiptSha256':sha(args.probe_dir/'probe-build.json'),'probeBuilderScriptSha256':expected_probe_builder,'probeSourceFiles':current_probe_sources,'fixtureSources':{str(p.relative_to(ROOT)):sha(p) for p in source_files},'debugKeystorePath':str(keystore),'debugKeystoreSha256':sha(keystore)}
  build_tools=args.sdk/'build-tools/35.0.0'
  android_jar=args.sdk/'platforms/android-35/android.jar'
  javac=args.jdk/'bin/javac'; d8=build_tools/'d8'; aapt2=build_tools/'aapt2'; zipalign=build_tools/'zipalign'; apksigner=build_tools/'apksigner'; aapt=build_tools/'aapt'
  for tool in [javac,d8,aapt2,zipalign,apksigner,aapt,android_jar,keystore]:
   if not tool.is_file(): raise RuntimeError(f'missing cached SDK/JDK input: {tool}')
  env=os.environ.copy(); env['JAVA_HOME']=str(args.jdk); env['PATH']=str(args.jdk/'bin')+os.pathsep+env.get('PATH',''); env['JAVA_TOOL_OPTIONS']='-XX:ActiveProcessorCount=2 -Xmx1024m'
  with tempfile.TemporaryDirectory(prefix=f'stage9-{args.abi}-',dir=out) as td:
   tmp=pathlib.Path(td); compiled=tmp/'compiled-res.zip'; base=tmp/'base.apk'; classes=tmp/'classes'; dex=tmp/'dex'; dex.mkdir(); classes.mkdir()
   commands.append(run([str(aapt2),'compile','--dir',str(FIXTURE/'res'),'-o',str(compiled)],logbase=out/'aapt2-compile'))
   commands.append(run([str(aapt2),'link','-o',str(base),'-I',str(android_jar),'--manifest',str(FIXTURE/'AndroidManifest.xml'),'--min-sdk-version','26','--target-sdk-version','35','--version-code','1','--version-name','0.1-stage9','--debug-mode','--auto-add-overlay','-R',str(compiled)],logbase=out/'aapt2-link'))
   java_files=sorted((FIXTURE/'java').rglob('*.java'))
   commands.append(run([str(javac),'-source','8','-target','8','-classpath',str(android_jar),'-d',str(classes),*[str(p) for p in java_files]],logbase=out/'javac',env=env))
   class_files=sorted(classes.rglob('*.class'))
   commands.append(run([str(d8),'--lib',str(android_jar),'--min-api','26','--output',str(dex),*[str(p) for p in class_files]],logbase=out/'d8',env=env))
   work=tmp/'ziproot'; work.mkdir(); shutil.copy2(base,work/'unsigned.apk'); shutil.copy2(dex/'classes.dex',work/'classes.dex')
   libdir=work/'lib'/args.abi; libdir.mkdir(parents=True)
   shutil.copyfile(core,libdir/core_name); shutil.copyfile(probe,libdir/'libstage9probe.so')
   for p in [work/'classes.dex',libdir/core_name,libdir/'libstage9probe.so']: p.chmod(0o755)
   commands.append(run(['zip','-0','-q','unsigned.apk','classes.dex',f'lib/{args.abi}/{core_name}',f'lib/{args.abi}/libstage9probe.so'],cwd=work,logbase=out/'zip-native'))
   aligned=tmp/'aligned.apk'
   commands.append(run([str(zipalign),'-P','16','4',str(work/'unsigned.apk'),str(aligned)],logbase=out/'zipalign'))
   apk=out/f'stage9-fixture-{args.abi}-debug.apk'
   commands.append(run([str(apksigner),'sign','--ks',str(keystore),'--ks-key-alias','androiddebugkey','--ks-pass','pass:android','--key-pass','pass:android','--out',str(apk),str(aligned)],logbase=out/'apksigner-sign',env=env))
  signer_verification=run([str(apksigner),'verify','--verbose','--print-certs',str(apk)],logbase=out/'apksigner-verify',env=env)
  commands.append(signer_verification)
  debug_signer=parse_debug_signer(signer_verification['stdout'])
  commands.append(run([str(zipalign),'-c','-P','16','4',str(apk)],logbase=out/'zipalign-check'))
  badging=run([str(aapt),'dump','badging',str(apk)],logbase=out/'aapt-badging'); commands.append(badging)
  xmltree=run([str(aapt),'dump','xmltree',str(apk),'AndroidManifest.xml'],logbase=out/'aapt-manifest'); commands.append(xmltree)
  with zipfile.ZipFile(apk) as z:
   core_entry=f'lib/{args.abi}/{core_name}'; probe_entry=f'lib/{args.abi}/libstage9probe.so'
   info={x.filename:x for x in z.infolist()}
   if core_entry not in info or probe_entry not in info: raise RuntimeError('native entries missing from APK')
   core_info,probe_info=info[core_entry],info[probe_entry]
   if core_info.compress_type!=zipfile.ZIP_STORED or probe_info.compress_type!=zipfile.ZIP_STORED: raise RuntimeError('native library entries must be stored uncompressed')
   zcore=hashlib.sha256(z.read(core_entry)).hexdigest(); zprobe=hashlib.sha256(z.read(probe_entry)).hexdigest()
   if zcore!=expected_core_sha or zprobe!=probe_row['sha256']: raise RuntimeError('APK native entry changed from accepted source bytes')
   if (core_info.external_attr>>16)&0o111==0 or (probe_info.external_attr>>16)&0o111==0: raise RuntimeError('APK native entry lacks executable mode metadata')
  validate_badging(badging['stdout'])
  xml=xmltree['stdout']
  for marker in ['android:testOnly', 'android:extractNativeLibs', 'org.mihomet.corequalification.stage9.Stage9Instrumentation','android:allowBackup']:
   if marker not in xml and not (marker.endswith('.Stage9Instrumentation') and '.Stage9Instrumentation' in xml): raise RuntimeError(f'APK manifest lacks required marker {marker}')
  receipt['commands']=commands
  receipt['apk']={'path':str(apk),'bytes':apk.stat().st_size,'sha256':sha(apk),'coreEntry':core_entry,'coreEntrySha256':zcore,'coreEntryCompression':'stored','coreEntryMode':oct((core_info.external_attr>>16)&0o777),'probeEntry':probe_entry,'probeEntrySha256':zprobe,'probeEntryCompression':'stored','probeEntryMode':oct((probe_info.external_attr>>16)&0o777),'signingVerification':signer_verification['stdout'],'debugSigner':debug_signer,'badging':badging['stdout'],'manifestXmlTree':xml}
  receipt['status']='PASS'; receipt['finishedAtUnix']=time.time()
  (out/'build-receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
  print(json.dumps({'status':'PASS','apk':str(apk),'bytes':apk.stat().st_size,'sha256':sha(apk),'coreSha256':zcore,'probeSha256':zprobe},indent=2))
  return 0
 except Exception as e:
  failed_build_receipt(receipt,commands,e)
  (out/'build-failed.json').write_text(json.dumps(receipt,indent=2)+'\n')
  print(str(e),file=__import__('sys').stderr)
  return 1

if __name__=='__main__': raise SystemExit(main())
