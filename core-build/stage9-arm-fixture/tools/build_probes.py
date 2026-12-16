#!/usr/bin/env python3
"""Build stage9 runner probes for Android x86_64 and arm64 with pinned toolchain."""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, re, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[3]
SOURCE = ROOT / "core-build/android-probe"
NDK = pathlib.Path("/home/misha/Android/ndk/android-ndk-r29")
IMAGE = "golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f"
ABIS = {
    "x86_64": ("amd64", "x86_64-linux-android26-clang"),
    "arm64-v8a": ("arm64", "aarch64-linux-android26-clang"),
}

def sha(path: pathlib.Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024), b""): h.update(chunk)
    return h.hexdigest()

def run(argv: list[str], timeout: int=3600) -> dict:
    started=time.time()
    p=subprocess.run(argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return {"argv":argv,"exitCode":p.returncode,"elapsedSeconds":round(time.time()-started,3),"stdout":p.stdout,"stderr":p.stderr}

def main() -> int:
    ap=argparse.ArgumentParser()
    ap.add_argument("--output-dir", required=True, type=pathlib.Path)
    args=ap.parse_args()
    out=args.output_dir.resolve()
    out.mkdir(parents=True,exist_ok=False)
    source_before={p.name:sha(p) for p in sorted(SOURCE.glob("*.go"))}
    required={"main.go","main_test.go"}
    if set(source_before)!=required: raise SystemExit(f"unexpected probe sources: {sorted(source_before)}")
    if not NDK.is_dir() or not (NDK/"source.properties").is_file(): raise SystemExit("pinned NDK r29 missing")
    ndk_props=(NDK/"source.properties").read_text(errors="replace")
    receipt={"status":"running","builderScriptSha256":sha(pathlib.Path(__file__).resolve()),"sourceFiles":source_before,"dockerImage":IMAGE,"ndk":{"path":str(NDK),"sourcePropertiesSha256":sha(NDK/"source.properties"),"sourceProperties":ndk_props},"limits":{"cpus":2,"memoryBytes":3221225472,"memorySwapBytes":3221225472,"GOMAXPROCS":"2","GOMEMLIMIT":"512MiB","GOFLAGS":"-p=2"},"artifacts":{},"phases":[]}
    try:
        test_command=["docker","run","--rm","--init","--network=none","--cpus=2","--memory=3g","--memory-swap=3g",f"--user={os.getuid()}:{os.getgid()}","-v",f"{SOURCE}:/source:ro","-e","GOTOOLCHAIN=local","-e","GO111MODULE=off","-e","GOMAXPROCS=2","-e","GOMEMLIMIT=512MiB","-e","GOFLAGS=-p=2","-e","GOCACHE=/tmp/stage9-gocache","-w","/source",IMAGE,"sh","-ec","go version; GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go test -v -p 2 -count=1 -timeout=60s .; GOOS=linux GOARCH=amd64 CGO_ENABLED=1 CC=gcc go test -v -race -p 2 -count=1 -timeout=90s ."]
        test_phase=run(test_command,timeout=900)
        receipt["phases"].append({"name":"pinned-toolchain-ordinary-and-race-tests",**test_phase})
        (out/"source-tests.stdout.log").write_text(test_phase["stdout"])
        (out/"source-tests.stderr.log").write_text(test_phase["stderr"])
        if test_phase["exitCode"]!=0: raise RuntimeError(f"pinned Go ordinary/race tests exit {test_phase['exitCode']}")
        for abi,(goarch,ccname) in ABIS.items():
            abi_dir=out/abi; abi_dir.mkdir()
            hostcc=NDK/"toolchains/llvm/prebuilt/linux-x86_64/bin"/ccname
            if not hostcc.is_file(): raise RuntimeError(f"missing compiler: {hostcc}")
            command=["docker","run","--rm","--init","--network=none","--cpus=2","--memory=3g","--memory-swap=3g",f"--user={os.getuid()}:{os.getgid()}","-v",f"{SOURCE}:/source:ro","-v",f"{abi_dir}:/out","-v",f"{NDK}:/ndk:ro","-e","GOTOOLCHAIN=local","-e","GO111MODULE=off","-e","GOMAXPROCS=2","-e","GOMEMLIMIT=512MiB","-e","GOFLAGS=-p=2","-e","GOCACHE=/tmp/stage9-gocache","-e","CGO_ENABLED=1","-e","GOOS=android","-e",f"GOARCH={goarch}","-e",f"CC=/ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/{ccname}","-w","/source",IMAGE,"go","build","-p","2","-trimpath","-buildvcs=false","-ldflags", "-w -s -buildid=","-o","/out/libstage9probe.so","main.go"]
            phase=run(command)
            phase.update({"abi":abi,"goarch":goarch,"compiler":str(hostcc)})
            receipt["phases"].append(phase)
            (abi_dir/"build.stdout.log").write_text(phase["stdout"])
            (abi_dir/"build.stderr.log").write_text(phase["stderr"])
            if phase["exitCode"]!=0: raise RuntimeError(f"{abi} probe build exit {phase['exitCode']}")
            binary=abi_dir/"libstage9probe.so"
            if not binary.is_file() or binary.stat().st_size==0: raise RuntimeError(f"missing {binary}")
            inspect=run(["file",str(binary)])
            buildinfo=run(["docker","run","--rm","--network=none","--cpus=2","--memory=3g","--memory-swap=3g",f"--user={os.getuid()}:{os.getgid()}","-v",f"{binary}:/probe:ro","-v",f"{SOURCE}:/source:ro","-w","/source",IMAGE,"go","version","-m","/probe"])
            (abi_dir/"file.txt").write_text(inspect["stdout"]+inspect["stderr"])
            (abi_dir/"go-build-info.txt").write_text(buildinfo["stdout"]+buildinfo["stderr"])
            if inspect["exitCode"]!=0 or buildinfo["exitCode"]!=0: raise RuntimeError(f"{abi} binary inspection failed")
            receipt["artifacts"][abi]={"path":str(binary),"bytes":binary.stat().st_size,"sha256":sha(binary),"file":inspect["stdout"].strip(),"goBuildInfo":buildinfo["stdout"].strip(),"compiler":str(hostcc),"compileCommand":command}
        source_after={p.name:sha(p) for p in sorted(SOURCE.glob("*.go"))}
        if source_after!=source_before: raise RuntimeError("probe source changed during cross-build")
        java_source=ROOT/"core-build/stage9-arm-fixture/fixture/src/main/java/org/mihomet/corequalification/stage9/Stage9Instrumentation.java"
        java_before=sha(java_source)
        java_text=java_source.read_text()
        for symbol,abi in (("ARM64_PROBE_SHA","arm64-v8a"),("X86_64_PROBE_SHA","x86_64")):
            digest=receipt["artifacts"][abi]["sha256"]
            java_text,count=re.subn(r'(private static final String '+symbol+r' = ")[0-9a-f]{64}(";)',lambda m:m.group(1)+digest+m.group(2),java_text)
            if count!=1: raise RuntimeError(f"expected one Java constant for {symbol}, found {count}")
        java_source.write_text(java_text)
        receipt["javaProbeConstants"]={"sourcePath":str(java_source.relative_to(ROOT)),"sourceSha256Before":java_before,"sourceSha256After":sha(java_source)}
        receipt["status"]="PASS"
        receipt["sourceFilesAfter"] = source_after
        receipt["finishedAtUnix"] = time.time()
        (out/"probe-build.json").write_text(json.dumps(receipt,indent=2)+"\n")
        return 0
    except Exception as e:
        receipt["status"]="FAIL"
        receipt["error"]=str(e)
        receipt["finishedAtUnix"] = time.time()
        (out/"probe-build.failed.json").write_text(json.dumps(receipt,indent=2)+"\n")
        print(str(e),file=sys.stderr)
        return 1

if __name__=="__main__": raise SystemExit(main())
