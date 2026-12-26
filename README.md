# mihomet core

Mihomet maintains a downstream fork of [mihomo](https://github.com/MetaCubeX/mihomo)
for the [Android client](https://github.com/mihomet/mihomet). The build applies
one versioned patch to a pinned upstream checkout. See the [compatibility
plan](docs/xray-runtime-compatibility-plan.md) for the local feature set and
which revisions have been tested.

## Why this exists

Stock mihomo Android binaries fail to start their TUN listener without root:
the sing-tun Android integration reads `/data/system/packages.xml`, which is
unreadable to non-root apps ("Start TUN listening error: build android rules:
read packages list: ... permission denied"). Mihomet uses
`VpnService.Builder` to select which apps enter the VPN. When the package
list is unreadable and both `include-package` and `exclude-package` are
empty, the fork can start TUN without the package rules. Explicit package
filters retain the upstream behavior.

The patch also starts the controller only after the initial configuration has
been applied, including its proxy map, listeners and providers. Older Mihomet
clients use a successful `/version` response as readiness; upstream starts the
controller earlier, so it can return 200 while `DIRECT` or a selector still
returns 404. No startup sleep or controller endpoint is added. Slow provider
initialization can therefore delay initial controller availability; logs remain
available through the core process output. API-driven config reloads retain
the upstream execution path.

Within the tunnel, [UID rules](docs/android-uid-routing.md) can route apps to
different exits. The fork also supports native `least-load` with finite
[Xray observatories](docs/xray-observer-compatibility.md). [Scoped subjects](docs/core-scoped-subjects.md)
keep costs and selectors tied to original outbound tags when the client
renames servers for display. Clients should check [executable capabilities](docs/core-capabilities.md)
before using these features.

A static `type: dns` proxy can opt into [non-IP query handling](docs/core-capabilities.md#dns-non-ip-queries)
with `xray-non-ip-query: empty`, `reject` or `drop`. Omit the field to keep
Mihomo's configured resolver for all query types. A and AAAA still use that
resolver in every mode.

The candidate patch also adds optional Xray-compatible REALITY ML-DSA-65 server
verification through `reality-opts.mldsa65-verify`. When configured, the
signature in the first certificate extension is checked against the authenticated
ClientHello/ServerHello transcript. A missing or invalid signature cannot mark
the connection as authenticated, and the option requires the existing X25519
`public-key`. Omitting the option preserves current behavior. For profiles that require
verification, check support on the exact bundled or root-updated executable
that will run them.

The core's own URI converter also preserves `pqv` and XHTTP download
`realitySettings.mldsa65Verify`. Invalid XHTTP `extra` JSON, malformed
verification types, missing REALITY keys and inconsistent download security
are rejected. Download settings accept Xray's `password`
public-key alias and preserve `serverName` and `fingerprint`. Extended VMess
JSON carrying REALITY verification is rejected: use a REALITY URI or native
YAML instead; empty optional fields preserve legacy compatibility. WebSocket with a required ML-DSA key is rejected because that
transport's TLS path cannot enforce REALITY. Existing configurations without
an ML-DSA key retain their current behavior; with a key, the parser enables the
hybrid ClientHello share required by modern Xray automatically.

Patch idea credited to [Tropa](https://github.com/nvsbunny/tropa)
(`tools/mihomo-android-nonroot.patch` @ v0.2.5), adapted for mihomo v1.19.33 (the TUN change). Controller startup ordering is a Mihomet fix.

## Layout

- `core-patch/mihomo-android-nonroot.patch` — downstream source changes and Go regression tests (GPL-3.0)
- `core-build/reality-interop/` and `test-reality-interop.sh` — loopback handshake tests with independently built Mihomo/Go 1.26 and Xray/Go 1.27 processes
- `docs/xray-runtime-compatibility-plan.md` — compatibility roadmap and current verification checkpoint
- `docs/least-load-compatibility-plan.md` — balancer semantics, measurements and lifecycle tests
- `core-build/build-core.sh` — reproducible build: clones mihomo at the pinned
  tag, applies the patch, cross-compiles for arm64-v8a / armeabi-v7a / x86_64
  via the Android NDK (targeting android-26 — Mihomet's minSdk), prints sha256

## Reproduce

```sh
# Defaults: upstream v1.19.36, core-v1.19.36-mihomet.1, Android API 26.
ANDROID_NDK_HOME=/path/to/ndk ./core-build/build-core.sh
# artifacts + SHA256SUMS in core-build/dist/
```

The default stamp names a local candidate. The published `.1` build for
this upstream tag predates these fork changes. A build becomes eligible for
updates only after the client checks and manifest signature described below.

The model, observer, runtime and REALITY runners use the current patch.
`test-core-capabilities.sh` and `test-xray-observer.sh` reproduce the two- and
three-capability contracts on 1.19.34. Run them from a Git clone containing
`82de8e3` and `4c0cb30`. They verify the complete historical patch and its
accepted prefix. For the current six-ID Linux registry and a loopback DNS
test, run `python3 core-build/check-dns-non-ip.py /path/to/mihomo`.
Pass `--legacy /path/to/pre-policy-core --xray /path/to/xray` to compare
with the five-ID parent and the independent Xray reference (`a4a3dff5`).

Requires Docker (golang:1.26) and the Android NDK. The GitHub Actions
workflow builds the same artifacts on tag push (`core-*`). The ML-DSA patch
uses Cloudflare CIRCL v1.6.3 (pinned through the upstream patch's `go.mod` and
`go.sum`) and raises the module's Go directive to 1.22.0; the production build
image remains Go 1.26.

## REALITY interoperability check

Use Git checkouts containing Mihomo commit
`d3dadabf36a8bc9b957f3b023e2b41d47cc17cd0` (v1.19.36) and Xray commit
`a4a3dff5b20c2faae567b742c172c7b95e75c083` (v26.10.31):

```sh
./core-build/test-reality-interop.sh /path/to/mihomo /path/to/Xray-core
# Optional: use an already installed Go 1.27 for the reference server.
REALITY_SERVER_GO=/path/to/go1.27/bin/go \
  ./core-build/test-reality-interop.sh /path/to/mihomo /path/to/Xray-core
```

The runner exports clean copies of those commits, applies this repository's
patch and builds a client with `golang:1.26` in Mihomo's module. The reference
server test builds separately in Xray's module using Go 1.27 (or
`golang:1.27`). Each keeps its own dependency graph and `-mod=readonly`;
production Mihomo does not acquire Xray's newer dependencies. Checkouts and
user files are not modified. A resolved `MIHOMO_COMMIT` can select another
full upstream commit for CI patch checks; the Xray reference stays pinned.

All network traffic is loopback after build dependencies have been obtained.
Each subprocess and socket has a deadline. Positive cases require
bidirectional authenticated application bytes. Negative cases require failure
at the handshake stage with the expected cause and a matching server outcome;
an unrelated parse, dial, timeout or application EOF cannot pass them. Cases
include legacy clients, wrong/missing ML-DSA signatures, modern hybrid-share
selection, ordinary trusted TLS and server-side fallback with a wrong short ID.
The script never uses ADB or a physical device.

The Build core workflow requires the upstream Go suites (ordinary and
`with_gvisor`) and this handshake fixture before Android artifact builds.
The existing signed-manifest and four Android emulator gates remain required.
This transport test does not replace Android VPN or root/TProxy validation.
The [candidate verification record](docs/reality-mldsa65-verification.md) lists
the tested patch, cache scope, Android build evidence and remaining gates.

## License

mihomo is GPL-3.0; this patch is GPL-3.0. The complete corresponding source
for any released binary is this repository (patch) plus the upstream mihomo
source at the pinned tag.

## Automatic stable upstream updates

The Build core workflow checks MetaCubeX/mihomo's latest **stable release** every
six hours. For a new version it resolves the immutable upstream commit, applies
the existing patch with `git apply --check`, and builds all three Android ABIs at
API 26. A patch conflict fails the run; the workflow never edits or weakens the
patch to force it through.

The production build uses NDK r29 and the pinned Go 1.26.12 image, matching the
qualified local toolchain. Before publication it checks exact binary hashes,
sizes, Android ELF architecture, Android API 26, the Android linker, and PT_LOAD
alignment (16 KiB for ARM64/x86_64 and 4 KiB for ARMv7). SHA256SUMS must match all
three binaries. The publisher also binds the signed source fields to the
resolved upstream, publishing commit and current canonical patch. The workflow
builds two isolated Mihomet clients from the fixed `mihomet/mihomet` repository:

- **Current stable:** `/releases/latest` must identify a non-draft, non-prerelease
  `vX.Y.Z` release. As in the app's `release.yml`, its tag must be annotated and
  GitHub must report a verified signature. The resolver also checks the exact tag
  object/name and requires a direct commit target. Lightweight, malformed,
  nested, unsigned or unverified tags fail closed; there is no branch fallback.
- **Regression baseline:** reviewed Mihomet `1.3.10-beta1` at immutable commit
  `49334e43cbf448f7686949c3930b82a7298f8989`, pinned by `REGRESSION_CLIENT` in
  `core-build/client_release.py`, remains mandatory with its converter and
  core-compatibility regression suites. The older stable 1.3.9 tag does not replace
  this coverage. Updating this pin requires a reviewed source change, not a
  dispatch-supplied ref. Regression must trust the active manifest key; this pin
  contains the new public key used by the key rotation.

Resolution happens once. Both checkouts use full commit SHAs, never moving tags
or branches, and verify `HEAD` and `versionName` before injection. The candidate
binaries are injected only into these checkouts. Geo databases and their upstream
SHA-256 files are fetched through the GitHub release API with bounded retries;
both databases must verify before Gradle starts.
Each client runs its instrumented integration suites on Android API 26 and 35
(x86_64): **all four matrix jobs must succeed**. The runner selects only an
emulator, checks the actual API/ABI, and verifies that the APK embeds the exact
candidate core hash and size. It parses raw per-test start/completion statuses,
requires the final instrumentation success code and a matching nonzero summary,
and rejects crashes, incomplete/duplicate events and test failures.

From stable client 1.4.0, run the nine standalone core/config suites (18
required passes per API), with the candidate SHA-256 and the new core lane.
These include both converter and compatibility suites, admission, ownership,
profile and root-shell initialization. The client CI separately provisions
VPN consent, helper APKs and isolated devices for tunnel and UI tests.
Those tests do not count as candidate evidence. Older stable clients and
the pinned regression client retain full discovery.

Mandatory successful suites on each API are `ConfigGeneratorOnDeviceSmokeTest`
(at least 3 tests), `CoreProbeInstrumentedTest` (2), and
`XrayCoreValidationInstrumentedTest` (1). The regression client additionally
requires `ConverterCoreValidationInstrumentedTest` (1) and
`CoreCompatibilityInstrumentedTest` (4), its full **58-test run** and at least
**57 successful tests** (one optional wire-test assumption skip is expected).
The regression client waits for the initial proxy map before using group APIs:
`/version` can already respond while groups are absent, yielding transient 404s.
The same bounded readiness check is used for update candidates and root startup;
missing or incompatible selectors still fail the compatibility check.
Cancellation closes both the listening socket and an accepted loopback socket,
including the accept/cancel race, so a slow local peer cannot hold the client
probe open beyond its cancellation deadline.

The four compatibility tests cover the actual core API plus loopback, rejection
of a wrong version, rejection of missing config, and current-session restart safety.
The compatibility suite is mandatory only for the regression client; stable keeps
its existing suite requirements. Optional opt-in wire tests can be skipped; a
skipped mandatory test cannot pass the gate. The converter suite itself checks all 36
panel/WireGuard/AWG/native fixtures as both converted and runtime configurations.
These tests do not certify physical ARM devices, root/TProxy hardware, all
protocol wire paths, or VPN/TUN traffic on a physical device.

The manifest-key rotation requires Mihomet **1.3.10-beta1** or newer with the
new public key. `MIN_APP_VERSION` in `core-build/client_release.py` is the single
minimum-version policy. `build-core.sh` reads that default through the
`min-app-version` command; `CORE_MIN_APP_VERSION` can override generation, but
`record`, smoke preparation/runner, evidence attachment and publication reject
any value different from the policy. General unsigned artifact verification
remains available independently of publication policy.

Before smoke preparation, `record` adds `source.coreUpdateTrust` to the candidate:
`publicKeySha256` is the SHA-256 of the active release public key's DER SPKI, and
`runtimeOnlyClients` is normally empty. Its only exception is `stable` with the
historical key fingerprint
`7fe2440999bbd08b90f5d4e2bd90dc1c2090a5124c4f980d8fd2c28cb2d9a8a1`,
strictly for `mihomet/mihomet` version `1.3.9`, tag `v1.3.9`, commit
`d83b8e771e80c032a7e91430af0aeacb38f0c399` and annotated tag object
`5b9aefde515a737ad1ca1e6ff384a80c919b211f`. The full identity must match. Smoke
preparation still checks the real checkout, version and decoded client key before
changing any pins or binaries; it never rewrites the client's key. Regression and
all other stable identities must use the active key. Missing or altered trust
metadata, a wrong minimum/version, or any other identity/key mismatch fails closed.

This exception certifies **runtime compatibility only**, using candidate binaries
bundled in the isolated smoke APK. The shipped stable v1.3.9 APK is **not
install-compatible** with the new manifest signature: users must first install a
new APK that trusts the new key. Existing APK pins and old releases are unchanged.
The trust metadata is included before the candidate digest is computed and is
covered by the final manifest signature; it does not enable a runtime signature
bypass or an old-key fallback.

Only after all four device jobs succeed does the publish job load
`CORE_MANIFEST_KEY`, sign the final manifest and verify it against the active
`core-build/core-update-public-key.pem`. Encrypted PEM keys use the optional
`CORE_MANIFEST_KEY_PASSWORD` secret. A missing password, missing key, or mismatched
signing key fails publication with a diagnostic that reveals neither key material
nor the password. The secret accepts multiline RSA PEM, a single Base64 wrapper,
or PEM with literal backslash-n separators. Normalized material is piped directly
to OpenSSL. Publication and app runtime signature verification remain mandatory.
The candidate manifest records the upstream commit, build commit, patch SHA-256,
Android API and both exact client identities under `source.testClients` (version,
commit, fixed repository, and stable tag/object SHA). Each Android job uploads
`core-smoke.log` and `core-smoke.json`, with the client identity, API/ABI,
per-suite pass/skip counts, APK hashes, log hash, and candidate-manifest hash.
Before loading the signing key, the publish job requires all four reports and
logs, reparses every log and checks these bindings against the candidate. Missing,
stale, relabelled or inconsistent evidence fails publication. It attaches the
four reports under `compatibility.android` **before** signing, so the manifest
signature also covers the recorded compatibility evidence. `candidateManifestSha256`
uses canonical JSON (sorted keys, compact separators), excluding only the top-level
`compatibility` field, so publication can recompute the candidate binding from the
signed manifest without retaining a separate pre-attachment file.

`core-build/compatibility.py` shares the matrix, suite policy and report validation
between the runner, `attach` and `publish.py`. A direct `publish.py` invocation also
rejects signed manifests without all four consistent reports, before any GitHub
mutation. It checks totals against suite counts, mandatory passes, candidate/client
identities, hash formats, and identical APK hashes across APIs for each client.
Local publication needs the verified signed manifest and binaries, not raw device
logs; raw-log verification remains mandatory in the workflow's pre-signing `attach`.
Releases include all `.so` files, `SHA256SUMS`, `manifest.json` and
`manifest.json.sig`. The manifest version equals the `core-vX.Y.Z-mihomet.N` tag;
the executable's version omits only the leading `core-`, as expected by Mihomet.

The workflow creates an annotated source tag and a release. Its publisher refuses
to replace an existing or incomplete release; this is publisher policy, not a
GitHub-enforced immutability lock. A scheduled check never rolls back to an older
upstream version. The app's production `mihomo-core.properties`
pin is unchanged: users obtain a published candidate through the existing signed
core-update flow; bundling it in an APK remains a separate verified version bump.

Dispatch Build core with `upstream_tag=v1.19.36`, `core_revision=1` and
`publish=false` for a dry run of `core-v1.19.36-mihomet.1`. An empty revision
uses [the local candidate version](core-build/candidate-version.txt) when the
upstream matches, or revision 1 for another upstream. Scheduled checks only
request revision 1 of a new upstream. A dry run may rebuild an existing version.
To publish, use the same inputs and commit with `publish=true` or push the
matching `core-vX.Y.Z-mihomet.N` tag. The workflow rebuilds and retests the
candidate before signing. Schedule activation requires this workflow
to be present on the default branch. No signing key is available to pull-request
or build/smoke jobs.

Local release-planning and trust-boundary tests:

```sh
python3 -m unittest discover -s core-build -p 'test_*.py' -v
bash -n core-build/build-core.sh
```

Read-only live client-resolution check (no build, signing or publication):

```sh
python3 core-build/client_release.py resolve
```

The Android gate deliberately fails if a future client removes or renames a
mandatory suite; review and update the suite policy rather than silently reducing
coverage. A future stable release is picked up automatically on the next core
candidate build; an unchanged already-published core is not rebuilt by the
scheduled no-op check.
