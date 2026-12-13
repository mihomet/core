#!/usr/bin/env python3
"""Create, run and remove one fresh owned x86_64 AVD for stage9 fixture qualification."""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, socket, subprocess, sys, time
from owned_avd import require_owner, owns_ports, start_ticks

SDK=pathlib.Path('/home/misha/Android/Sdk')
AVDMANAGER=SDK/'cmdline-tools/latest/bin/avdmanager'
EMULATOR=SDK/'emulator/emulator'
ADB=SDK/'platform-tools/adb'
TOOLS=pathlib.Path(__file__).resolve().parent

def select_host_cpu_set(allowed)->list[int]:
 cpus=list(allowed)
 if not cpus or any(type(cpu) is not int or cpu<0 for cpu in cpus):
  raise RuntimeError('host CPU affinity is empty or malformed')
 return sorted(set(cpus))[:2]

def apply_host_cpu_limit()->dict:
 if not hasattr(os,'sched_getaffinity') or not hasattr(os,'sched_setaffinity'):
  raise RuntimeError('host OS does not expose process CPU affinity controls')
 try:
  original=sorted(os.sched_getaffinity(0))
  requested=select_host_cpu_set(original)
  os.sched_setaffinity(0,set(requested))
  observed=sorted(os.sched_getaffinity(0))
 except OSError as e:
  raise RuntimeError(f'could not enforce the two-CPU host limit: {e}') from e
 if not observed or len(observed)>2 or not set(observed).issubset(requested):
  raise RuntimeError(f'host process affinity exceeds its requested two-CPU set: {observed}')
 return {'originalCpuList':original,'requestedCpuList':requested,'observedRunnerCpuList':observed,'childrenInheritAffinityBeforeExec':True}

def sha(path:pathlib.Path)->str:
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
 return h.hexdigest()

def run(argv:list[str],timeout:int,log:pathlib.Path|None=None,input_text:str|None=None,env:dict|None=None)->dict:
 started=time.time()
 p=subprocess.run(argv,input=input_text,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,env=env)
 row={'argv':argv,'exitCode':p.returncode,'elapsedSeconds':round(time.time()-started,3),'stdout':p.stdout,'stderr':p.stderr}
 if log:
  log.with_suffix('.stdout.log').write_text(p.stdout); log.with_suffix('.stderr.log').write_text(p.stderr)
 return row

def checked_run(argv:list[str],timeout:int,log:pathlib.Path|None=None,input_text:str|None=None,env:dict|None=None)->dict:
 row=run(argv,timeout,log,input_text,env)
 if row['exitCode']!=0: raise RuntimeError(f"command failed ({row['exitCode']}): {argv}\n{row['stderr'][-3000:]}")
 return row

def adb(serial:str,*args:str,timeout:int=20)->dict:
 owner=require_owner(serial)
 return {**run([str(ADB),'-s',serial,*args],timeout),**owner}

def require_apk_builder(receipt:dict,builder_path:pathlib.Path)->str:
 expected=sha(builder_path)
 if receipt.get('apkBuilderScriptSha256')!=expected:
  raise RuntimeError('APK build receipt was produced by a different build_apk.py source')
 return expected

def available_port()->int:
 for port in range(5554,5586,2):
  sockets=[]
  try:
   for candidate in (port,port+1):
    s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,0); s.bind(('127.0.0.1',candidate)); sockets.append(s)
   return port
  except OSError:
   continue
  finally:
   for s in sockets: s.close()
 raise RuntimeError('no free owned emulator port pair in bounded range')

def update_ini(path:pathlib.Path,values:dict[str,str])->None:
 rows=path.read_text().splitlines() if path.exists() else []
 keys=set(values)
 rows=[row for row in rows if not any(row.startswith(key+'=') for key in keys)]
 rows.extend(f'{key}={value}' for key,value in values.items())
 path.write_text('\n'.join(rows)+'\n')

def wait_boot(serial:str,proc:subprocess.Popen,timeout:int,commands:list[dict])->dict:
 deadline=time.monotonic()+timeout
 last={}
 while time.monotonic()<deadline:
  if proc.poll() is not None: raise RuntimeError(f'emulator exited before boot with {proc.returncode}')
  state=adb(serial,'get-state',timeout=5)
  commands.append(state)
  if state['exitCode']==0 and state['stdout'].strip()=='device':
   boot=adb(serial,'shell','getprop','sys.boot_completed',timeout=10)
   commands.append(boot)
   if boot['exitCode']==0 and boot['stdout'].strip()=='1':
    anim=adb(serial,'shell','getprop','init.svc.bootanim',timeout=10)
    commands.append(anim)
    if anim['exitCode']==0 and anim['stdout'].strip()=='stopped':
     return {'state':state,'bootCompleted':boot,'bootAnimation':anim}
  time.sleep(2)
 raise TimeoutError(f'owned emulator boot deadline exceeded; last={last}')

def main()->int:
 ap=argparse.ArgumentParser()
 ap.add_argument('--api',required=True,type=int,choices=(26,35))
 ap.add_argument('--apk',required=True,type=pathlib.Path)
 ap.add_argument('--expected-apk-sha256',required=True)
 ap.add_argument('--probe-sha256',required=True)
 ap.add_argument('--evidence-dir',required=True,type=pathlib.Path)
 ap.add_argument('--avd-home',type=pathlib.Path,default=pathlib.Path.home()/'.android/avd')
 args=ap.parse_args()
 out=args.evidence_dir.resolve(); out.mkdir(parents=True,exist_ok=False)
 args.avd_home=args.avd_home.resolve(); args.avd_home.mkdir(parents=True,exist_ok=True)
 avd_env=dict(os.environ,ANDROID_AVD_HOME=str(args.avd_home),ANDROID_HOME=str(SDK),ANDROID_SDK_ROOT=str(SDK))
 avd_name=f'mihomet_stage9_x86_api{args.api}_{os.getpid()}_{int(time.time())}'
 image=f'system-images;android-{args.api};google_apis;x86_64'
 avd_path=args.avd_home/f'{avd_name}.avd'
 ini_path=args.avd_home/f'{avd_name}.ini'
 port=None; serial=None; emulator_proc=None; log_file=None; avd_created=False; installed_runner=None
 receipt={'status':'running','api':args.api,'abi':'x86_64','avdName':avd_name,'systemImage':image,'sourceApk':str(args.apk.resolve()),'sourceApkSha256':None,'runnerScriptSha256':sha(pathlib.Path(__file__).resolve()),'deviceGateScriptSha256':sha(TOOLS/'run_device_gate.py'),'readerScriptSha256':sha(TOOLS/'verify_installed_native.py'),'commands':[],'deviceGate':None,'teardown':None,'hostCpuAffinity':None}
 commands=receipt['commands']
 try:
  receipt['hostCpuAffinity']=apply_host_cpu_limit()
  if not args.apk.is_file() or sha(args.apk)!=args.expected_apk_sha256: raise RuntimeError('APK file or expected SHA-256 mismatch')
  receipt['sourceApkSha256']=sha(args.apk)
  apk_receipt=args.apk.resolve().parent/'build-receipt.json'
  build=json.loads(apk_receipt.read_text())
  if build.get('status')!='PASS' or build.get('apk',{}).get('sha256')!=args.expected_apk_sha256 or build.get('apk',{}).get('path')!=str(args.apk.resolve()): raise RuntimeError('x86 APK build receipt mismatch')
  require_apk_builder(build,TOOLS/'build_apk.py')
  probe_sha=build['apk'].get('probeEntrySha256')
  if probe_sha!=args.probe_sha256: raise RuntimeError('expected probe SHA differs from APK')
  receipt['apkBuildReceiptSha256']=sha(apk_receipt)
  receipt['apkBuilderScriptSha256']=build['apkBuilderScriptSha256']
  if not (SDK/f'system-images/android-{args.api}/google_apis/x86_64/system.img').is_file(): raise RuntimeError(f'cached x86_64 Google APIs image absent for API {args.api}')
  if not AVDMANAGER.is_file() or not EMULATOR.is_file() or not ADB.is_file(): raise RuntimeError('Android SDK emulator/avdmanager/adb missing')
  avd_list=checked_run([str(AVDMANAGER),'list','avd'],90,out/'avdmanager-list',env=avd_env)
  commands.append(avd_list)
  if avd_name in avd_list['stdout']: raise RuntimeError('fresh owned AVD name collision')
  device_profile='Nexus 5'
  create=checked_run([str(AVDMANAGER),'create','avd','--name',avd_name,'--package',image,'--device',device_profile,'--sdcard','512M'],180,out/'avdmanager-create','no\n',env=avd_env)
  commands.append(create); avd_created=True
  config=avd_path/'config.ini'
  # Leave headroom for the host renderer and keep the guest out of the
  # 1536-MiB profile that stalled during the instrumentation deadline.
  ram=2048
  update_ini(config,{'hw.cpu.ncore':'2','hw.ramSize':str(ram),'hw.lcd.width':'480','hw.lcd.height':'800','hw.lcd.density':'240','vm.heapSize':'192M','hw.gpu.enabled':'yes','hw.gpu.mode':'swiftshader_indirect','snapshot.present':'no','fastboot.forceColdBoot':'yes','disk.dataPartition.size':'2048M'})
  config_bytes=config.read_bytes(); receipt['avdConfigSha256']=hashlib.sha256(config_bytes).hexdigest(); receipt['avdConfig']=config_bytes.decode('utf-8','replace')
  port=available_port(); serial=f'emulator-{port}'
  argv=[str(EMULATOR),'-avd',avd_name,'-port',str(port),'-no-window','-no-audio','-no-boot-anim','-no-snapshot','-no-snapshot-load','-no-snapshot-save','-wipe-data','-gpu','swiftshader_indirect','-feature','-Vulkan','-skin','480x800','-lowram','-cores','2','-memory',str(ram),'-no-metrics','-camera-back','none','-camera-front','none']
  log_file=(out/'emulator.log').open('wb')
  emulator_proc=subprocess.Popen(argv,stdout=log_file,stderr=subprocess.STDOUT,env=avd_env)
  receipt['avdDeviceProfile']=device_profile
  receipt['requestedRamMiB']=ram
  receipt['lowRam']=True
  receipt['emulatorProcess']={'pid':emulator_proc.pid,'argv':argv}
  owner_path=out/'owner.json'
  owner={'pid':emulator_proc.pid,'startTicks':start_ticks(emulator_proc.pid),'serial':serial,'port':port,'avd':avd_name,'directory':str(avd_path)}
  owner_path.write_text(json.dumps(owner,indent=2)+'\n')
  os.environ['STAGE9_AVD_OWNER']=str(owner_path)
  until=time.monotonic()+30
  while time.monotonic()<until:
   if emulator_proc.poll() is not None: raise RuntimeError('emulator exited before binding both ports')
   if owns_ports(emulator_proc.pid,port): break
   time.sleep(0.2)
  else: raise RuntimeError('owned emulator did not bind both ports')
  readiness=wait_boot(serial,emulator_proc,360,commands)
  receipt['readiness']={'serial':serial,'state':readiness['state']['stdout'].strip(),'bootCompleted':readiness['bootCompleted']['stdout'].strip(),'bootAnimation':readiness['bootAnimation']['stdout'].strip()}
  props={}
  for key,prop in {'api':'ro.build.version.sdk','abi':'ro.product.cpu.abi','manufacturer':'ro.product.manufacturer','model':'ro.product.model','device':'ro.product.device'}.items():
   row=adb(serial,'shell','getprop',prop,timeout=15); commands.append(row)
   if row['exitCode']!=0: raise RuntimeError(f'failed to read AVD identity {prop}')
   props[key]=row['stdout'].strip()
  if props['api']!=str(args.api) or props['abi']!='x86_64': raise RuntimeError(f'fresh AVD identity mismatch: {props}')
  expected_identity={'manufacturer':'Google','model':'sdk_gphone64_x86_64','device':'emu64xa'}
  if any(props.get(k)!=v for k,v in expected_identity.items()): raise RuntimeError(f'owned AVD identity mismatch: {props}')
  owned_name=adb(serial,'shell','getprop','ro.boot.qemu.avd_name',timeout=15); commands.append(owned_name)
  if owned_name['exitCode']!=0 or owned_name['stdout'].strip()!=avd_name or emulator_proc.poll() is not None:
   raise RuntimeError('explicit ADB serial does not identify the live owned AVD')
  gate_dir=out/'device-gate'
  installed_runner=run([sys.executable,str(TOOLS/'run_device_gate.py'),'--serial',serial,'--expected-api',str(args.api),'--expected-abi','x86_64','--expected-manufacturer',props['manufacturer'],'--expected-model',props['model'],'--expected-device',props['device'],'--apk',str(args.apk.resolve()),'--expected-apk-sha256',args.expected_apk_sha256,'--expected-probe-sha256',args.probe_sha256,'--evidence-dir',str(gate_dir)],timeout=600)
  commands.append(installed_runner)
  (out/'device-gate-runner.stdout.log').write_text(installed_runner['stdout']); (out/'device-gate-runner.stderr.log').write_text(installed_runner['stderr'])
  if installed_runner['exitCode']!=0:
   receipt['status']='FAIL'; receipt['error']='installed-native AVD gate returned failure'
   raise RuntimeError('installed-native AVD gate returned failure')
  receipt['deviceGate']={'evidenceDir':str(gate_dir),'resultSha256':sha(gate_dir/'phase-result.json'),'readbackSha256':sha(gate_dir/'readback.json'),'device':props}
  receipt['status']='PASS'
 except Exception as e:
  receipt['status']='FAIL'; receipt['error']=str(e)
 finally:
  teardown={'serial':serial,'emulatorExitCode':None,'normalEmuKill':False,'directChildReaped':False,'avdDeleted':False,'errors':[]}
  if serial and emulator_proc and emulator_proc.poll() is None:
   try:
    killed=adb(serial,'emu','kill',timeout=20); commands.append(killed)
    teardown['normalEmuKill']=killed['exitCode']==0
   except Exception as cleanup_error: teardown['errors'].append('owned emulator normal shutdown: '+str(cleanup_error))
   try: emulator_proc.wait(timeout=30)
   except subprocess.TimeoutExpired:
    emulator_proc.terminate()
    try: emulator_proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
     emulator_proc.kill()
     try: emulator_proc.wait(timeout=10)
     except subprocess.TimeoutExpired: teardown['errors'].append('owned emulator process not reaped after direct child kill')
  if emulator_proc:
   teardown['emulatorExitCode']=emulator_proc.poll()
   teardown['directChildReaped']=emulator_proc.poll() is not None
  if log_file:
   log_file.flush(); log_file.close()
  if avd_created:
   try:
    delete=run([str(AVDMANAGER),'delete','avd','--name',avd_name],60,env=avd_env)
    commands.append(delete); teardown['avdDeleted']=delete['exitCode']==0
    if delete['exitCode']!=0: teardown['errors'].append(delete['stderr'][-1000:])
   except Exception as cleanup_error: teardown['errors'].append('owned AVD deletion: '+str(cleanup_error))
  if receipt['status']=='PASS':
   if not teardown['normalEmuKill'] or teardown['emulatorExitCode']!=0 or not teardown['directChildReaped'] or not teardown['avdDeleted'] or teardown['errors']:
    receipt['status']='FAIL'; receipt['error']='owned AVD teardown was incomplete despite passing device gate'
  receipt['teardown']=teardown
  receipt['finishedAtUnix']=time.time()
  (out/'phase-result.json').write_text(json.dumps(receipt,indent=2)+'\n')
 if receipt['status']!='PASS': print(json.dumps({'status':'FAIL','error':receipt.get('error'),'evidence':str(out),'teardown':receipt.get('teardown')},indent=2)); return 1
 print(json.dumps({'status':'PASS','evidence':str(out),'deviceGate':receipt['deviceGate'],'teardown':receipt['teardown']},indent=2))
 return 0

if __name__=='__main__': raise SystemExit(main())
