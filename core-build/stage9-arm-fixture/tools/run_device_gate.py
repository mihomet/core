#!/usr/bin/env python3
"""Run the isolated test-only fixture on one explicitly identified ADB target."""
from __future__ import annotations
import argparse, hashlib, io, json, os, pathlib, re, subprocess, tarfile, time
from verify_installed_native import EvidenceError, validate_tree, validate_baseline, CORE, PACKAGE, DEVICE_FILES
from owned_avd import require_owner

ADB=pathlib.Path('/home/misha/Android/Sdk/platform-tools/adb')
MIHOMET='org.mihomet.app'
MAX_TAR=64*1024*1024

def sha(path:pathlib.Path)->str:
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
 return h.hexdigest()

def run_command(argv:list[str],timeout:int,commands:list[dict],raw:bool=False)->dict:
 if argv[:2]!=[str(ADB),'-s']: raise RuntimeError('expected explicit serial')
 ownership=require_owner(argv[2]) or {}
 started=time.time()
 try:
  p=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
  out=p.stdout if raw else p.stdout.decode('utf-8','replace')
  err=p.stderr if raw else p.stderr.decode('utf-8','replace')
  row={'argv':argv,'exitCode':p.returncode,'timedOut':False,'elapsedSeconds':round(time.time()-started,3),'stdoutBytes':len(p.stdout),'stderrBytes':len(p.stderr)}
  if not raw: row.update(stdout=out,stderr=err)
  if raw:
   row.update(stdoutSha256=hashlib.sha256(p.stdout).hexdigest(),stderr=err.decode('utf-8','replace'))
  row.update(ownership); commands.append(row)
  return {'row':row,'stdout':out,'stderr':err,'returncode':p.returncode}
 except subprocess.TimeoutExpired as e:
  stdout=e.stdout or b''; stderr=e.stderr or b''
  if not raw: stdout=stdout.decode('utf-8','replace') if isinstance(stdout,bytes) else stdout; stderr=stderr.decode('utf-8','replace') if isinstance(stderr,bytes) else stderr
  row={'argv':argv,'exitCode':None,'timedOut':True,'elapsedSeconds':round(time.time()-started,3),'stdoutBytes':len(stdout),'stderrBytes':len(stderr)}
  if not raw: row.update(stdout=stdout,stderr=stderr)
  row.update(ownership); commands.append(row)
  return {'row':row,'stdout':stdout,'stderr':stderr,'returncode':None}

def adb(serial:str,*args:str)->list[str]:
 if not serial or not all(serial.split(':',1)):
  raise ValueError('an explicit nonempty ADB serial is required')
 return [str(ADB),'-s',serial,*args]

def command_text(result:dict)->str:
 return str(result['stdout'])+'\n'+str(result['stderr'])

def write_instrumentation_command(path:pathlib.Path,instrument_command:dict)->None:
 required={'argv','exitCode','timedOut','stdout','stderr'}
 if set(instrument_command)!=required:
  raise ValueError('instrumentation command must use the flat evidence schema')
 path.write_text(json.dumps(instrument_command,indent=2)+'\n',encoding='utf-8')

def query_device(serial:str,commands:list[dict])->dict:
 fields={'api':'ro.build.version.sdk','abi':'ro.product.cpu.abi','manufacturer':'ro.product.manufacturer','model':'ro.product.model','device':'ro.product.device'}
 values={}
 for key,prop in fields.items():
  r=run_command(adb(serial,'shell','getprop',prop),20,commands)
  if r['returncode']!=0 or r['row']['timedOut']: raise RuntimeError(f'getprop failed for {prop}')
  raw=str(r['stdout']).strip()
  try: values[key]=int(raw) if key=='api' else raw
  except ValueError as e: raise RuntimeError(f'getprop {prop} is not numeric: {raw!r}') from e
 state=run_command(adb(serial,'get-state'),15,commands)
 if state['returncode']!=0 or str(state['stdout']).strip()!='device': raise RuntimeError('explicit ADB transport is not ready')
 return {'serial':serial,**values}

def mihomo_state(serial:str,commands:list[dict])->dict:
 listed=run_command(adb(serial,'shell','pm','list','packages',MIHOMET),20,commands)
 path=run_command(adb(serial,'shell','pm','path',MIHOMET),20,commands)
 dump=run_command(adb(serial,'shell','dumpsys','package',MIHOMET),30,commands)
 pid=run_command(adb(serial,'shell','pidof',MIHOMET),15,commands)
 text=str(dump['stdout'])
 version_name=re.search(r'(?m)^\s*versionName=([^\s]+)',text)
 version_code=re.search(r'(?m)^\s*versionCode=([0-9]+)',text)
 return {'listCommandExit':listed['returncode'],'listed':('package:'+MIHOMET) in str(listed['stdout']).splitlines(),'pidCommandExit':pid['returncode'],'packagePath':str(path['stdout']).strip(),'versionName':version_name.group(1) if version_name else None,'versionCode':int(version_code.group(1)) if version_code else None,'pid':str(pid['stdout']).strip() if pid['returncode']==0 else None,'pathCommandExit':path['returncode'],'dumpsysExit':dump['returncode']}

def require_unchanged_mihomet(before:dict,after:dict,abi:str)->None:
 validate_baseline(before,abi)
 if after!=before: raise EvidenceError('Mihomet identity, PID or command status changed')

def fixture_present(serial:str,commands:list[dict])->bool:
 result=run_command(adb(serial,'shell','pm','list','packages',PACKAGE),20,commands)
 if result['row']['timedOut'] or result['returncode']!=0: raise RuntimeError('could not establish fixture package preflight')
 return any(line.strip()==f'package:{PACKAGE}' for line in str(result['stdout']).splitlines())

def uninstall_owned_fixture(serial:str,commands:list[dict])->bool:
 result=run_command(adb(serial,'shell','pm','uninstall',PACKAGE),60,commands)
 if result['returncode']!=0 or result['row']['timedOut'] or 'Success' not in command_text(result):
  raise RuntimeError('owned fixture package uninstall did not report Success')
 if fixture_present(serial,commands): raise RuntimeError('owned fixture package remains installed after uninstall')
 return True

def mark_phase_readback_failure(evidence_dir:pathlib.Path,error:Exception)->bool:
 phase=evidence_dir/'phase-result.json'
 if not phase.is_file(): return False
 try:
  receipt=json.loads(phase.read_text(encoding='utf-8'))
  if not isinstance(receipt,dict): return False
  receipt['status']='FAIL'
  receipt['readbackStatus']='FAIL'
  receipt['readbackError']=str(error)
  receipt['error']='strict evidence readback failed: '+str(error)
  temporary=evidence_dir/'phase-result.json.tmp'
  temporary.write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
  os.replace(temporary,phase)
  return True
 except Exception:
  return False

def valid_installed_package_path(stdout:str)->bool:
 return any(line.strip().startswith('package:/data/app/') and line.strip().endswith('/base.apk') for line in stdout.splitlines())

def extract_tar(data:bytes,destination:pathlib.Path)->dict:
 if not data or len(data)>MAX_TAR: raise RuntimeError(f'fixture tar length outside limit: {len(data)}')
 if len(data)%512 or len(data)<1024: raise RuntimeError('truncated or contaminated fixture tar stream')
 seen=set(); total=0; count=0
 with tarfile.open(fileobj=io.BytesIO(data),mode='r:') as archive:
  members=archive.getmembers()
  # tarfile can quietly stop at the first invalid header. The remainder must
  # consist entirely of the two end-of-archive blocks and optional zero padding.
  tail=data[archive.offset:]
  if len(tail)<1024 or tail.strip(b'\0'): raise RuntimeError('incomplete fixture tar or unexpected diagnostic bytes')
  regular={m.name for m in members if m.isfile()}
  missing=set(DEVICE_FILES)-regular
  if missing: raise RuntimeError(f'incomplete fixture tar, missing {sorted(missing)}')
  destination.mkdir(parents=True,exist_ok=False)
  if len(members)>512: raise RuntimeError(f'fixture tar has too many entries: {len(members)}')
  for member in members:
   path=pathlib.PurePosixPath(member.name)
   if path.is_absolute() or '..' in path.parts or member.name in ('','.'): raise RuntimeError(f'unsafe tar path {member.name!r}')
   if not path.parts or path.parts[0] not in ('stage9-summary.json','stage9-probe-result.json','stage9-work') or str(path)!=member.name.rstrip('/'): raise RuntimeError(f'unexpected evidence path {member.name!r}')
   if member.name in seen: raise RuntimeError(f'duplicate tar path {member.name!r}')
   seen.add(member.name)
   if member.isdir():
    (destination/path).mkdir(parents=True,exist_ok=True)
    continue
   if not member.isfile(): raise RuntimeError(f'non-regular evidence entry {member.name!r}')
   total+=member.size; count+=1
   if total>MAX_TAR: raise RuntimeError('fixture evidence uncompressed size exceeds limit')
   target=destination/path; target.parent.mkdir(parents=True,exist_ok=True)
   source=archive.extractfile(member)
   if source is None: raise RuntimeError(f'cannot read tar member {member.name}')
   with source,target.open('xb') as out:
    for block in iter(lambda:source.read(1024*1024),b''): out.write(block)
 return {'files':count,'bytes':total,'archiveSha256':hashlib.sha256(data).hexdigest(),'archiveBytes':len(data)}

def execute(args)->int:
 out=args.evidence_dir.resolve(); out.mkdir(parents=True,exist_ok=False)
 apk=args.apk.resolve()
 commands=[]; status='FAIL'; install_owned=False; fixture_existed=None; before=None; after=None; instrument=None; error=None; export=None
 device={}
 try:
  if not apk.is_file(): raise RuntimeError('fixture APK missing')
  apk_sha=sha(apk)
  if apk_sha!=args.expected_apk_sha256: raise RuntimeError('fixture APK hash differs from explicit expected digest')
  observed=query_device(args.serial,commands)
  expected={'serial':args.serial,'api':args.expected_api,'abi':args.expected_abi,'manufacturer':args.expected_manufacturer,'model':args.expected_model,'device':args.expected_device}
  for key,value in expected.items():
   if observed.get(key)!=value: raise RuntimeError(f'device {key} mismatch: {observed.get(key)!r} != {value!r}')
  if int(observed['api'])!=args.expected_api: raise RuntimeError('API property is not numeric/expected')
  if observed['abi']!=args.expected_abi: raise RuntimeError('device ABI mismatch')
  fixture_existed=fixture_present(args.serial,commands)
  if fixture_existed: raise RuntimeError('fixture package already existed; refusing replacement')
  before=mihomo_state(args.serial,commands)
  validate_baseline(before,args.expected_abi)
  install=run_command(adb(args.serial,'install','--no-incremental','-t',str(apk)),120,commands)
  if install['returncode']!=0 or install['row']['timedOut'] or 'Success' not in str(install['stdout']):
   raise RuntimeError('test-only APK installation did not report Success')
  install_owned=True
  package_path=run_command(adb(args.serial,'shell','pm','path',PACKAGE),20,commands)
  if package_path['returncode']!=0 or not valid_installed_package_path(str(package_path['stdout'])):
   raise RuntimeError('package manager did not expose installed fixture')
  instrument=run_command(adb(args.serial,'shell','am','instrument','-w',PACKAGE+'/.Stage9Instrumentation'),240,commands)
  instrument_command={'argv':instrument['row']['argv'],'exitCode':instrument['returncode'],'timedOut':instrument['row']['timedOut'],'stdout':instrument['stdout'],'stderr':instrument['stderr']}
  write_instrumentation_command(out/'instrumentation-command.json',instrument_command)
  instrumentation_ok=instrument['returncode']==0 and not instrument['row']['timedOut'] and bool(re.search(r'^INSTRUMENTATION_CODE:\s*0\s*$',command_text(instrument),re.M))
  if not instrumentation_ok:
   run_command(adb(args.serial,'shell','am','force-stop',PACKAGE),20,commands)
  export_cmd=adb(args.serial,'exec-out','run-as',PACKAGE,'tar','-C','files','-cf','-','stage9-summary.json','stage9-probe-result.json','stage9-work')
  exported=run_command(export_cmd,90,commands,raw=True)
  tar_data=exported['stdout']
  tar_path=out/'fixture-files.tar'; tar_path.write_bytes(tar_data)
  if exported['returncode']!=0 or exported['row']['timedOut'] or exported['stderr']: raise RuntimeError('could not export full fixture-owned private files subtree')
  after=mihomo_state(args.serial,commands)
  require_unchanged_mihomet(before,after,args.expected_abi)
  export=extract_tar(tar_data,out/'device-files')
  device={**observed,'fixturePackagePreexisting':False,'installOwnedByRunner':True,'fixtureApkSha256':apk_sha,'fixturePackagePath':str(package_path['stdout']).strip(),'mihomoBefore':before,'mihomoAfter':after,'cleanupRequested':not args.keep_installed,'fixtureUninstalled':False}
  if not instrumentation_ok: raise RuntimeError('instrumentation did not return exact terminal code 0; raw fixture subtree retained')
  if not args.keep_installed:
   device['fixtureUninstalled']=uninstall_owned_fixture(args.serial,commands)
  status='PASS'
 except Exception as e:
  error=str(e)
 finally:
  if after is None and before is not None:
   try: after=mihomo_state(args.serial,commands)
   except Exception: after={'readbackError':'post-phase Mihomo state unavailable'}
  if before is None:
   before={'readbackError':'pre-phase Mihomo state was not captured before fixture installation'}
  if install_owned and export is None and not (out/'fixture-files.tar').exists():
   try:
    export_cmd=adb(args.serial,'exec-out','run-as',PACKAGE,'tar','-C','files','-cf','-','stage9-summary.json','stage9-probe-result.json','stage9-work')
    exported=run_command(export_cmd,90,commands,raw=True)
    if exported['returncode']==0 and not exported['row']['timedOut'] and not exported['stderr']:
     tar_data=exported['stdout']; (out/'fixture-files.tar').write_bytes(tar_data)
     export=extract_tar(tar_data,out/'device-files')
    else: error=(error or '')+'; raw evidence export failed'
   except Exception as e: error=(error or '')+'; raw evidence export: '+str(e)
  if not device:
   device={'targetSerial':args.serial,'observedDeviceReadback':'unavailable'}
  if install_owned and not args.keep_installed and status!='PASS':
   try:
    device['fixtureUninstalled']=uninstall_owned_fixture(args.serial,commands)
   except Exception as e:
    device['fixtureUninstalled']=False
    error=(error or '')+'; cleanup: '+str(e)
  device.update({'fixturePackagePreexisting':fixture_existed,'installOwnedByRunner':install_owned,'fixtureApkSha256':sha(apk) if apk.is_file() else None,'mihomoBefore':before,'mihomoAfter':after,'fixtureUninstalled':device.get('fixtureUninstalled',False)})
  (out/'device.json').write_text(json.dumps(device,indent=2)+'\n')
  (out/'commands.json').write_text(json.dumps(commands,indent=2)+'\n')
  receipt={'status':status,'error':error,'serial':args.serial,'deviceGateScriptSha256':sha(pathlib.Path(__file__).resolve()),'readerScriptSha256':sha(pathlib.Path(__file__).with_name('verify_installed_native.py')),'expectedDevice':{'api':args.expected_api,'abi':args.expected_abi,'manufacturer':args.expected_manufacturer,'model':args.expected_model,'device':args.expected_device},'apkPath':str(apk),'apkSha256':sha(apk) if apk.is_file() else None,'instrumentation':instrument['row'] if instrument else None,'export':export,'cleanupRequested':not args.keep_installed,'deviceJsonSha256':hashlib.sha256((out/'device.json').read_bytes()).hexdigest(),'commandsSha256':hashlib.sha256((out/'commands.json').read_bytes()).hexdigest()}
  (out/'phase-result.json').write_text(json.dumps(receipt,indent=2)+'\n')
 if status!='PASS': print(json.dumps({'status':status,'error':error,'evidence':str(out)},indent=2)); return 1
 try:
  probe_sha=args.expected_probe_sha256
  instrument_path=out/'instrumentation-command.json'
  # Only the host can supply the command receipt. Never overwrite a guest file.
  with (out/'device-files/instrumentation-command.json').open('xb') as target:
   target.write(instrument_path.read_bytes())
  readback=validate_tree(out/'device-files',{'serial':args.serial,'api':args.expected_api,'abi':args.expected_abi,'manufacturer':args.expected_manufacturer,'model':args.expected_model,'device':args.expected_device,'probeSha256':probe_sha},device)
  (out/'readback.json').write_text(json.dumps(readback,indent=2,ensure_ascii=False)+'\n')
  print(json.dumps({'status':'PASS','evidence':str(out),'files':readback['files'],'bytes':readback['bytes'],'apkSha256':receipt['apkSha256']},indent=2))
  return 0
 except Exception as e:
  phase_updated=mark_phase_readback_failure(out,e)
  (out/'readback.failed.json').write_text(json.dumps({'status':'FAIL','error':str(e),'phaseReceiptUpdated':phase_updated},indent=2)+'\n')
  print(json.dumps({'status':'FAIL','error':str(e),'phaseReceiptUpdated':phase_updated,'evidence':str(out)},indent=2))
  return 1

def main()->int:
 ap=argparse.ArgumentParser()
 ap.add_argument('--serial',required=True)
 ap.add_argument('--expected-api',required=True,type=int)
 ap.add_argument('--expected-abi',required=True,choices=sorted(CORE))
 ap.add_argument('--expected-manufacturer',required=True)
 ap.add_argument('--expected-model',required=True)
 ap.add_argument('--expected-device',required=True)
 ap.add_argument('--apk',required=True,type=pathlib.Path)
 ap.add_argument('--expected-apk-sha256',required=True)
 ap.add_argument('--expected-probe-sha256',required=True)
 ap.add_argument('--evidence-dir',required=True,type=pathlib.Path)
 ap.add_argument('--keep-installed',action='store_true')
 return execute(ap.parse_args())

if __name__=='__main__': raise SystemExit(main())
