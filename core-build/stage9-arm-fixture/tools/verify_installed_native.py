#!/usr/bin/env python3
"""Strict offline reader for installed-native fixture evidence; never connects to ADB."""
from __future__ import annotations
import argparse, hashlib, json, pathlib, re

PACKAGE='org.mihomet.corequalification.stage9'
CORE={
 'arm64-v8a':('5ae1a1a01cca25e6bd50e92cfb000fd685c6ee1d14fafb46e0cbe40c4a0cd8b9',64425856),
 'x86_64':('60a55a595be03e87b13d78a4be52c0d83fae779d61ced8ebd09e20503825131d',69268384),
}
DEVICE_FILES=('stage9-summary.json','stage9-probe-result.json','stage9-work/result.json','stage9-work/progress.json','stage9-work/loopback-runtime-evidence.json','stage9-work/loopback-semantic-evidence.json')
REQUIRED_FILES=DEVICE_FILES+('instrumentation-command.json',)

class EvidenceError(ValueError): pass

def sha(path:pathlib.Path)->str:
 h=hashlib.sha256()
 with path.open('rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
 return h.hexdigest()

def read_json(path:pathlib.Path):
 try: return json.loads(path.read_text(encoding='utf-8'))
 except Exception as e: raise EvidenceError(f'invalid JSON {path}: {e}') from e

def validate_baseline(state:dict,abi:str)->None:
 if not isinstance(state,dict) or state.get('listCommandExit')!=0 or state.get('dumpsysExit')!=0:
  raise EvidenceError('Mihomo package/version readback did not complete successfully')
 if state.get('listed') is False and abi=='x86_64':
  if state.get('pathCommandExit') in (0,1) and state.get('pidCommandExit')==1 and state.get('packagePath')=='' and all(state.get(key) is None for key in ('pid','versionName','versionCode')): return
 elif state.get('listed') is True and state.get('pathCommandExit')==0 and state.get('pidCommandExit')==0:
  if str(state.get('packagePath')).startswith('package:/data/app/') and re.fullmatch(r'[1-9][0-9]*',str(state.get('pid'))) and state.get('versionName') and type(state.get('versionCode')) is int: return
 raise EvidenceError('Mihomo baseline readback did not complete consistently')

def validate_device(device:dict, expected:dict)->None:
 for key in ('serial','api','abi','manufacturer','model','device'):
  if key not in expected or expected[key] in (None,''):
   raise EvidenceError(f'missing explicit expected device field {key}')
  if device.get(key)!=expected[key]:
   raise EvidenceError(f'device {key} mismatch: observed={device.get(key)!r} expected={expected[key]!r}')
 if device.get('fixturePackagePreexisting') is not False:
  raise EvidenceError('fixture package must have been absent before install')
 if device.get('mihomoBefore')!=device.get('mihomoAfter'):
  raise EvidenceError('existing Mihomo package identity or PID changed during fixture run')
 validate_baseline(device['mihomoBefore'],expected['abi'])
 if not device.get('installOwnedByRunner'):
  raise EvidenceError('fixture install was not created by this runner')
 if device.get('cleanupRequested') is True and device.get('fixtureUninstalled') is not True:
  raise EvidenceError('runner did not confirm removal of its owned fixture package')

def fd_targets(value, label:str)->dict[int,str]:
 if not isinstance(value,list): raise EvidenceError(f'{label} is not an FD target list')
 result={}
 for row in value:
  if not isinstance(row,dict) or type(row.get('fd')) is not int or row['fd']<0 or not isinstance(row.get('target'),str):
   raise EvidenceError(f'{label} contains a malformed FD target')
  if row['fd'] in result: raise EvidenceError(f'{label} contains duplicate FD {row["fd"]}')
  result[row['fd']]=row['target']
 return result

def fd_diff(before:dict[int,str], after:dict[int,str])->dict:
 added=[{'fd':fd,'target':after[fd]} for fd in sorted(after.keys()-before.keys())]
 removed=[{'fd':fd,'target':before[fd]} for fd in sorted(before.keys()-after.keys())]
 changed=[{'fd':fd,'before':before[fd],'after':after[fd]} for fd in sorted(before.keys()&after.keys()) if before[fd]!=after[fd]]
 return {'added':added,'removed':removed,'changed':changed}

def normalize_fd_diff(value, label:str)->dict:
 if not isinstance(value,dict): raise EvidenceError(f'{label} is not an FD diff object')
 normalized={}
 for key in ('added','removed','changed'):
  rows=value.get(key)
  if rows is None: rows=[]
  if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
   raise EvidenceError(f'{label}.{key} is malformed')
  normalized[key]=rows
 return normalized

def cpu_list(value, label:str)->list[int]:
 if not isinstance(value,str) or not value: raise EvidenceError(f'{label} CPU list is missing')
 result=[]
 try:
  for part in value.split(','):
   bounds=part.split('-',1)
   low=int(bounds[0]); high=int(bounds[1]) if len(bounds)==2 else low
   if low<0 or high<low or high-low>4096: raise ValueError('range')
   result.extend(range(low,high+1))
 except (TypeError,ValueError) as e: raise EvidenceError(f'{label} CPU list is malformed') from e
 if not result or len(set(result))!=len(result): raise EvidenceError(f'{label} CPU list is empty or duplicated')
 return result

def validate_task_affinities(value, label:str, allowed:set[int]|None=None)->None:
 if not isinstance(value,list) or not value: raise EvidenceError(f'{label} task affinity receipts are missing')
 tids=set()
 for row in value:
  if not isinstance(row,dict) or type(row.get('tid')) is not int or row['tid']<=0:
   raise EvidenceError(f'{label} task affinity row is malformed')
  if row['tid'] in tids: raise EvidenceError(f'{label} has duplicate task id {row["tid"]}')
  tids.add(row['tid'])
  cpus=row.get('allowedCpus')
  if not isinstance(cpus,list) or not cpus or any(type(cpu) is not int or cpu<0 for cpu in cpus):
   raise EvidenceError(f'{label} task {row["tid"]} has malformed allowed CPU IDs')
  if cpu_list(row.get('allowedList'),f'{label} task {row["tid"]}')!=sorted(cpus):
   raise EvidenceError(f'{label} task {row["tid"]} CPU list and IDs disagree')
  if allowed is not None and (len(cpus)>2 or not set(cpus).issubset(allowed)):
   raise EvidenceError(f'{label} task {row["tid"]} exceeded the inherited two-CPU set')

def validate_affinity_contract(records:list[dict], install:dict, resources_before:dict, resources_after:dict)->None:
 control=install.get('affinityControl')
 if not isinstance(control,dict) or type(control.get('platformAllowsRestriction')) is not bool or type(control.get('applied')) is not bool:
  raise EvidenceError('owned CPU affinity restriction result is missing')
 requested=cpu_list(control.get('requestedCpuList'),'requested affinity')
 if len(requested)>2: raise EvidenceError('requested affinity exceeds two CPUs')
 original=cpu_list(control.get('originalAllowedList'),'original affinity')
 if not set(requested).issubset(set(original)):
  raise EvidenceError('requested affinity includes CPUs outside the original allowed set')
 allowed=set(requested)
 permitted=control['platformAllowsRestriction']
 observed=control.get('observedTaskAffinities')
 validate_task_affinities(observed,'affinity control',allowed if permitted else None)
 validate_task_affinities(resources_before.get('taskAffinities'),'resourcesBefore',allowed if permitted else None)
 validate_task_affinities(resources_after.get('taskAffinities'),'resourcesAfter',allowed if permitted else None)
 if permitted:
  final=control.get('finalVerification')
  if not isinstance(final,dict) or final.get('platformAllowsRestriction') is not True or final.get('requestedCpuList')!=control.get('requestedCpuList'):
   raise EvidenceError('CPU affinity restriction was not revalidated after the fixture')
  validate_task_affinities(final.get('observedTaskAffinities'),'final affinity control',allowed)
 else:
  if not isinstance(control.get('restrictionError'),str) or not control['restrictionError']:
   raise EvidenceError('platform affinity limitation was not recorded explicitly')
 for row in records:
  resources=row.get('resources') if isinstance(row,dict) else None
  if not permitted or not isinstance(resources,dict) or 'affinity' not in resources: continue
  cpus=resources.get('affinity')
  if not isinstance(cpus,list) or not cpus or any(type(cpu) is not int for cpu in cpus) or len(cpus)>2 or not set(cpus).issubset(allowed):
   raise EvidenceError(f'{row.get("case")} core child did not inherit the restricted CPU set')
  validate_task_affinities(resources.get('taskAffinities'),f'{row.get("case")} core child',allowed)

def validate_fd_audit(records:list[dict], resources_before:dict, resources_after:dict)->None:
 before=fd_targets(resources_before.get('fdTargets'), 'resourcesBefore.fdTargets')
 after=fd_targets(resources_after.get('fdTargets'), 'resourcesAfter.fdTargets')
 if resources_before.get('openFDCount')!=len(before) or resources_after.get('openFDCount')!=len(after):
  raise EvidenceError('process FD counts do not match their target snapshots')
 by_name={row.get('case'):row for row in records if isinstance(row,dict)}
 audit=by_name.get('installed-native-resource-audit')
 if not isinstance(audit,dict) or normalize_fd_diff(audit.get('fdTargetDiff'),'resource audit diff')!=fd_diff(before,after):
  raise EvidenceError('terminal FD delta does not match the process snapshots')
 if before!=after:
  raise EvidenceError('probe process retained or changed FDs during the fixture')
 current=before
 for name in ('installed-native-cli-resource-audit','installed-native-basic-burst-resource-audit','installed-native-semantic-resource-audit'):
  row=by_name.get(name)
  if not isinstance(row,dict): raise EvidenceError(f'missing resource phase receipt {name}')
  snapshot=fd_targets(row.get('fdTargets'),f'{name}.fdTargets')
  if row.get('openFDCount')!=len(snapshot): raise EvidenceError(f'{name} FD count does not match its snapshot')
  if normalize_fd_diff(row.get('fdTargetDiff'),f'{name}.fdTargetDiff')!=fd_diff(current,snapshot):
   raise EvidenceError(f'{name} FD delta does not match its snapshots')
  current=snapshot
 for row in records:
  if not isinstance(row,dict) or 'argv' not in row: continue
  capture=row.get('ownedProcessFDDelta')
  if not isinstance(capture,dict): raise EvidenceError(f'command {row.get("case")} lacks an owned FD delta')
  command_before=fd_targets(capture.get('beforeTargets'),f'{row.get("case")}.beforeTargets')
  command_after=fd_targets(capture.get('afterTargets'),f'{row.get("case")}.afterTargets')
  if capture.get('beforeCount')!=len(command_before) or capture.get('afterCount')!=len(command_after):
   raise EvidenceError(f'command {row.get("case")} FD counts do not match snapshots')
  if normalize_fd_diff(capture.get('diff'),f'{row.get("case")}.diff')!=fd_diff(command_before,command_after):
   raise EvidenceError(f'command {row.get("case")} FD delta does not match snapshots')

def loopback_counters(value:dict, label:str)->dict[tuple[str,str],int]:
 if not isinstance(value,dict): raise EvidenceError(f'{label} loopback evidence is not an object')
 hits=value.get('relayHits')
 if not isinstance(hits,dict): raise EvidenceError(f'{label} loopback relay counters are missing')
 totals={}
 for key,count in hits.items():
  parts=key.split('/')
  if len(parts)!=3 or parts[0] not in ('primary','alternate','observer-only','fallback','replacement') or parts[1] not in ('tcp','udp'):
   raise EvidenceError(f'{label} has an invalid synthetic relay key {key!r}')
  try: port=int(parts[2])
  except (TypeError,ValueError) as e: raise EvidenceError(f'{label} has a nonnumeric relay port') from e
  if not 1<=port<=65535 or type(count) is not int or count<0:
   raise EvidenceError(f'{label} has an invalid relay counter')
  pair=(parts[0],parts[1]); totals[pair]=totals.get(pair,0)+count
 requests=value.get('requests')
 if not isinstance(requests,list) or any(not isinstance(row,dict) for row in requests):
  raise EvidenceError(f'{label} HTTP request receipts are missing or malformed')
 if type(value.get('dnsQueries')) is not int or value['dnsQueries']<0:
  raise EvidenceError(f'{label} DNS counter is invalid')
 return totals

def validate_loopback_evidence(root:pathlib.Path, by_name:dict)->None:
 runtime=read_json(root/'stage9-work/loopback-runtime-evidence.json')
 semantic=read_json(root/'stage9-work/loopback-semantic-evidence.json')
 runtime_totals=loopback_counters(runtime,'runtime')
 semantic_totals=loopback_counters(semantic,'semantic')
 if runtime.get('defaultTLSVerificationNeverDisabled') is not True or runtime.get('testRootIsExplicitProcessEnv') is not True:
  raise EvidenceError('runtime loopback evidence does not preserve TLS verification and explicit test CA scope')
 if runtime.get('dnsQueries',0)<=0 or not runtime['requests'] or type(runtime.get('bodyCancelled')) is not int or runtime['bodyCancelled']<=0:
  raise EvidenceError('runtime loopback evidence lacks DNS, HTTP, or cancelled-body observations')
 for row in runtime['requests']:
  headers=row.get('headers')
  if not isinstance(headers,dict): raise EvidenceError('runtime HTTP receipt lacks request headers')
  normalized={str(k).lower():v for k,v in headers.items()}
  user_agent=normalized.get('user-agent')
  fetch_mode=normalized.get('sec-fetch-mode')
  if not isinstance(user_agent,list) or not any(isinstance(v,str) and v for v in user_agent) or fetch_mode!=['navigate']:
   raise EvidenceError('runtime HTTP request did not carry the observed navigation headers')
 mixed=by_name.get('basic-mixed-dns-routes')
 if not isinstance(mixed,dict): raise EvidenceError('mixed L3/L7 runtime receipt is missing')
 for proto in ('TCP','UDP'):
  primary=mixed.get('primary'+proto+'Delta'); fallback=mixed.get('fallback'+proto+'Delta'); direct=mixed.get('direct'+proto+'Delta'); echo=mixed.get(proto.lower()+'EchoDelta')
  if any(type(v) is not int or v<0 for v in (primary,fallback,direct,echo)) or primary<=0 or direct<=0 or fallback!=0 or echo!=primary+fallback+direct:
   raise EvidenceError(f'mixed L3/L7 {proto} counters do not reconcile')
  if runtime_totals.get(('primary',proto.lower()),0)<primary or runtime_totals.get(('fallback',proto.lower()),0)<fallback:
   raise EvidenceError(f'mixed L3/L7 {proto} receipts exceed actual loopback relay counters')

 if not semantic['requests']:
  raise EvidenceError('semantic loopback evidence has no actual observer HTTP requests')
 required={
  'semantic-scope-a-tcp-udp':'primary',
  'semantic-scope-b-tcp-udp':'alternate',
  'semantic-old-identity-tcp-udp':'primary',
  'semantic-old-route-survives-refusal-tcp-udp':'primary',
  'semantic-new-identity-tcp-udp':'replacement',
 }
 expected_totals={}
 for case,selected_label in required.items():
  row=by_name.get(case)
  if not isinstance(row,dict): raise EvidenceError(f'missing actual semantic TCP/UDP receipt {case}')
  deltas=row.get('perAdapterTCPUDPDelta')
  if not isinstance(deltas,dict) or row.get('expectedAdapter')!=selected_label:
   raise EvidenceError(f'{case} selected adapter identity is missing')
  for label in ('primary','alternate','observer-only','fallback','replacement'):
   pair=deltas.get(label)
   expected=[2,2] if label==selected_label else [0,0]
   if pair!=expected: raise EvidenceError(f'{case} {label} TCP/UDP deltas are {pair!r}, expected {expected!r}')
   expected_totals[(label,'tcp')]=expected_totals.get((label,'tcp'),0)+pair[0]
   expected_totals[(label,'udp')]=expected_totals.get((label,'udp'),0)+pair[1]
  if row.get('tcpEchoDelta')!=2 or row.get('udpEchoDelta')!=2 or row.get('actualReturnedAdapterProvedByDistinctOwnedRelay') is not True:
   raise EvidenceError(f'{case} controlled TCP/UDP echo proof is incomplete')
 fallback=by_name.get('semantic-explicit-fallback')
 if not isinstance(fallback,dict): raise EvidenceError('semantic explicit fallback receipt is missing')
 for key in ('primaryTCPDelta','primaryUDPDelta','alternateTCPDelta','alternateUDPDelta'):
  if fallback.get(key)!=0: raise EvidenceError('unavailable semantic subjects bypassed explicit fallback')
 for proto in ('TCP','UDP'):
  if fallback.get('fallback'+proto+'Delta')!=2 or fallback.get('controlledEcho'+proto+'Delta')!=2:
   raise EvidenceError(f'explicit semantic fallback lacks controlled {proto} evidence')
  expected_totals[('fallback',proto.lower())]=expected_totals.get(('fallback',proto.lower()),0)+2
 for pair,count in expected_totals.items():
  if semantic_totals.get(pair,0)<count:
   raise EvidenceError(f'semantic {pair[0]} {pair[1]} total is below the receipts: {semantic_totals.get(pair,0)} < {count}')
 replacement=by_name.get('semantic-same-name-replacement')
 if not isinstance(replacement,dict) or replacement.get('reloadStatus')!=204 or replacement.get('newEndpointProbeObserved') is not True or replacement.get('applicationTCPUDPOnReplacement') is not True or replacement.get('retiredOldEndpointProbeDeltaAfterReload')!=0:
  raise EvidenceError('same-name replacement did not prove new endpoint use and old endpoint retirement')
 if type(replacement.get('oldTargetPort')) is not int or type(replacement.get('newTargetPort')) is not int or replacement['oldTargetPort']==replacement['newTargetPort']:
  raise EvidenceError('same-name replacement did not use distinct controlled endpoints')
 removal=by_name.get('semantic-observer-removed')
 if not isinstance(removal,dict) or removal.get('reloadStatus')!=204 or removal.get('lastLeaseRetired') is not True or removal.get('replacementProbeDeltaAfterRemoval')!=0:
  raise EvidenceError('observer removal did not prove last-lease teardown')
 refused=by_name.get('semantic-same-name-rejected-update')
 response=refused.get('response') if isinstance(refused,dict) else None
 if not isinstance(refused,dict) or refused.get('status')!=400 or refused.get('oldRouteStillCarriesTCPUDP') is not True or not isinstance(response,dict) or 'required-capabilities' not in str(response.get('message','')):
  raise EvidenceError('rejected semantic update did not preserve the working old TCP/UDP route')
 direct=by_name.get('semantic-direct-reject-runtime')
 if not isinstance(direct,dict) or direct.get('directHTTPMeasurements',0)<=0 or direct.get('controlledEchoTCPDelta')!=2 or direct.get('controlledEchoUDPDelta')!=2 or direct.get('fallbackTCPDelta')!=0 or direct.get('fallbackUDPDelta')!=0 or direct.get('directSubjectsRemainDistinct') is not True or direct.get('rejectSubjectDoesNotReceiveApplicationTraffic') is not True:
  raise EvidenceError('DIRECT/REJECT control lacks actual separated TCP/UDP observations')
 if set(direct.get('runtimeMembers',[]))!={'named direct A','named direct B','named reject'}:
  raise EvidenceError('DIRECT/REJECT runtime group membership mismatch')

def validate_owned_children(records:list[dict], summary:dict, install:dict)->None:
 parent=install.get('resourcesBefore',{}).get('pid')
 if type(parent) is not int or parent<=0: raise EvidenceError('probe parent PID is missing for core-child lineage')
 starts={}; stops={}
 for row in records:
  if not isinstance(row,dict) or not isinstance(row.get('case'),str): continue
  name=row['case']
  if name.endswith('-start'):
   key=name[:-6]
   if key in starts: raise EvidenceError(f'duplicate core-child start receipt {key}')
   starts[key]=row
  elif name.endswith('-stop'):
   key=name[:-5]
   if key in stops: raise EvidenceError(f'duplicate core-child stop receipt {key}')
   stops[key]=row
 if not starts: raise EvidenceError('no actual core-child start receipts were recorded')
 if starts.keys()!=stops.keys(): raise EvidenceError('core-child start/stop receipts do not pair exactly')
 for name,start in starts.items():
  pid=start.get('pid'); ticks=start.get('startTicks'); uid=start.get('uid'); euid=start.get('effectiveUid')
  if type(pid) is not int or pid<=0 or type(ticks) is not int or ticks<=0:
   raise EvidenceError(f'{name} core-child PID/start ticks are missing')
  if start.get('ppid')!=parent: raise EvidenceError(f'{name} core child did not inherit the ordinary probe parent')
  if uid!=summary.get('uid') or euid!=summary.get('effectiveUid') or uid<10000 or euid<10000:
   raise EvidenceError(f'{name} core child UID/EUID differs from ordinary app process')
  if start.get('selinuxContext')!=summary.get('selinuxContext'):
   raise EvidenceError(f'{name} core child SELinux context differs from ordinary app process')
  if start.get('exe')!=summary.get('core') or start.get('mappedExecutableSha256')!=summary.get('coreSha256') or start.get('expectedExecutableSha256')!=summary.get('coreSha256'):
   raise EvidenceError(f'{name} mapped core executable identity mismatch')
  resources=start.get('resources')
  if not isinstance(resources,dict) or resources.get('GOMAXPROCS')!=2 or resources.get('GOMEMLIMIT')!='512MiB':
   raise EvidenceError(f'{name} core child resource limits are missing')
  stop=stops[name]
  for key in ('pid','ppid','startTicks','uid','effectiveUid','selinuxContext'):
   if stop.get(key)!=start.get(key): raise EvidenceError(f'{name} core-child identity changed between start and stop: {key}')
  if stop.get('reaped') is not True or stop.get('exitCode')!=0 or stop.get('deadline') is not False or stop.get('shutdownEscalated') is not False or stop.get('signalError') or stop.get('logCloseError') or stop.get('waitError')!='<nil>':
   raise EvidenceError(f'{name} core child did not exit cleanly and within its deadline')

def validate_summary(summary:dict, raw:dict, expected:dict)->None:
 abi=expected['abi']
 core_sha,core_size=CORE[abi]
 if summary.get('result')!='PASS' or summary.get('exitCode')!=0: raise EvidenceError('instrumentation summary is not PASS')
 if summary.get('probeExitCode')!=0: raise EvidenceError('probe exit code is not zero')
 if summary.get('package')!=PACKAGE: raise EvidenceError('fixture package mismatch')
 if summary.get('abi')!=abi: raise EvidenceError('instrumentation ABI mismatch')
 uid=summary.get('uid'); euid=summary.get('effectiveUid')
 if not isinstance(uid,int) or not isinstance(euid,int) or uid<10000 or euid<10000 or uid!=euid: raise EvidenceError('shell/root UID cannot qualify as ordinary app UID')
 if summary.get('childUid')!=uid or summary.get('childEffectiveUid')!=euid: raise EvidenceError('probe child UID/EUID mismatch')
 if not isinstance(summary.get('selinuxContext'),str) or not re.fullmatch(r'u:r:untrusted_app(?:_[0-9]+)?:s0(?::c[0-9]+(?:,c[0-9]+)*)?',summary['selinuxContext']): raise EvidenceError('SELinux app context is not an ordinary app domain')
 native=summary.get('nativeLibraryDir','')
 if not native.startswith('/data/app/') or '/lib/' not in native: raise EvidenceError('image did not run from package-manager installed nativeLibraryDir')
 core_name='libmihomo-arm64-v8a.so' if abi=='arm64-v8a' else 'libmihomo-x86_64.so'
 if summary.get('core')!=f'{native}/{core_name}' or summary.get('probe')!=f'{native}/libstage9probe.so':
  raise EvidenceError('core and probe paths must be the expected files in installed nativeLibraryDir')
 installed_apk=summary.get('installedApk','')
 if not isinstance(installed_apk,str) or not installed_apk.startswith('/data/app/') or not installed_apk.endswith('/base.apk'):
  raise EvidenceError('fixture APK path is not package-manager installed')
 if summary.get('coreSha256')!=core_sha or summary.get('coreSize')!=core_size: raise EvidenceError('installed core digest/size mismatch')
 expected_probe=expected.get('probeSha256')
 if not expected_probe or summary.get('probeSha256')!=expected_probe: raise EvidenceError('installed probe digest mismatch')
 if summary.get('boundedCleanup') is not True or summary.get('childReaped') is not True or summary.get('streamsDrained') is not True: raise EvidenceError('bounded child cleanup was not proved')
 for stream in ('stdout','stderr'):
  stored=summary.get(stream+'Bytes'); total=summary.get(stream+'TotalBytes'); truncated=summary.get(stream+'Truncated')
  if type(stored) is not int or type(total) is not int or stored<0 or total<stored or stored>1024*1024:
   raise EvidenceError(f'{stream} byte counts are invalid or exceed the 1 MiB capture cap')
  if truncated is not False or total!=stored:
   raise EvidenceError(f'{stream} capture was truncated; full child output is required')
 if raw.get('result')!='PASS' or raw.get('exitCode')!=0 or raw.get('mode')!='installed-native': raise EvidenceError('raw Go result is not installed-native PASS')
 if raw.get('fixturePackage')!=PACKAGE or raw.get('uid')!=uid or raw.get('effectiveUID')!=euid: raise EvidenceError('raw Go identity mismatch')
 records=raw.get('records')
 if not isinstance(records,list): raise EvidenceError('raw Go records missing')
 by_name={row.get('case'):row for row in records if isinstance(row,dict)}
 caps=raw.get('capabilities')
 expected_caps={'mihomet.least-load.native-bounded-burst','mihomet.reality.mldsa65-verify','mihomet.least-load.xray-observatory-finite','mihomet.least-load.scoped-subjects'}
 if not isinstance(caps, dict):
  raise EvidenceError(f'actual capability CLI result is not an object: {type(caps).__name__}')
 if caps.get('meta') != True:
  raise EvidenceError(f'actual capability CLI meta mismatch: {caps.get("meta")!r}')
 if caps.get('schemaVersion') != 1:
  raise EvidenceError(f'actual capability CLI schema mismatch: {caps.get("schemaVersion")!r}')
 if caps.get('implementation') != 'mihomet-core':
  raise EvidenceError(f'actual capability CLI implementation mismatch: {caps.get("implementation")!r}')
 if caps.get('version') != 'v1.19.34-local-stage8-da129c9':
  raise EvidenceError(f'actual capability CLI version mismatch: {caps.get("version")!r}')
 entries=caps.get('capabilities')
 if not isinstance(entries,list) or len(entries)!=4 or {x.get('id') for x in entries if isinstance(x,dict)}!=expected_caps or any(x.get('revision')!=1 for x in entries if isinstance(x,dict)): raise EvidenceError('actual capability set is incomplete, duplicated, or wrong revision')
 admission_expected={'legacy':0,'known-revisions':0,'scoped-only-requirement-no-map':0,'unknown-requirement':1,'future-revision':1,'future-scoped-revision':1,'malformed-requirement':1,'requirement-schema':1,'quoted-revision':1,'duplicate-requirement':1,'unsupported-mode':1,'unsupported-method':1,'unprotected-connectivity':1,'malformed-yaml':1,'mapping-missing-scoped-admission':1,'mapping-missing-finite-admission':1,'mapping-requires-optin-admission':1,'scoped-only-no-mapping-admission':0,'scoped-direct-reject-positive':0,'scoped-ambiguous-runtime-alias-rejected':1,'scoped-duplicate-original-tag-rejected':1,'scoped-expanded-group-target-rejected':1,'scoped-multiuser-expansion-rejected':1,'scoped-endpoint-expansion-rejected':1}
 for name,want in admission_expected.items():
  case_rows=[row for row in records if isinstance(row,dict) and row.get('case')==name]
  runs=[row for row in case_rows if 'argv' in row]
  execution=runs[0] if len(runs)==1 else {}
  argv=execution.get('argv')
  if (not isinstance(argv,list) or len(argv)!=5 or argv[:2]!=['-t','-d'] or argv[3]!='-f'
      or execution.get('exitCode')!=want or execution.get('deadline') is not False or execution.get('reaped') is not True):
   raise EvidenceError(f'actual parser/admission process receipt failed or is missing: {name}')
  if name.startswith('scoped-') and (name.endswith('-rejected') or name=='scoped-direct-reject-positive'):
   diagnostics=[row for row in case_rows if 'expectedError' in row and 'argv' not in row]
   diagnostic=diagnostics[0] if len(diagnostics)==1 else {}
   if (diagnostic.get('exitCode')!=want or diagnostic.get('accepted') is not (want==0)
       or diagnostic.get('errorMatched') is not True or diagnostic.get('networkRequestDelta')!=0
       or diagnostic.get('networkStarted') is not False):
    raise EvidenceError(f'scoped rejection lacks exact diagnostic/no-network proof: {name}')
 if raw.get('coreSha256')!=core_sha or raw.get('selectedPath')!=summary.get('core'): raise EvidenceError('raw Go selected image mismatch')
 for name in ('installed-native-synthetic-pass','PASS','authenticated-version','semantic-scope-a-membership','semantic-scope-b-membership','semantic-scope-a-tcp-udp','semantic-scope-b-tcp-udp','semantic-explicit-fallback','semantic-same-name-replacement','semantic-same-name-rejected-update','semantic-observer-removed','semantic-direct-reject-runtime'):
  if name not in by_name: raise EvidenceError(f'missing required actual runtime receipt {name}')
 install=by_name['installed-native-synthetic-pass']
 if install.get('scopedCostFallbackTCPUDP') is not True or install.get('boundedCleanup') is not True: raise EvidenceError('installed-native gate did not record synthetic route and cleanup success')
 validate_owned_children(records,summary,install)
 resources=install.get('resourcesAfter',{}); resources_before=install.get('resourcesBefore',{})
 for snapshot in (resources_before,resources):
  if snapshot.get('selinuxContext')!=summary['selinuxContext'] or snapshot.get('uid')!=uid or snapshot.get('effectiveUID')!=euid:
   raise EvidenceError('probe UID or SELinux context differs from ordinary app process')
  if snapshot.get('childPids')!='' or snapshot.get('gomaxprocs')!=2 or snapshot.get('gomemlimitBytes')!=512*1024**2 or not snapshot.get('cpuAffinityAllowedList'):
   raise EvidenceError('process resource/child evidence is incomplete')
 if resources.get('pid')!=resources_before.get('pid') or resources.get('startTicks')!=resources_before.get('startTicks'):
  raise EvidenceError('probe process identity changed during fixture')
 validate_fd_audit(records,resources_before,resources)
 validate_affinity_contract(records,install,resources_before,resources)
 if any(install.get(k) is not False for k in ('probeWritable','coreWritable','nativeLibraryDirWritable')):
  raise EvidenceError('native image is writable by fixture UID')
 if by_name['PASS'].get('allOwnedCoreProcessesReaped') is not True: raise EvidenceError('final child reaping receipt missing')
 for scope,adapter,members in [('semantic-scope-a','primary',{'display primary Ω (2)','display equal Ω','display cost x9'}),('semantic-scope-b','alternate',{'scope β runtime'})]:
  row=by_name[scope+'-membership']; actual=row.get('runtimeMembers')
  if not isinstance(actual,list) or set(actual)!=members: raise EvidenceError(f'{scope} actual membership mismatch: {actual!r}')
  traffic=by_name[scope+'-tcp-udp']
  if traffic.get('expectedAdapter')!=adapter or traffic.get('tcpEchoDelta')!=2 or traffic.get('udpEchoDelta')!=2:
   raise EvidenceError(f'{scope} actual TCP/UDP selection evidence incomplete')
  deltas=traffic.get('perAdapterTCPUDPDelta',{})
  selected=deltas.get(adapter)
  if not isinstance(selected,list) or len(selected)!=2 or selected[0]<=0 or selected[1]<=0:
   raise EvidenceError(f'{scope} selected relay did not carry new TCP+UDP')
 fallback=by_name['semantic-explicit-fallback']
 if any(fallback.get(k)!=v for k,v in {'primaryTCPDelta':0,'primaryUDPDelta':0,'alternateTCPDelta':0,'alternateUDPDelta':0,'fallbackTCPDelta':2,'fallbackUDPDelta':2,'controlledEchoTCPDelta':2,'controlledEchoUDPDelta':2}.items()):
  raise EvidenceError('explicit fallback control did not prove both protocols')
 mixed=by_name.get('basic-mixed-dns-routes')
 if not isinstance(mixed,dict) or mixed.get('mixedL3L7') is not True or mixed.get('directTCPDelta',0)<=0 or mixed.get('directUDPDelta',0)<=0:
  raise EvidenceError('actual mixed L3/L7 direct-leg TCP/UDP evidence missing')

def validate_instrumentation(receipt:dict,expected:dict,root:pathlib.Path)->None:
 row=receipt
 if not isinstance(row,dict) or set(row)!={'argv','exitCode','timedOut','stdout','stderr'} or type(row.get('exitCode')) is not int or row['exitCode']!=0 or row.get('timedOut') is not False:
  raise EvidenceError('instrumentation command did not complete with exit 0')
 argv=row['argv']
 if (not isinstance(argv,list) or not argv or not isinstance(argv[0],str) or pathlib.Path(argv[0]).name!='adb'
     or not expected.get('serial') or argv[1:]!=['-s',expected['serial'],'shell','am','instrument','-w',PACKAGE+'/.Stage9Instrumentation']):
  raise EvidenceError('instrumentation command did not target the exact fixture entry point')
 text=receipt.get('stdout')
 if not isinstance(text,str) or receipt.get('stderr')!='': raise EvidenceError('instrumentation output is missing or has stderr')
 lines=text.splitlines()
 if not lines or lines[-1]!='INSTRUMENTATION_CODE: 0' or any(not line.startswith('INSTRUMENTATION_RESULT: ') for line in lines[:-1]):
  raise EvidenceError('instrumentation did not produce one successful terminal code')
 fields={}
 for line in lines[:-1]:
  key,sep,value=line.removeprefix('INSTRUMENTATION_RESULT: ').partition('=')
  if not sep or not key or key in ('error','shortMsg','longMsg','stack','stream','numtests','current'):
   raise EvidenceError('unexpected failure or test-runner field in fixture output')
  if key in fields: raise EvidenceError(f'duplicate instrumentation field {key}')
  fields[key]=value
 required={'boundedCleanup':'true','childReaped':'true','streamsDrained':'true','exitCode':'0','probeExitCode':'0','result':'PASS','package':PACKAGE,'version':'v1.19.34-local-stage8-da129c9','abi':expected['abi']}
 for key,value in required.items():
  if fields.get(key)!=value: raise EvidenceError(f'instrumentation field {key} does not prove {value}')
 try: uid=int(fields['uid']); euid=int(fields['effectiveUid'])
 except (KeyError,ValueError) as e: raise EvidenceError('instrumentation UID fields are missing') from e
 if uid<10000 or euid!=uid: raise EvidenceError('instrumentation was not an ordinary app UID')
 summary=read_json(root/'stage9-summary.json')
 if summary.get('result')!='PASS' or summary.get('uid')!=uid or summary.get('effectiveUid')!=euid or summary.get('probeExitCode')!=0 or summary.get('version')!=fields.get('version') or summary.get('abi')!=fields.get('abi'):
  raise EvidenceError('instrumentation output disagrees with fixture summary')

def validate_tree(root:pathlib.Path, expected:dict, device:dict)->dict:
 validate_device(device,expected)
 for rel in REQUIRED_FILES:
  path=root/rel
  if not path.is_file() or path.is_symlink(): raise EvidenceError(f'missing/non-regular raw fixture evidence: {rel}')
 files=[p for p in root.rglob('*') if p.is_file()]
 if len(files)>512: raise EvidenceError(f'fixture evidence file count exceeds bound: {len(files)}')
 total=sum(p.stat().st_size for p in files)
 if total>64*1024*1024: raise EvidenceError(f'fixture evidence bytes exceed 64 MiB bound: {total}')
 validate_instrumentation(read_json(root/'instrumentation-command.json'), expected, root)
 summary=read_json(root/'stage9-summary.json')
 raw=read_json(root/'stage9-probe-result.json')
 if read_json(root/'stage9-work/result.json')!=raw: raise EvidenceError('exported raw result differs from probe result copy')
 progress=read_json(root/'stage9-work/progress.json')
 if progress!=raw.get('records'): raise EvidenceError('progress receipts do not match terminal raw records')
 validate_summary(summary,raw,expected)
 records=raw.get('records')
 validate_loopback_evidence(root,{row.get('case'):row for row in records if isinstance(row,dict)})
 return {'status':'PASS','files':len(files),'bytes':total,'fileSha256':{str(p.relative_to(root)):sha(p) for p in sorted(files)},'abi':expected['abi'],'coreSha256':summary['coreSha256'],'probeSha256':summary['probeSha256'],'uid':summary['uid'],'selinuxContext':summary['selinuxContext']}

def main()->int:
 ap=argparse.ArgumentParser()
 ap.add_argument('--tree',required=True,type=pathlib.Path)
 ap.add_argument('--device-json',required=True,type=pathlib.Path)
 ap.add_argument('--expected-serial',required=True)
 ap.add_argument('--expected-api',required=True,type=int)
 ap.add_argument('--expected-abi',required=True,choices=sorted(CORE))
 ap.add_argument('--expected-manufacturer',required=True)
 ap.add_argument('--expected-model',required=True)
 ap.add_argument('--expected-device',required=True)
 ap.add_argument('--probe-sha256',required=True)
 args=ap.parse_args()
 expected={'serial':args.expected_serial,'api':args.expected_api,'abi':args.expected_abi,'manufacturer':args.expected_manufacturer,'model':args.expected_model,'device':args.expected_device,'probeSha256':args.probe_sha256}
 try:
  result=validate_tree(args.tree,expected,read_json(args.device_json))
  print(json.dumps(result,indent=2,ensure_ascii=False)); return 0
 except EvidenceError as e:
  print(json.dumps({'status':'FAIL','error':str(e)},indent=2)); return 1

if __name__=='__main__': raise SystemExit(main())
