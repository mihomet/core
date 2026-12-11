#!/usr/bin/env bash
# Run under ONE outer lock:
# flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
#   ./core-build/test-leastload-observer.sh /path/to/mihomo-git /path/to/Xray-git
# No child command acquires the lock again.
set -euo pipefail
if [ "$#" -ne 2 ]; then
  echo "Usage: $0 /path/to/mihomo-git /path/to/Xray-core-git (under the shared build lock)" >&2
  exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIHOMO_COMMIT=0455d0d28c4526937380505153e65a843d8612e8
XRAY_COMMIT=a4a3dff5b20c2faae567b742c172c7b95e75c083
WORK_DIR="$(mktemp -d "${OBSERVER_WORK_PARENT:-${TMPDIR:-/tmp}}/mihomet-observer.XXXXXX")"
if [ "${OBSERVER_KEEP_WORK:-0}" != 1 ]; then
  trap 'rm -rf "$WORK_DIR"' EXIT
fi
mkdir "$WORK_DIR/mihomo" "$WORK_DIR/xray"
git -C "$1" archive "$MIHOMO_COMMIT" | tar -x -C "$WORK_DIR/mihomo"
git -C "$2" archive "$XRAY_COMMIT" | tar -x -C "$WORK_DIR/xray"
git -C "$WORK_DIR/mihomo" apply --check "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
git -C "$WORK_DIR/mihomo" apply "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
cp "$SCRIPT_DIR/leastload-observer-reference/clock_bridge.go" "$WORK_DIR/xray/app/observatory/burst/mihomet_reference_bridge.go"
cp "$SCRIPT_DIR/leastload-observer-reference/reference_test.go" "$WORK_DIR/xray/app/observatory/burst/mihomet_reference_test.go"
python3 "$SCRIPT_DIR/leastload-observer-reference/instrument.py" "$WORK_DIR/xray"
printf 'leastLoad observer: Mihomo %s; Xray %s; scratch %s\n' "$MIHOMO_COMMIT" "$XRAY_COMMIT" "$WORK_DIR"

docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v -coverprofile=/work/observer.cover \
    -run "^(TestLeastLoadObserver|TestHealthCheck|TestProviderReload)" \
    ./adapter/provider ./adapter ./adapter/outboundgroup ./tunnel
  go test -mod=readonly -p 2 -race -count=1 -timeout 120s \
    -run "^(TestLeastLoadObserver|TestHealthCheck|TestProviderReload)" \
    ./adapter/provider ./adapter ./adapter/outboundgroup ./tunnel
  go vet -mod=readonly -p 2 ./adapter/provider ./adapter ./adapter/outboundgroup ./tunnel ./hub/executor
  '

XRAY_IMAGE=golang:1.27
XRAY_GO=go
XRAY_GO_MOUNTS=()
if [ -n "${OBSERVER_XRAY_GOROOT:-}" ]; then
  case "$(GOTOOLCHAIN=local "$OBSERVER_XRAY_GOROOT/bin/go" env GOVERSION)" in
    go1.27*) ;;
    *) echo 'The Xray observer reference requires Go 1.27' >&2; exit 1 ;;
  esac
  XRAY_IMAGE=golang:1.26
  XRAY_GO="$OBSERVER_XRAY_GOROOT/bin/go"
  XRAY_GO_MOUNTS=(-v "$OBSERVER_XRAY_GOROOT:$OBSERVER_XRAY_GOROOT:ro" -e GOROOT="$OBSERVER_XRAY_GOROOT")
fi
docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" "${XRAY_GO_MOUNTS[@]}" \
  -v "${OBSERVER_XRAY_GOMODCACHE:-mihomet-xray-gomodcache}:/gomodcache" \
  -v "${OBSERVER_XRAY_GOCACHE:-mihomet-xray-gocache}:/gocache" \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -e MIHOMET_OBSERVER_VECTORS=/work/mihomo/adapter/provider/testdata/leastload_observer_xray_v26.10.31.json \
  -w /work/xray "$XRAY_IMAGE" "$XRAY_GO" test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run '^TestMihometObserver' ./app/observatory/burst
