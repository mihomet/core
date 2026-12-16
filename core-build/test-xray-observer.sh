#!/usr/bin/env bash
# Invoke under ONE outer shared flock; this script never acquires another lock.
set -euo pipefail
if [ "$#" -ne 2 ]; then
 echo "Usage: $0 /path/to/mihomo-git /path/to/Xray-git (under shared build lock)" >&2
 exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="$(mktemp -d "${XRAY_OBSERVER_WORK_PARENT:-${TMPDIR:-/tmp}}/mihomet-xray-observer.XXXXXX")"
if [ "${XRAY_OBSERVER_KEEP_WORK:-0}" != 1 ]; then trap 'rm -rf "$WORK_DIR"' EXIT; fi
if [ -n "${XRAY_OBSERVER_RESULT_PATH:-}" ]; then printf '%s\n' "$WORK_DIR" > "$XRAY_OBSERVER_RESULT_PATH"; fi
mkdir "$WORK_DIR/mihomo" "$WORK_DIR/xray" "$WORK_DIR/bin"
# Reproduce the historical capability set on its original Mihomo base.
# The current fork advertises additional IDs and has moved to a new base.
git -C "$SCRIPT_DIR/.." show 4c0cb30a180a1c72339d0684acee0153c90ca3bb:core-patch/mihomo-android-nonroot.patch > "$WORK_DIR/stage.patch"
( cd "$WORK_DIR" && printf '%s  stage.patch\n' bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735 | sha256sum -c - )
git -C "$1" archive 0455d0d28c4526937380505153e65a843d8612e8 | tar -x -C "$WORK_DIR/mihomo"
git -C "$2" archive a4a3dff5b20c2faae567b742c172c7b95e75c083 | tar -x -C "$WORK_DIR/xray"
git -C "$WORK_DIR/mihomo" apply --check "$WORK_DIR/stage.patch"
git -C "$WORK_DIR/mihomo" apply "$WORK_DIR/stage.patch"
python3 - "$SCRIPT_DIR" "$WORK_DIR" <<'PY'
from pathlib import Path
import sys,hashlib,json,re,os
scripts,work=map(Path,sys.argv[1:])
ref=scripts/'xray-observer-reference'
x=work/'xray'
for a,b in [
 ('basic_http_bridge.go','app/observatory/mihomet_http_bridge.go'),
 ('burst_http_bridge.go','app/observatory/burst/mihomet_http_bridge.go'),
 ('reference_http_adapter_test.go','app/observatory/mihomet_http_adapter_test.go'),
 ('basic_schedule_bridge.go','app/observatory/mihomet_schedule_bridge.go'),
 ('basic_schedule_test.go','app/observatory/mihomet_schedule_test.go'),
 ('burst_schedule_bridge.go','app/observatory/burst/mihomet_schedule_bridge.go'),
 ('burst_schedule_test.go','app/observatory/burst/mihomet_schedule_test.go')]:
 (x/b).write_bytes((ref/a).read_bytes())
(x/'app/observatory/mihomet_http_contract_test.go').write_text((ref/'http_contract_test.go').read_text().replace('package provider','package observatory_test',1))
for a,b in [('clock_bridge.go','app/observatory/burst/mihomet_reference_bridge.go'),('reference_test.go','app/observatory/burst/mihomet_reference_test.go')]:
 (x/b).write_bytes((scripts/'leastload-observer-reference'/a).read_bytes())
original=(ref/'coordinator_constructor_race_test.go').read_bytes()
assert hashlib.sha256(original).hexdigest()=='19959609a32ec55ba6dccc6bb37475bda66f079497d10aa2ee5bb0846a09b8b0'
assert (work/'mihomo/adapter/provider/coordinator_constructor_race_test.go').read_bytes()==original
excluded=(ref/'coordinator_unselected_refresh_test.go').read_bytes()
assert hashlib.sha256(excluded).hexdigest()=='755aa8d37d843edcb37b2fe0b7468b2831391c95d99314f27b54ac56675531e6'
assert (work/'mihomo/adapter/provider/coordinator_unselected_refresh_test.go').read_bytes()==excluded
graph=(ref/'coordinator_xray_graph_test.go').read_bytes()
assert hashlib.sha256(graph).hexdigest()=='a41e6bc97ac96f5e96009a1c0898ad244c880580098b96c3a5626a414653751c'
assert (work/'mihomo/config/coordinator_xray_graph_test.go').read_bytes()==graph
selection=(ref/'coordinator_selection_publication_test.go').read_bytes()
assert hashlib.sha256(selection).hexdigest()=='05a0a93faae576b66547d923d327275fe1215c487eccf40fe8fa788c9bc8c374'
assert (work/'mihomo/adapter/provider/coordinator_selection_publication_test.go').read_bytes()==selection
coherent=(ref/'coordinator_selection_coherent_sources_test.go').read_bytes()
assert hashlib.sha256(coherent).hexdigest()=='3a72e938d6ba0b21b0e7f4886f1aaede30e3d1cc4f83e5faf04e4e1c46a113e6'
assert (work/'mihomo/adapter/provider/coordinator_selection_coherent_sources_test.go').read_bytes()==coherent
patch=(work/'stage.patch').read_bytes()
assert hashlib.sha256(patch[:317723]).hexdigest()=='5d77bb778f5cb9784854cee4b48fd5cc55e7463167f6f26cc537b192a5d605a8'
paths=sorted(set(b.decode() for a,b in re.findall(rb'^diff --git a/(\S+) b/(\S+)$',patch,re.M)))
expected=os.environ.get('XRAY_OBSERVER_EXPECTED_SOURCE')
files={}
for path in paths:
 data=(work/'mihomo'/path).read_bytes()
 digest=hashlib.sha256(data).hexdigest()
 if expected:
  assert data==(Path(expected)/path).read_bytes(), 'executed source mismatch: '+path
 files[path]=digest
(work/'canonical-apply.json').write_text(json.dumps({
 'patchBytes':len(patch),'patchSha256':hashlib.sha256(patch).hexdigest(),
 'acceptedPrefixBytes':317723,'acceptedPrefixExact':True,
 'allPatchedPaths':files,'expectedSource':expected,'allExpectedPathsEqual':bool(expected),
 'upstreamCommit':'0455d0d28c4526937380505153e65a843d8612e8'
},indent=2)+'\n')
PY
python3 "$SCRIPT_DIR/leastload-observer-reference/instrument.py" "$WORK_DIR/xray"
python3 "$SCRIPT_DIR/xray-observer-reference/instrument.py" "$WORK_DIR/xray"
printf 'Xray observatory: scratch %s; patch ' "$WORK_DIR"
sha256sum "$WORK_DIR/stage.patch"
TEST_FILTER='^(TestXray|TestCoordinatorXray|TestHealthCheck|TestLeastLoadObserver|TestLeastLoadRuntime|TestProviderReload|TestCoreCapabilities|TestCapabilities)'
if [ "${XRAY_OBSERVER_SCOPE:-full}" = delta ]; then
 TEST_FILTER='^(TestXrayObserver|TestXrayNative|TestXrayDialer|TestCoordinatorXray|TestCoreCapabilities|TestCapabilities)'
fi
if [ "${XRAY_OBSERVER_SCOPE:-full}" = lifecycle ]; then
 TEST_FILTER='^(TestXrayObserver|TestXrayNative|TestXrayDialer|TestCoordinatorXray|TestHealthCheck|TestLeastLoadObserver|TestLeastLoadRuntime|TestProviderReload|TestCoreCapabilities|TestCapabilities)'
fi
docker run --rm --init --network=none --cpus=2 --memory=3g \
 -v "$WORK_DIR:/work" \
 -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
 -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
 -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
 -e TEST_FILTER="$TEST_FILTER" -e BUILD_EXECUTABLE="${XRAY_OBSERVER_BUILD:-0}" \
 -w /work/mihomo golang:1.26 sh -ec '
 set -x
 go test -mod=readonly -p 2 -count=1 -timeout 180s -v \
  -run "$TEST_FILTER" \
  ./constant ./adapter ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route
 go test -mod=readonly -p 2 -race -count=3 -timeout 180s \
  -run "$TEST_FILTER" ./constant ./adapter ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route
 go vet -mod=readonly -p 2 . ./constant ./adapter ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor
 if [ "$BUILD_EXECUTABLE" = 1 ]; then
  go build -mod=readonly -p 2 -trimpath -buildvcs=false \
   -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe" -o /work/bin/observatory .
 fi
 '
if [ "${XRAY_OBSERVER_REFERENCE:-1}" = 0 ]; then
 printf 'Reference transport/cadence reused by exact source/fixture hashes; delta checks completed\n'
 exit 0
fi
XRAY_IMAGE=golang:1.27
XRAY_GO=go
XRAY_GO_MOUNTS=()
if [ -n "${XRAY_OBSERVER_GOROOT:-}" ]; then
 case "$(GOTOOLCHAIN=local "$XRAY_OBSERVER_GOROOT/bin/go" env GOVERSION)" in
  go1.27*) ;;
  *) echo 'Pinned Xray reference needs Go 1.27' >&2; exit 1 ;;
 esac
 XRAY_IMAGE=golang:1.26
 XRAY_GO="$XRAY_OBSERVER_GOROOT/bin/go"
 XRAY_GO_MOUNTS=(-v "$XRAY_OBSERVER_GOROOT:$XRAY_OBSERVER_GOROOT:ro" -e GOROOT="$XRAY_OBSERVER_GOROOT")
fi
docker run --rm --init --network=none --cpus=2 --memory=3g \
 -v "$WORK_DIR:/work" "${XRAY_GO_MOUNTS[@]}" \
 -v "${XRAY_OBSERVER_GOMODCACHE:-mihomet-xray-gomodcache}:/gomodcache" \
 -v "${XRAY_OBSERVER_GOCACHE:-mihomet-xray-gocache}:/gocache" \
 -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
 -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
 -e MIHOMET_OBSERVER_VECTORS=/work/mihomo/adapter/provider/testdata/leastload_observer_xray_v26.10.31.json \
 -e XRAY_REFERENCE_GO="$XRAY_GO" \
 -w /work/xray "$XRAY_IMAGE" sh -ec '
 "$XRAY_REFERENCE_GO" test -mod=readonly -p 2 -count=1 -timeout 90s -v \
  -run "^(TestXrayHTTP|TestMihometBasic)" ./app/observatory
 "$XRAY_REFERENCE_GO" test -mod=readonly -p 2 -count=1 -timeout 90s -v \
  -run "^(TestMihometXrayBurst|TestMihometObserverInitialAndTwoRoundsReference)" ./app/observatory/burst
 '
printf 'Xray observatory checks completed\n'
