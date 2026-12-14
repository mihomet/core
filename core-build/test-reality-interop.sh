#!/usr/bin/env bash
# Build independent Mihomo/Go1.26 and Xray/Go1.27 fixtures; use loopback only.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MIHOMO_SOURCE="${1:?Usage: test-reality-interop.sh MIHOMO_GIT_CHECKOUT XRAY_GIT_CHECKOUT}"
XRAY_SOURCE="${2:?Xray Git checkout required}"
MIHOMO_COMMIT="${MIHOMO_COMMIT:-af0c8cd6fe314e01cad8bb6bfbe3df717262a1a0}"
XRAY_COMMIT="a4a3dff5b20c2faae567b742c172c7b95e75c083"
[[ "$MIHOMO_COMMIT" =~ ^[0-9a-f]{40}$ ]] || { echo 'Full Mihomo commit required' >&2; exit 1; }
WORK_DIR="$(mktemp -d /tmp/mihomet-reality-interop.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT
mkdir -p "$WORK_DIR/mihomo" "$WORK_DIR/xray"
git -C "$MIHOMO_SOURCE" archive "$MIHOMO_COMMIT" | tar -xf - -C "$WORK_DIR/mihomo"
git -C "$XRAY_SOURCE" archive "$XRAY_COMMIT" | tar -xf - -C "$WORK_DIR/xray"
git -C "$WORK_DIR/mihomo" apply --check "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
git -C "$WORK_DIR/mihomo" apply "$SCRIPT_DIR/../core-patch/mihomo-android-nonroot.patch"
printf 'REALITY interop: Mihomo %s; Xray %s; separate dependency graphs\n' "$MIHOMO_COMMIT" "$XRAY_COMMIT"

docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/interop" -v "$SCRIPT_DIR/reality-interop:/fixture:ro" \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e CGO_ENABLED=0 \
  -w /interop/mihomo golang:1.26 \
  go build -mod=readonly -p 2 -buildvcs=false -o /interop/client /fixture/client/main.go

if [ -n "${REALITY_SERVER_GO:-}" ]; then
  case "$(GOTOOLCHAIN=local "$REALITY_SERVER_GO" env GOVERSION)" in
    go1.27*) ;;
    *) echo 'Xray fixture requires Go 1.27' >&2; exit 1 ;;
  esac
  (cd "$WORK_DIR/xray"
    GOTOOLCHAIN=local GOMAXPROCS=2 GOMEMLIMIT=2GiB CGO_ENABLED=0 \
      "$REALITY_SERVER_GO" test -mod=readonly -p 2 -c -o "$WORK_DIR/server.test" "$SCRIPT_DIR/reality-interop/server_test.go")
else
  docker run --rm --init --cpus=2 --memory=3g \
    -v "$WORK_DIR:/interop" -v "$SCRIPT_DIR/reality-interop:/fixture:ro" \
    -v mihomet-xray-gomodcache:/gomodcache -v mihomet-xray-gocache:/gocache \
    -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
    -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e CGO_ENABLED=0 \
    -w /interop/xray golang:1.27 \
    go test -mod=readonly -p 2 -c -o /interop/server.test /fixture/server_test.go
fi

REALITY_CLIENT_BINARY="$WORK_DIR/client" GOMAXPROCS=2 GOMEMLIMIT=2GiB \
  "$WORK_DIR/server.test" -test.v -test.timeout=90s
