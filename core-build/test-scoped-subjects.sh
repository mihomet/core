#!/usr/bin/env bash
# Reproduce one bounded stage7 phase under ONE caller-owned shared build lock.
# Release the outer lock between phases. This script never acquires it itself.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE=golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f
PHASE="$1"
WORK="$(realpath "$2")"
COMMON=(--rm --init --network=none --cpus=2 --memory=3g -v "$WORK:/work" -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2)
case "$PHASE" in
 go)
  docker run "${COMMON[@]}" -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
   -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local -w /work/mihomo "$IMAGE" sh -ec '
   set -x
   go version
   go test -mod=readonly -p 2 -count=1 -timeout=180s -json ./constant ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor > /work/ordinary.jsonl
   go test -mod=readonly -p 2 -race -count=3 -timeout=180s -json ./constant ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor > /work/race.jsonl
   go vet -mod=readonly -p 2 . ./constant ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor
   mkdir -p /work/bin
   go build -mod=readonly -p 2 -trimpath -buildvcs=false -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe" -o /work/bin/core .
   go version -m /work/bin/core > /work/build-info.txt
   sha256sum /work/bin/core
   '
  ;;
 reference)
  # $WORK/xray is a clean exact pinned archive. No upstream source is instrumented.
  cp "$SCRIPT_DIR/leastload-reference/router_bridge.go" "$WORK/xray/app/router/mihomet_leastload_reference.go"
  cp "$SCRIPT_DIR/scoped-subject-reference/reference_test.go" "$WORK/xray/infra/conf/mihomet_leastload_reference_test.go"
  docker run "${COMMON[@]}" -v /usr/lib/go:/usr/lib/go:ro -e GOROOT=/usr/lib/go \
   -v /home/misha/go/pkg/mod:/gomodcache -v /home/misha/.cache/go-build:/gocache \
   -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
   -e MIHOMET_LEASTLOAD_VECTORS=/work/vectors.json -w /work/xray "$IMAGE" sh -ec '
   /usr/lib/go/bin/go version
   /usr/lib/go/bin/go test -mod=readonly -p 2 -count=1 -timeout=120s -v -run "^TestMihometScopedLeastLoadReference$" ./infra/conf
   '
  ;;
 executable)
  # Task-owned bin/accepted and bin/stock copies must be executable, hash-verified.
  docker run "${COMMON[@]}" -v "$SCRIPT_DIR:/scripts:ro" -w /work "$IMAGE" \
   python3 /scripts/verify-scoped-subject-capabilities.py --new /work/bin/core \
   --accepted /work/bin/accepted --stock /work/bin/stock \
   --fixtures /work/mihomo/config/testdata/scoped-subjects --output /work/executable-evidence
  ;;
 *) echo 'Usage: test-scoped-subjects.sh {go|reference|executable} /absolute/prepared-phase-directory' >&2; exit 2 ;;
esac
