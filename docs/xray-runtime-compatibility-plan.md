# Mihomet core: Xray runtime compatibility plan

## Goal

Add only Xray capabilities that Mihomet users need and that cannot be represented safely by the current Mihomo runtime. Keep the downstream patch small, preserve upstream defaults, and reject unsupported security settings instead of silently dropping them.

## Local integration status (23 December 2026)

The fork uses a single patch against Mihomo `v1.19.35` (`af0c8cd6`). The
Xray reference is `v26.10.31` (`a4a3dff5`). The feature set below describes
local source. A released client may still carry an earlier core.

| Area | Implemented behavior | Boundary |
| --- | --- | --- |
| [REALITY](reality-mldsa65-verification.md) | Optional ML-DSA-65 verification and key validation, including XHTTP download | WebSocket with mandatory verification is rejected. |
| [Balancer](least-load-compatibility-plan.md) | Native `least-load` with ordered costs, baselines, fallback and [finite basic/burst measurements](xray-observer-compatibility.md) | Public direct connectivity probes still require a qualified routing hook. |
| [Scoped subjects](core-scoped-subjects.md) | Original tags determine membership and costs. Actual adapters carry traffic. | One original subject maps to one runtime leaf per scope. |
| [Android UID rules](android-uid-routing.md) | Socket owner lookup and UDP route separation by destination | The OS can deny owner lookup. A shared UID cannot distinguish its packages. |
| [DNS non-IP queries](core-capabilities.md#dns-non-ip-queries) | Per static DNS proxy: empty NOERROR, REFUSED or silent drop on TCP and UDP | No change to A/AAAA resolution. No `skip`, custom Xray DNS rules, `blockTypes` or rewrite. |
| [Network changes](dns-cache-flush.md) | Isolate cached DNS answers and in-flight lookups. Closing tracked UDP connections retires senders before the controller acknowledges deletion. | Ordinary DNS flushes preserve FakeIP mappings and existing connections. |

Use the [capability contract](core-capabilities.md) of the executable that
will run the profile. The client integration derives requirements after
runtime overrides and checks the selected image before launch. Old binaries
can ignore required YAML fields. A version string or a successful config
parse alone cannot establish support.

The 1.19.35 port keeps the upstream return values of `UpdateRules` and
`UpdateProxies`, the Android UID policy and observer retirement on reload.
The network-change request clears named observatory measurements and starts
fresh probes. Late results cannot replace them. See the [controller contract](dns-cache-flush.md).

At core `9be1b2cd` (patch SHA-256
`67eff08bc77444214f804db42b3167ad27d56f3ef3fe4b714e11b7bb5d034aa1`),
both Go 1.26.12 suites ran uncached with 6,689 test and subtest passes in
69 packages each. All 11 independent Xray REALITY cases passed. Android
API 26 cross-builds covered arm64-v8a, armeabi-v7a and x86_64. With client
`6ccdad9c`, x86_64 emulators covered VPN traffic on API 26 and 35 and a
controlled TProxy listener on API 29. The latter did not start the full
privileged service. Results apply to the stated revisions only.

For each release candidate, run the full suites and independent handshake
fixture, build all three Android ABIs, and run the stable and regression
clients on API 26 and 35 against those binaries. Check physical VPN and
root/TProxy behavior separately. Verify the signed manifest and artifact
hashes before changing the client pin.

## Original implementation sequence

1. **Inventory and compatibility matrix** — compare Mihomo and Xray configuration/runtime behavior by transport and security mode; record exact version/tag sources, fields, wire semantics, app converter impact, and Android constraints. Classify each item as already supported, converter-only, runtime gap, or intentionally unsupported.
2. **REALITY ML-DSA-65 verification** — implement Xray-compatible `mldsa65Verify` verification only when explicitly configured. Validate key encoding and size during config parsing; require the REALITY X25519 public key; bind verification to the existing REALITY HMAC plus exact ClientHello/ServerHello transcript; reject missing, malformed, or invalid extensions without falling back to an unauthenticated proxy connection. Cover legacy configs with no ML-DSA key.
3. **Patch and regression validation** — apply the patch to a clean, pinned Mihomo checkout; run focused Go tests and the complete upstream test/build required by CI. Test the production Go 1.26 toolchain and Android API 26 cross-build for arm64-v8a, armeabi-v7a, and x86_64. Preserve the existing signed-manifest and Android client smoke gates.
4. **App integration gate** — expose the field through converter/provider inputs only after a core capability/version contract exists. Until the shipped and root-updated core both enforce the field, conversion must reject it with a localized, actionable warning; never emit YAML that the runtime ignores.
5. **Balancer follow-up** — separately specify Xray least-load and `costs` semantics, including measurement window, health/fallback behavior, weights, and tie-breaking. Implement only after a faithful mapping is possible; do not treat Mihomo `url-test` as equivalent.
6. **Release and rollout** — after review and all test gates, publish a signed core release, verify manifest and ABI hashes, then update the app pin in a separate reviewed change and test both VPN and root/TProxy paths. No release or pin change is part of the current implementation step.

## Historical REALITY checkpoint (11 December 2026)

- First candidate: REALITY ML-DSA-65 server verification, based on Xray `v26.10.31` and Mihomo `v1.19.34` source.
- The verifier follows Xray's transcript construction and first-certificate-extension behavior. The ordinary REALITY HMAC remains mandatory; a configured ML-DSA key also makes its signature mandatory for the outer connection to be accepted. Direct verifier tests cover missing state, absent/tampered extensions, altered transcripts and legacy behavior; synthetic invalid state is not claimed as a demonstrated remote crash.
- Safety bugs closed: a configured ML-DSA key with no REALITY `public-key` is rejected; raw VLESS/VMess/Trojan URI conversion retains `pqv`; WebSocket with a required ML-DSA key is explicitly rejected because its ordinary TLS path bypasses REALITY. YAML and URI tests cover these boundaries.
- XHTTP download conversion preserves `mldsa65Verify`, Xray's `password` alias/priority, `serverName` and `fingerprint`. Invalid extra JSON, malformed verification types and missing REALITY public keys are rejected. Inconsistent security settings cannot silently remove mandatory verification. Unsupported extended VMess JSON carrying required REALITY fields or a REALITY selector is rejected in favor of a REALITY URI or native YAML; empty optional fields retain legacy compatibility.
- Modern Xray requires a hybrid ClientHello share even when its target selects ordinary X25519. Configuring ML-DSA now enables the share automatically; no-key configurations keep their previous defaults. The separate-process fixture covers both target groups and legacy fallback.
- The pinned Go 1.26 toolchain does not provide `crypto/mldsa`; the patch uses Cloudflare CIRCL ML-DSA-65 (`v1.6.3`) instead, which requires Go 1.22.0. The repository's production build already uses Go 1.26.
- Positive and negative verifier/parser tests are included in the patch. Focused tests passed under local Go 1.27 and in the official `golang:1.26` container. The patch cleanly applies to upstream commit `0455d0d28c4526937380505153e65a843d8612e8`.
- The final patch cross-built for Android API 26 on arm64-v8a, armeabi-v7a and x86_64 using production Go 1.26 and NDK r30-beta3 (16138531). All ELF Android notes identify API 26; architecture, size, SHA-256 and patch provenance checks passed. The scratch manifest is deliberately unsigned and marked `scratch-only-not-releasable`; no artifact was released or installed.
- Cross-implementation signature checks passed both ways: Go `crypto/mldsa` signatures verify with CIRCL, and CIRCL signatures verify with Go `crypto/mldsa`.
- `core-build/test-reality-interop.sh` now reproduces live transport interoperability: Mihomo is built in its own module with production Go 1.26; pinned Xray's server fixture is built in its own module with Go 1.27. Dependency graphs stay independent. All eleven loopback cases pass, including bidirectional application bytes, wrong/missing signatures, legacy configs, hybrid-share defaults, a trusted ordinary TLS target and real server-side fallback with a wrong short ID. Negative cases must reject at the handshake stage with the expected cause; a subsequent application EOF is not accepted as evidence.
- Independent static review by Antigravity Orchestrator (Neon), verified App model `MODEL_PLACEHOLDER_M537`, completed twice. Its verified converter and test-assertion findings were reproduced and addressed; hypothetical transport bypasses were checked against all callers. gRPC uses `vmess.StreamTLSConn`, and XHTTP HTTP/3 already rejects unsupported REALITY. These reviews do not certify Android runtime behavior.
- The Build core workflow now requires ordinary/`with_gvisor` upstream Go tests and the independent-process handshake fixture before Android artifact builds. The signed-manifest and four Android emulator gates remain mandatory.
- Complete production Go 1.26 upstream suites pass in ordinary and `with_gvisor` modes: 61 tested packages and 6,219 reported test/subtest passes in each, with no skipped tests (125 packages have no tests). Final runs reuse valid Go cache entries for 59 packages; preceding uncached listener/inbound runs also passed, including all three real V2Ray interop tests. Earlier 180-second/ten-minute attempts timed out while building the reference; CI now retains all tests, caches that reference and caps child compiler concurrency. See [verification evidence](reality-mldsa65-verification.md) for exact scope and patch identity.
- The initial REALITY checkpoint predates the native balancer, capability discovery and Android integration described above.
