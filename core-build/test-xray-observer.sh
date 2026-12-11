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
mkdir "$WORK_DIR/mihomo" "$WORK_DIR/xray"
git -C "$1" archive 0455d0d28c4526937380505153e65a843d8612e8 | tar -x -C "$WORK_DIR/mihomo"
git -C "$2" archive a4a3dff5b20c2faae567b742c172c7b95e75c083 | tar -x -C "$WORK_DIR/xray"
git -C "$WORK_DIR/mihomo" apply --check "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
git -C "$WORK_DIR/mihomo" apply "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
python3 - "$SCRIPT_DIR" "$WORK_DIR" <<'PY'
from pathlib import Path
import sys,hashlib,json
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
PY
python3 "$SCRIPT_DIR/leastload-observer-reference/instrument.py" "$WORK_DIR/xray"
python3 "$SCRIPT_DIR/xray-observer-reference/instrument.py" "$WORK_DIR/xray"
printf 'Xray observatory: scratch %s; patch ' "$WORK_DIR"
sha256sum "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
docker run --rm --init --network=none --cpus=2 --memory=3g \
 -v "$WORK_DIR:/work" \
 -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
 -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
 -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
 -w /work/mihomo golang:1.26 sh -ec '
 go test -mod=readonly -p 2 -count=1 -timeout 180s -v \
  -run "^(TestXray|TestCoordinatorXray|TestHealthCheck|TestLeastLoadObserver|TestLeastLoadRuntime|TestProviderReload)" \
  ./adapter/provider ./adapter/outboundgroup ./config ./tunnel
 go test -mod=readonly -p 2 -race -count=3 -timeout 180s \
  -run "^(TestXrayObserver|TestXrayNative|TestCoordinatorXray)" ./adapter/provider ./adapter/outboundgroup ./config ./tunnel
 go vet -mod=readonly -p 2 ./adapter/provider ./adapter/outboundgroup ./config ./tunnel ./hub/executor
 '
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
