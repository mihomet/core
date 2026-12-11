# Mihomet core: Xray runtime compatibility plan

## Goal

Add only Xray capabilities that Mihomet users need and that cannot be represented safely by the current Mihomo runtime. Keep the downstream patch small, preserve upstream defaults, and reject unsupported security settings instead of silently dropping them.

## Work sequence

1. **Inventory and compatibility matrix** — compare Mihomo and Xray configuration/runtime behavior by transport and security mode; record exact version/tag sources, fields, wire semantics, app converter impact, and Android constraints. Classify each item as already supported, converter-only, runtime gap, or intentionally unsupported.
2. **REALITY ML-DSA-65 verification** — implement Xray-compatible `mldsa65Verify` verification only when explicitly configured. Validate key encoding and size during config parsing; require the REALITY X25519 public key; bind verification to the existing REALITY HMAC plus exact ClientHello/ServerHello transcript; reject missing, malformed, or invalid extensions without falling back to an unauthenticated proxy connection. Cover legacy configs with no ML-DSA key.
3. **Patch and regression validation** — apply the patch to a clean, pinned Mihomo checkout; run focused Go tests and the complete upstream test/build required by CI. Test the production Go 1.26 toolchain and Android API 26 cross-build for arm64-v8a, armeabi-v7a, and x86_64. Preserve the existing signed-manifest and Android client smoke gates.
4. **App integration gate** — expose the field through converter/provider inputs only after a core capability/version contract exists. Until the shipped and root-updated core both enforce the field, conversion must reject it with a localized, actionable warning; never emit YAML that the runtime ignores.
5. **Balancer follow-up** — separately specify Xray least-load and `costs` semantics, including measurement window, health/fallback behavior, weights, and tie-breaking. Implement only after a faithful mapping is possible; do not treat Mihomo `url-test` as equivalent.
6. **Release and rollout** — after review and all test gates, publish a signed core release, verify manifest and ABI hashes, then update the app pin in a separate reviewed change and test both VPN and root/TProxy paths. No release or pin change is part of the current implementation step.

## Current checkpoint

- First candidate: REALITY ML-DSA-65 server verification, based on Xray `v26.10.31` and Mihomo `v1.19.34` source.
- The verifier follows Xray's transcript construction and first-certificate-extension behavior. The ordinary REALITY HMAC remains mandatory; a configured ML-DSA key also makes its signature mandatory for the outer connection to be accepted.
- Safety bug closed: a configured ML-DSA key with no REALITY `public-key` used to be silently ignored. The parser now rejects this combination.
- The pinned Go 1.26 toolchain does not provide `crypto/mldsa`; the patch uses Cloudflare CIRCL ML-DSA-65 (`v1.6.3`) instead, which requires Go 1.22.0. The repository's production build already uses Go 1.26.
- Positive and negative verifier/parser tests are included in the patch. Focused tests passed under local Go 1.27 and in the official `golang:1.26` container. The patch cleanly applies to upstream commit `0455d0d28c4526937380505153e65a843d8612e8`.
- Full Android API 26 build completed for arm64-v8a, armeabi-v7a, and x86_64 using the pinned Go 1.26 Docker image and NDK r30. ELF/API checks and manifest/SHA-256 generation passed in a scratch copy. The manifest is deliberately unsigned; no artifact was released or installed.
- Cross-implementation signature checks passed both ways: Go `crypto/mldsa` signatures verify with CIRCL, and CIRCL signatures verify with Go `crypto/mldsa`.
- Still outstanding before release: the full upstream suite, a live Xray-to-Mihomo REALITY handshake fixture, app capability gating, Android client smoke matrix (API 26/35), independent review, and signing.
