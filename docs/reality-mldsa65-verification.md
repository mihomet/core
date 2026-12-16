# REALITY ML-DSA-65 candidate verification

Date: 2026-12-11. Status: local candidate verified; release and application
integration remain gated.

Patch SHA-256:
`8ceaebb810ebf6579de08ecf9e9f30046b0330f0d517599fe618c0158d455c26`

Mihomo: `v1.19.34` / `0455d0d28c4526937380505153e65a843d8612e8`.
Xray reference: `v26.10.31` / `a4a3dff5b20c2faae567b742c172c7b95e75c083`.
The canonical patch's diff body equals the tested Mihomo working diff and
applies to a clean export of the pinned commit.

## Checks

| Check | Result | Scope |
| --- | --- | --- |
| Production Go 1.26 focused packages | Pass | TLS verifier, outbound constructors, adapter YAML and built-in URI/JSON conversion |
| Complete ordinary Go suite | Pass | 61 tested packages, 6,219 reported test/subtest passes |
| Complete `with_gvisor` Go suite | Pass | 61 tested packages, 6,219 reported test/subtest passes |
| Independent Xray REALITY server fixture | Pass | 11 loopback cases; separate Mihomo/Go 1.26 and Xray/Go 1.27 modules and processes |
| Android API 26 cross-build | Pass | arm64-v8a, armeabi-v7a, x86_64; architecture, Android ELF note, size and hash checked |
| Existing release/trust Python tests | Pass | 80 tests of resolution, manifests, artifacts and smoke orchestration |
| Local Antigravity bridge tests | Pass | 9 tests; requested and actual Orchestrator (Neon) model identity checked |
| Shell syntax, Go format, workflow YAML | Pass | Changed scripts/Go files and build workflow |

Each complete Go suite reports 125 packages with no test files and no skipped
tests. Final runs reuse Go's valid result cache for 59 tested packages; changed
converter/provider tests were rerun. Earlier complete passes executed the large
listener/inbound suite, including actual V2Ray Mekya, mKCP and TLSMirror
interoperability. Earlier short-timeout failures are retained as failed
attempts, not rewritten as passing checks. CI now allows twenty minutes per
package, bounds nested Go compiler parallelism, and shares the pinned V2Ray
reference binary between the two suites.

Go/Docker tasks were sequential with two CPUs, Go `-p 2`,
`GOMEMLIMIT=2GiB` and Docker memory 3 GiB. Android artifacts used NDK r30-beta3
(16138531); CI's existing NDK choice is unchanged. The retired phone smoke
harness and ADB were not used.

## Reproduced regressions

Neon's reviewed findings were checked against the full source. Mandatory
verification now reaches actual verifier, URI/YAML constructors and XHTTP
settings. Tests reject unsupported WebSocket verification and preserve
legacy no-key behavior. Live negatives must fail during handshake with the
expected cause and matching server outcome; application EOF cannot pass.

Two additional converter regressions were reproduced with failing tests before
fixing them: empty optional VMess fields were unnecessarily rejected, while an
explicit unsupported REALITY selector was discarded; malformed XHTTP
verification values or missing REALITY settings could lose required security.
Empty optional values now work, and nonempty/malformed required settings fail.

## Unsigned scratch artifacts

These hashes identify build evidence, not published update artifacts. The
manifest is unsigned and its buildCommit is `scratch-only-not-releasable`.
It must not be promoted to a release or application pin.

| ABI | Bytes | SHA-256 |
| --- | ---: | --- |
| arm64-v8a | 63896920 | `2cc766a3fec8bd52522417e506bb1e9efa700099a04446efc15196bdaf9b3243` |
| armeabi-v7a | 59417752 | `c8c91ec9377de0419f146b7f6da15f4f21a693ebd78ec71462d02820ba68fad9` |
| x86_64 | 68695768 | `8bc5b2d325c3bae5e74f62a7d1185efa46565d33f57726d08e9fe6c9451054be` |

## Remaining gates

- Run the existing stable/regression client smoke matrix on Android API 26/35.
- Establish capability/version handling for bundled and root-updated cores
  before converter/provider inputs can emit required verification.
- Validate relevant physical non-root VPN and root/TProxy paths using bounded,
  safe checks; cross-compilation and host loopback tests do not prove them.
- Review the candidate, publish signed versioned artifacts, verify their hashes
  and update the application's pin in a separate change.

The server fixture exercises Xray's actual REALITY transport implementation,
not a complete VLESS application protocol or every Android ABI at runtime.
[The balancer design](least-load-compatibility-plan.md) remains a separate,
unimplemented stage; no tier-name heuristic or subscription-specific data was
introduced. Application pins, APKs and public releases are unchanged.
