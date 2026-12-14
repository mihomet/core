#!/usr/bin/env bash
# Run under one outer build-resources.lock; children never reacquire it.
set -euo pipefail
if [ "$#" -ne 1 ]; then
  echo "Usage: $0 /path/to/pinned-mihomo-git (under shared build lock)" >&2
  exit 2
fi
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="$(mktemp -d "${CAPABILITIES_WORK_PARENT:-${TMPDIR:-/tmp}}/mihomet-capabilities.XXXXXX")"
if [ "${CAPABILITIES_KEEP_WORK:-0}" != 1 ]; then
  trap 'rm -rf "$WORK_DIR"' EXIT
fi
mkdir "$WORK_DIR/mihomo" "$WORK_DIR/old" "$WORK_DIR/parent" "$WORK_DIR/bin"
# Reproduce the historical capability set on its original Mihomo base.
# The current fork advertises additional IDs and has moved to a new base.
git -C "$SCRIPT_DIR/.." show 82de8e39d1784a524c4c229195e67830eadc8290:core-patch/mihomo-android-nonroot.patch > "$WORK_DIR/stage.patch"
( cd "$WORK_DIR" && printf '%s  stage.patch\n' 5d77bb778f5cb9784854cee4b48fd5cc55e7463167f6f26cc537b192a5d605a8 | sha256sum -c - )
git -C "$1" archive 0455d0d28c4526937380505153e65a843d8612e8 > "$WORK_DIR/upstream.tar"
for tree in mihomo old parent; do
  tar -xf "$WORK_DIR/upstream.tar" -C "$WORK_DIR/$tree"
done
PATCH="$WORK_DIR/stage.patch"
head -c 289580 "$PATCH" > "$WORK_DIR/accepted-prefix.patch"
EXPECTED_PREFIX=a4c7cce005ba1c297486ae7ccf50a1c4e46e8cc9844b1041e5f6615996748083
ACTUAL_PREFIX="$(sha256sum "$WORK_DIR/accepted-prefix.patch")"
if [ "${ACTUAL_PREFIX%% *}" != "$EXPECTED_PREFIX" ]; then
  echo 'Accepted runtime patch prefix changed' >&2
  exit 1
fi
git -C "$WORK_DIR/parent" apply --check "$WORK_DIR/accepted-prefix.patch"
git -C "$WORK_DIR/parent" apply "$WORK_DIR/accepted-prefix.patch"
git -C "$WORK_DIR/mihomo" apply --check "$PATCH"
git -C "$WORK_DIR/mihomo" apply "$PATCH"
# Optional independent acceptance probes are copied unchanged and never enter
# production. The directory is explicitly selected by the caller.
if [ -n "${CAPABILITIES_INDEPENDENT_TEST:-}" ]; then
  cp "$CAPABILITIES_INDEPENDENT_TEST" "$WORK_DIR/mihomo/config/coordinator_capabilities_test.go"
fi
printf 'Capabilities scratch: %s\n' "$WORK_DIR"
docker run --rm --init --cpus=2 --memory=3g \
  -v "$WORK_DIR:/work" \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  set -x
  test -z "$(gofmt -l constant/capabilities*.go config/capabilities*.go main.go hub/route/capabilities_test.go hub/route/server.go config/config.go)"
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v -coverprofile=/work/capabilities.cover \
    ./constant ./config ./hub/route
  go test -mod=readonly -p 2 -race -count=3 -timeout 120s \
    -run "^(TestCapabilities|TestCoreCapabilities|TestCoordinatorCapabilities)" ./constant ./config ./hub/route
  go vet -mod=readonly -p 2 . ./constant ./config ./hub/route
  go build -mod=readonly -p 2 -trimpath -buildvcs=false \
    -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe" -o /work/bin/new .
  cd /work/old
  go build -mod=readonly -p 2 -trimpath -buildvcs=false \
    -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe" -o /work/bin/old .
  cd /work/parent
  go build -mod=readonly -p 2 -trimpath -buildvcs=false \
    -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe" -o /work/bin/parent .
  '
GOMAXPROCS=2 GOMEMLIMIT=2GiB python3 "$SCRIPT_DIR/verify-core-capabilities.py" \
  --new "$WORK_DIR/bin/new" --old "$WORK_DIR/bin/old" --parent "$WORK_DIR/bin/parent" \
  --output "$WORK_DIR/executable-evidence"
