#!/usr/bin/env bash
# Invoke under one outer build-resources.lock flock. Children never reacquire it.
set -euo pipefail
if [ "$#" -ne 2 ]; then
  echo "Usage: $0 /path/to/mihomo-git /path/to/Xray-git (under shared build lock)" >&2
  exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="$(mktemp -d "${RUNTIME_WORK_PARENT:-${TMPDIR:-/tmp}}/mihomet-runtime.XXXXXX")"
if [ "${RUNTIME_KEEP_WORK:-0}" != 1 ]; then
  trap 'rm -rf "$WORK_DIR"' EXIT
fi
mkdir "$WORK_DIR/mihomo" "$WORK_DIR/xray"
git -C "$1" archive 0455d0d28c4526937380505153e65a843d8612e8 | tar -x -C "$WORK_DIR/mihomo"
git -C "$2" archive a4a3dff5b20c2faae567b742c172c7b95e75c083 | tar -x -C "$WORK_DIR/xray"
git -C "$WORK_DIR/mihomo" apply --check "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
git -C "$WORK_DIR/mihomo" apply "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
cp "$SCRIPT_DIR/leastload-reference/router_bridge.go" "$WORK_DIR/xray/app/router/mihomet_leastload_reference.go"
cp "$SCRIPT_DIR/leastload-reference/reference_test.go" "$WORK_DIR/xray/infra/conf/mihomet_leastload_reference_test.go"
printf 'leastLoad runtime scratch: %s\n' "$WORK_DIR"
docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  go test -mod=readonly -p 2 -count=1 -timeout 180s -v -coverprofile=/work/runtime.cover \
    ./adapter/outboundgroup ./adapter/provider ./config ./tunnel ./hub/executor
  go test -mod=readonly -p 2 -race -count=1 -timeout 180s \
    -run "^(TestLeastLoadRuntime|TestLoadBalance|TestHealthCheck|TestLeastLoadObserver|TestProviderReload|TestValidateDialerProxies)" \
    ./adapter/outboundgroup ./adapter/provider ./config ./tunnel ./hub/executor
  go vet -mod=readonly -p 2 ./adapter/outboundgroup ./adapter/provider ./config ./tunnel ./hub/executor
  '
XRAY_IMAGE=golang:1.27
XRAY_GO=go
XRAY_GO_MOUNTS=()
if [ -n "${RUNTIME_XRAY_GOROOT:-}" ]; then
  case "$(GOTOOLCHAIN=local "$RUNTIME_XRAY_GOROOT/bin/go" env GOVERSION)" in
    go1.27*) ;;
    *) echo 'Pinned Xray requires Go 1.27' >&2; exit 1 ;;
  esac
  XRAY_IMAGE=golang:1.26
  XRAY_GO="$RUNTIME_XRAY_GOROOT/bin/go"
  XRAY_GO_MOUNTS=(-v "$RUNTIME_XRAY_GOROOT:$RUNTIME_XRAY_GOROOT:ro" -e GOROOT="$RUNTIME_XRAY_GOROOT")
fi
docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" "${XRAY_GO_MOUNTS[@]}" \
  -v "${RUNTIME_XRAY_GOMODCACHE:-mihomet-xray-gomodcache}:/gomodcache" \
  -v "${RUNTIME_XRAY_GOCACHE:-mihomet-xray-gocache}:/gocache" \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -e MIHOMET_LEASTLOAD_VECTORS=/work/mihomo/adapter/outboundgroup/testdata/leastload_xray_v26.10.31.json \
  -w /work/xray "$XRAY_IMAGE" "$XRAY_GO" test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run '^TestMihometLeastLoadReference$' ./infra/conf
