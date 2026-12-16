#!/usr/bin/env bash
# core-build/build-core.sh — build the Mihomet patched mihomo core for Android.
#
# Builds upstream mihomo v1.19.35 + core-patch/mihomo-android-nonroot.patch
# as three GOOS=android binaries:
#
#   arm64-v8a   -> GOARCH=arm64              -> dist/libmihomo-arm64-v8a.so
#   armeabi-v7a -> GOARCH=arm GOARM=7        -> dist/libmihomo-armeabi-v7a.so
#   x86_64      -> GOARCH=amd64              -> dist/libmihomo-x86_64.so
#
# Build configuration mirrors the official MetaCubeX release workflow
# (.github/workflows/build.yml @ v1.19.35): android targets are cgo builds
# linked with the Android NDK clang (android/amd64 has no internal-linker
# support, so CGO_ENABLED=0 cannot produce it), with -tags with_gvisor (the
# gVisor TUN stack, same tag as the official Makefile GOBUILD), -trimpath and
# -w -s -buildid=. The version is stamped as constant.Version=<CORE_VERSION>.
# The go toolchain is the one shipped inside the golang:1.26 docker image
# (GOTOOLCHAIN=local — no toolchain download).
#
# Host requirements: docker, git, file(1), sha256sum and the Android NDK
# (auto-discovered under ~/Android/ndk or $ANDROID_HOME/ndk, or set NDK_HOME).
#
# mihomo is GPL-3.0; the patched core's complete corresponding source is
# this repository (core-patch/ + this script).
#
# Usage: [NDK_HOME=/path/to/ndk] ./core-build/build-core.sh
# Output: core-build/dist/libmihomo-<abi>.so + SHA256SUMS
set -euo pipefail

UPSTREAM_REPO="https://github.com/MetaCubeX/mihomo.git"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
# Shared default for local and manually dispatched candidate builds.
CANDIDATE="$(<"$SCRIPT_DIR/candidate-version.txt")"
UPSTREAM_VERSION="${UPSTREAM_VERSION:-${CANDIDATE%-mihomet.*}}"
if [ "$UPSTREAM_VERSION" != "${CANDIDATE%-mihomet.*}" ]; then CANDIDATE="$UPSTREAM_VERSION-mihomet.1"; fi
CORE_VERSION="${CORE_VERSION:-$CANDIDATE}"
GO_IMAGE="${GO_IMAGE:-golang:1.26.12@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f}"
RELEASE_TAG="${CORE_RELEASE_TAG:-core-$CORE_VERSION}"
ANDROID_API="${ANDROID_API:-26}"
NDK_HOST_TAG="linux-x86_64"

PATCH_FILE="$REPO_ROOT/core-patch/mihomo-android-nonroot.patch"
OUT_DIR="$SCRIPT_DIR/dist"
WORK_DIR="$(mktemp -d /tmp/mihomet-core-build.XXXXXX)"
cleanup() { rm -rf "$WORK_DIR"; }
trap cleanup EXIT

log() { printf '\n[mihomet-core] %s\n' "$*"; }
die() { printf '[mihomet-core] ERROR: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker is required"
command -v git    >/dev/null 2>&1 || die "git is required"
command -v file   >/dev/null 2>&1 || die "file(1) is required (ELF sanity checks)"
[ -f "$PATCH_FILE" ] || die "patch not found: $PATCH_FILE"
docker info >/dev/null 2>&1 || die "docker daemon is not reachable"

# Locate the Android NDK (needed for cgo linking of all android targets).
# CI: nttld/setup-ndk exports ANDROID_NDK_HOME; locally: ~/Android/ndk or NDK_HOME.
NDK_HOME="${NDK_HOME:-${ANDROID_NDK_HOME:-}}"
if [ -z "$NDK_HOME" ]; then
  for d in "$HOME"/Android/ndk/android-ndk-* "${ANDROID_HOME:-/nonexistent}"/ndk/*; do
    [ -d "$d" ] && NDK_HOME="$d"
  done
fi
[ -n "$NDK_HOME" ] || die "Android NDK not found — install it under ~/Android/ndk or set NDK_HOME"
NDK_TOOLCHAIN="/ndk/toolchains/llvm/prebuilt/$NDK_HOST_TAG"
[ -x "$NDK_HOME/toolchains/llvm/prebuilt/$NDK_HOST_TAG/bin/clang" ] \
  || die "invalid NDK layout: $NDK_HOME/toolchains/llvm/prebuilt/$NDK_HOST_TAG"
[[ "$UPSTREAM_VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "upstream must be a stable vX.Y.Z tag"
[[ "$CORE_VERSION" =~ ^${UPSTREAM_VERSION//./\\.}-mihomet\.[1-9][0-9]*$ ]] || die "invalid core version: $CORE_VERSION"
[ "$RELEASE_TAG" = "core-$CORE_VERSION" ] || die "release tag and binary version disagree"
[ "$ANDROID_API" = "26" ] || die "Android API must stay 26 (Mihomet minSdk)"
log "Using NDK: $NDK_HOME (API $ANDROID_API)"

log "Cloning mihomo $UPSTREAM_VERSION into $WORK_DIR/mihomo"
git clone --depth 1 --branch "$UPSTREAM_VERSION" "$UPSTREAM_REPO" "$WORK_DIR/mihomo" \
  || die "failed to clone $UPSTREAM_REPO ($UPSTREAM_VERSION)"

UPSTREAM_SHA="$(git -C "$WORK_DIR/mihomo" rev-parse HEAD)"
if [ "$UPSTREAM_VERSION" = v1.19.35 ]; then
  [ "$UPSTREAM_SHA" = af0c8cd6fe314e01cad8bb6bfbe3df717262a1a0 ] || die "v1.19.35 tag moved"
fi
if [ -n "${UPSTREAM_COMMIT:-}" ] && [ "$UPSTREAM_SHA" != "$UPSTREAM_COMMIT" ]; then
  die "upstream tag moved after resolution: expected $UPSTREAM_COMMIT, got $UPSTREAM_SHA"
fi

# Deterministic build time: the upstream commit date of the built tag.
BUILDTIME="$(git -C "$WORK_DIR/mihomo" log -1 --format=%cI)"

log "Verifying patch applies to $UPSTREAM_VERSION"
git -C "$WORK_DIR/mihomo" apply --check "$PATCH_FILE" \
  || die "patch does not apply cleanly to $UPSTREAM_VERSION — aborting"
git -C "$WORK_DIR/mihomo" apply "$PATCH_FILE"
log "Patch applied: $(git -C "$WORK_DIR/mihomo" diff --stat | tail -1)"

mkdir -p "$OUT_DIR" "$WORK_DIR/out"
rm -f "$OUT_DIR/manifest.json.sig"

# abi name -> goarch [goarm] [ndk-clang-target]; matches the Android ABIs and
# the app's jniLibs layout (arm64-v8a / armeabi-v7a / x86_64).
build_abi() {
  local abi="$1"
  local goarch="$2"
  local goarm="${3:-}"
  local cc_target="$4"
  local out="$OUT_DIR/libmihomo-$abi.so"
  local goarm_env=()
  [ -n "$goarm" ] && goarm_env=(-e "GOARM=$goarm")
  log "Building $abi (GOARCH=$goarch${goarm:+ GOARM=$goarm}) with $cc_target -> $out"
  docker run --rm --init --cpus=2 --memory=2688m --memory-swap=2688m \
    -v "$WORK_DIR:/work" \
    -v "$NDK_HOME:/ndk:ro" \
    -v mihomet-core-gomodcache:/gomodcache \
    -v mihomet-core-gocache:/gocache \
    -e GOMODCACHE=/gomodcache \
    -e GOCACHE=/gocache \
    -e GOTOOLCHAIN=local \
    -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
    -e CGO_ENABLED=1 \
    -e GOOS=android \
    -e GOARCH="$goarch" \
    "${goarm_env[@]}" \
    -e CC="$NDK_TOOLCHAIN/bin/$cc_target" \
    -e HOME=/tmp \
    -w /work/mihomo \
    "$GO_IMAGE" \
    go build -mod=readonly -p 2 -tags with_gvisor -trimpath -buildvcs=false \
      -ldflags "-X \"github.com/metacubex/mihomo/constant.Version=$CORE_VERSION\" \
        -X \"github.com/metacubex/mihomo/constant.BuildTime=$BUILDTIME\" \
        -w -s -buildid=" \
      -o "/work/out/libmihomo-$abi.so" .
  # Docker owns its output as root. Copying creates a runner-owned artifact;
  # chmod on a moved root-owned file fails on GitHub-hosted runners.
  install -m 0755 "$WORK_DIR/out/libmihomo-$abi.so" "$out"
}

build_abi "arm64-v8a"   "arm64" ""  "aarch64-linux-android$ANDROID_API-clang"
build_abi "armeabi-v7a" "arm"   "7" "armv7a-linux-androideabi$ANDROID_API-clang"
build_abi "x86_64"      "amd64" ""  "x86_64-linux-android$ANDROID_API-clang"

log "Sanity checks (ELF headers, version stamp)"
for abi in arm64-v8a armeabi-v7a x86_64; do
  out="$OUT_DIR/libmihomo-$abi.so"
  [ -s "$out" ] || die "missing artifact: $out"
  file "$out" | sed 's/^/[mihomet-core]   /'
  grep -aq "$CORE_VERSION" "$out" || die "version string $CORE_VERSION not found in $out"
done

log "SHA256"
cd "$OUT_DIR"
sha256sum libmihomo-arm64-v8a.so libmihomo-armeabi-v7a.so libmihomo-x86_64.so | tee SHA256SUMS
ls -l libmihomo-*.so | sed 's/^/[mihomet-core]   /'

# --- Signed update manifest (consumed by the app's CoreUpdateVerifier) ---
# The in-app updater refuses any release without a validly signed manifest.json,
# so this is a mandatory release artifact, not an optional extra.
# Set CORE_MANIFEST_KEY to the RSA private key PEM (repo-external secret, e.g.
# /secure/path/core-update-priv.pem matching the app's CORE_UPDATE_PUBLIC_KEY_B64)
# to also produce manifest.json.sig; the manifest itself is always generated.
MIN_APP_VERSION="${CORE_MIN_APP_VERSION:-$(python3 "$SCRIPT_DIR/client_release.py" min-app-version)}"
python3 - "$RELEASE_TAG" "$MIN_APP_VERSION" "$UPSTREAM_VERSION" "$UPSTREAM_SHA" "$PATCH_FILE" "$REPO_ROOT" > manifest.json <<'PYEOF'
import json, sys, hashlib, pathlib, subprocess
version, min_app, upstream_tag, upstream_sha, patch_file, repository = sys.argv[1:]
source = {"upstreamTag": upstream_tag, "upstreamCommit": upstream_sha,
          "patchSha256": hashlib.sha256(pathlib.Path(patch_file).read_bytes()).hexdigest(),
          "buildCommit": subprocess.check_output(["git", "-C", repository, "rev-parse", "HEAD"], text=True).strip(),
          "androidApi": 26}
artifacts = {}
for abi in ("arm64-v8a", "armeabi-v7a", "x86_64"):
    f = f"libmihomo-{abi}.so"
    data = open(f, "rb").read()
    artifacts[abi] = {"file": f, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
print(json.dumps({"schema": 1, "version": version, "minAppVersion": min_app,
                  "artifacts": artifacts, "source": source}, indent=2))
PYEOF
if [ -n "${CORE_MANIFEST_KEY:-}" ]; then
  [ -f "$CORE_MANIFEST_KEY" ] || die "CORE_MANIFEST_KEY set but file not found: $CORE_MANIFEST_KEY"
  python3 "$SCRIPT_DIR/sign_manifest.py" "$CORE_MANIFEST_KEY" manifest.json manifest.json.sig \
    || die "manifest signing failed; for an encrypted key set CORE_MANIFEST_KEY_PASSWORD"
  log "Manifest signed"
else
  log "WARNING: CORE_MANIFEST_KEY not set — manifest.json is UNSIGNED. Sign it with"
  log "         the mihomet app repo script scripts/sign-core-manifest.sh before release!"
fi
python3 "$SCRIPT_DIR/upstream.py" verify "$OUT_DIR" "$RELEASE_TAG"
cat manifest.json | sed 's/^/[mihomet-core]   /'

log "Done. Artifacts in $OUT_DIR (upload these to the GitHub release $CORE_VERSION:"
log "  libmihomo-<abi>.so, SHA256SUMS, manifest.json, manifest.json.sig)"
