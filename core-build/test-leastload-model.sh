#!/usr/bin/env bash
# Test the canonical patch's pure leastLoad model against the pinned Xray code.
# Only clean archives are modified. No probes, Android builds or runtime wiring.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "Usage: $0 /path/to/mihomo-git /path/to/Xray-core-git" >&2
  exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIHOMO_COMMIT=af0c8cd6fe314e01cad8bb6bfbe3df717262a1a0
XRAY_COMMIT=a4a3dff5b20c2faae567b742c172c7b95e75c083
# A task-owned directory can retain commands, sources and coverage for review.
WORK_DIR="$(mktemp -d "${LEASTLOAD_WORK_PARENT:-${TMPDIR:-/tmp}}/mihomet-leastload.XXXXXX")"
if [ "${LEASTLOAD_KEEP_WORK:-0}" != 1 ]; then
  trap 'rm -rf "$WORK_DIR"' EXIT
fi
mkdir "$WORK_DIR/mihomo" "$WORK_DIR/xray"
git -C "$1" archive "$MIHOMO_COMMIT" | tar -x -C "$WORK_DIR/mihomo"
git -C "$2" archive "$XRAY_COMMIT" | tar -x -C "$WORK_DIR/xray"
git -C "$WORK_DIR/mihomo" apply --check "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
git -C "$WORK_DIR/mihomo" apply "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
cp "$SCRIPT_DIR/leastload-reference/router_bridge.go" "$WORK_DIR/xray/app/router/mihomet_leastload_reference.go"
cp "$SCRIPT_DIR/leastload-reference/reference_test.go" "$WORK_DIR/xray/infra/conf/mihomet_leastload_reference_test.go"
printf 'leastLoad model: Mihomo %s; Xray %s; scratch %s\n' "$MIHOMO_COMMIT" "$XRAY_COMMIT" "$WORK_DIR"

docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 \
  go test -mod=readonly -p 2 -count=1 -timeout 120s -coverprofile=/work/leastload.cover ./adapter/outboundgroup

docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 \
  go test -mod=readonly -p 2 -race -count=1 -timeout 120s ./adapter/outboundgroup

# Optional installed Go 1.27 runs INSIDE the same resource-bounded container.
# It uses its own module/build caches, never Mihomo's module or dependency graph.
XRAY_IMAGE=golang:1.27
XRAY_GO=go
XRAY_GO_MOUNTS=()
if [ -n "${LEASTLOAD_XRAY_GOROOT:-}" ]; then
  XRAY_IMAGE=golang:1.26
  case "$(GOTOOLCHAIN=local "$LEASTLOAD_XRAY_GOROOT/bin/go" env GOVERSION)" in
    go1.27*) ;;
    *) echo 'The Xray reference requires Go 1.27' >&2; exit 1 ;;
  esac
  XRAY_GO="$LEASTLOAD_XRAY_GOROOT/bin/go"
  XRAY_GO_MOUNTS=(-v "$LEASTLOAD_XRAY_GOROOT:$LEASTLOAD_XRAY_GOROOT:ro" -e GOROOT="$LEASTLOAD_XRAY_GOROOT")
fi
docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" "${XRAY_GO_MOUNTS[@]}" \
  -v "${LEASTLOAD_XRAY_GOMODCACHE:-mihomet-xray-gomodcache}:/gomodcache" \
  -v "${LEASTLOAD_XRAY_GOCACHE:-mihomet-xray-gocache}:/gocache" \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -e MIHOMET_LEASTLOAD_VECTORS=/work/mihomo/adapter/outboundgroup/testdata/leastload_xray_v26.10.31.json \
  -w /work/xray "$XRAY_IMAGE" "$XRAY_GO" test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run '^(TestMihometLeastLoadReference|TestWeight|TestSelectLeast.*|TestHealthPingResults.*)$' \
  ./infra/conf ./app/router ./app/observatory/burst
