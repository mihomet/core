# Core stage 8 qualification (delivery in progress)

Date: 2026-12-12. This report records qualification of the stage 7 core candidate.
It does not claim Android app integration, VPN/TUN, TProxy, physical-device, ARM
runtime, release, signing, or publishable status. Runtime evidence is for the
standalone core on owned x86_64 API 26 and API 35 emulators.

## Bound candidate and preserved history

- Parent core commit: `da129c995a877b64ec12f7d5c2b74044b16607c`.
- Canonical patch: 688137 bytes, SHA-256
  `59f4a8485cf6fbef98c4acd13749395b8cde72a81a65833622f58636e1915553`.
- Accepted stage 6 prefix: 566235 bytes, SHA-256
  `bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735`.
- Capability under test: `mihomet.least-load.scoped-subjects`, revision 1.
- Pinned upstream: `0455d0d28c4526937380505153e65a843d8612e8`.
- Fresh binding: `input-bound-010` beneath
  `/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/core-stage8-qualification`.
  The canonical patch applies cleanly to the pinned archive and the resulting
  tree matches all 1142 entries in the accepted stage 7 source map. The accepted
  prefix and the stage 6 patched-source archive were independently compared.
- Preparation revalidated every listed payload hash and read-only mode in the
  immutable stage 5, 6, and 7 bundles. Their manifest SHA-256 values remain
  `4dee5eaded17b1276a0d888a055cc91e8384cb6cfdda8aee855b8af21ecf3526`,
  `f2bf5d210cedd08379517499a6e7f0a7ee12dcbc27a8fe819bcc0850d843bbd4`, and
  `b1a79bc1a8e2ed92d4451d9d04068b3fcb1c7ecc4ca30fbdd2db347307b50783`. No
  earlier bundle was modified.

## Upstream tests and Android builds

The ordinary and `with_gvisor` full suites ran separately against the same bound
1142-file source tree, using the pinned Go 1.26 container (`golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f`),
2 CPUs, 3 GiB memory, `GOMAXPROCS=2`, `GOMEMLIMIT=2GiB`, and `-p 2`. Each
`go test -mod=readonly -count=1 -p 2 -timeout=20m -json ./...` run (the second
with `-tags with_gvisor`) exited 0: 65 tested packages, 6620 test/subtest pass
events, 122 packages reporting `[no test files]`, and zero individual skips or
failures. Exact argv, environment, module graph, structured results, skip
provenance, and logs are retained in the host-phase evidence.

Three fresh stage 8 Android API 26 candidate builds passed source, toolchain,
ELF, and provenance checks with NDK r29. Each was built with `CGO_ENABLED=1`,
`-tags with_gvisor`, a 2-CPU/3-GiB container, and the API 26 clang target. The
x86_64 candidate/control inputs used by the emulators were imported read-only
into `input-bound-010` after full executable and metadata byte/provenance
identity checks. All candidate artifacts are local and marked
`publishable=false`.

| ABI | SHA-256 | Bytes | ELF/API result |
| --- | --- | ---: | --- |
| `arm64-v8a` | `5ae1a1a01cca25e6bd50e92cfb000fd685c6ee1d14fafb46e0cbe40c4a0cd8b9` | 64,425,856 | AArch64 PIE, `linker64`, API 26 |
| `armeabi-v7a` | `6d115c009c4453f40c6217b1fd6a42db7e7eea59a7cc13ffad74088c414f83d5` | 59,936,848 | ARM EABI, `linker`, API 26 |
| `x86_64` | `60a55a595be03e87b13d78a4be52c0d83fae779d61ced8ebd09e20503825131d` | 69,268,384 | x86-64 PIE, `linker64`, API 26 |

The x86_64 control SHA-256 is
`56fd3070bf1a23b12aab54d6589e6262742174a2ff70fafebedd6eeea52bf537`; it has
the exact same synthetic version as the candidate but only the accepted stage 6
source semantics. It is used for old/new executable admission controls, not as a
new stage 8 build.

## Probe source and verifier

The current Android probe was built from `main.go` SHA-256
`66b61742fd1af64f964bec4926c6292a0c080a147889cc2faea7871c151e6dbf` and
`main_test.go` SHA-256
`6693299548514a6ebbc8b4440b16129bab092d82ab9831f36ea3e12f7e949fb8`. The
probe binary SHA-256 is
`7e4d4afa4ee140c8458096c341cffb5e1f759193f94f148ea108b596e0647bb9`; build
provenance matches those exact inputs.

The final read-only verifier source SHA-256 is
`74517a6c51de55c84d2e6f7cd96dcf0f0023b6bdc0fbfd5fbc356def448eecc3`.
`python3 -m unittest core-build/test_android_core_runner.py` exited 0 with 10/10
tests passing. The tests cover both valid API35 cellular-isolation branches
(phone service present with successful data-disable, or no phone service with
cellular control recorded unavailable) and reject mismatched raw service lists,
incorrect or unexpected data-disable operations, and incorrect Wi-Fi readback.
The verifier cross-checks the exact service-list output hash and its detected
`phone` service against the recorded branch and checks the matching ADB
operation. It retains the owned Wi-Fi, serial, PID/start-tick, loopback, and
teardown assertions.

## Inherited stage 7 race and Xray evidence

The stage 7 race and pinned-Xray results are inherited by exact input equality,
not reported as fresh stage 8 full-suite runs. The accepted stage 7 production
source map and canonical patch match the stage 8 inputs byte-for-byte. Its raw
race result SHA-256 is
`fabf2cd684938e3c51f3236f63fea7bb4d6e14380ae23c3d63707478fc90c72d`; the recorded
run has 8 packages, 1488 pass events, and no failures or skips, with each of the
six original regressions passing exactly three times. The pinned Xray reference
is commit `a4a3dff5b20c2faae567b742c172c7b95e75c083`: 1187 upstream files plus two
test bridges (1189 verified files) and nine actual reference cases passed. All
25 current repository scoped-reference, script, and router-bridge inputs match
the accepted stage 7 repository archive. The independent input-equality
receipt is
`/home/misha/Projects/mihomet-collaboration/goals-2026-12-11/core-stage8-review/inherited-stage7-checks-readback/receipt.json`.
This evidence does not claim a new stage 8 `-race ./...` or Xray-reference run.

## Owned API26 and API35 runtime gates

Both fresh standalone AVD attempts used explicit owned serials and a 2-CPU,
1536-MiB emulator, and both completed with normal emulator exit 0 and reaping.
The actual core process ran as guest UID 2000. Each raw run has 196 records and
15 mapped candidate starts with 15 exit-zero stops; all starts are bound to the
exact candidate ELF hash. The selected executable path and authenticated
capability response were checked. The advertised set contains the three prior
capabilities plus `mihomet.least-load.scoped-subjects@1`.

The same path and same version were tested through old→new→old and
new→old→new selection sequences. The legacy executable rejects scoped
requirements and continues to admit legacy requirements; the new executable
admits the scoped capability and rejects unknown, future-revision, duplicate,
malformed-schema, missing-mapping, and missing-opt-in cases. Negative scoped
identity and group-expansion cases are required to fail before network requests.

Across each API level, all eight route cases prove actual TCP and UDP deltas
for their selected or fallback route, including mixed L3/L7 direct-leg counters,
DNS, GET/HEAD behavior, body timeout/cancellation, default-CA rejection,
test-CA success, TLS timeout, and explicit fallback. The separate semantic
scope A/B cases prove that equal original tags in different scopes select
different returned adapters by distinct owned relay counters, with two TCP and
two UDP echoes on the expected relay and zero on the other relays. Same-name
replacement, observer removal, old-state retirement, direct/reject membership,
failed reload survival, and valid reload are also recorded.

API26 attempt 003 was run as:

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/check-android-emulator.py api26 \
  --work /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/core-stage8-qualification/input-bound-010 \
  --ndk /home/misha/Android/ndk/android-ndk-r29
# exit 0
python3 core-build/verify-android-probe-evidence.py 26 \
  --work /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/core-stage8-qualification/input-bound-010
# exit 0: PASS actual Android standalone scope
```

API26 used serial `emulator-5590`, 33 owned-serial ADB operations, and raw result
SHA-256 `760a80098ed952eef8dfda1f2262de006e3473966562d3bafd26a7d700278be9`. Its
verification receipt SHA-256 is
`185d13cc6c4c6b40e6004ea2c34e1377bb2a852e69a825cfec3f1bb9e7c3eafe`.

API35 attempt 002 was run as:

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/check-android-emulator.py api35 \
  --work /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/core-stage8-qualification/input-bound-010 \
  --ndk /home/misha/Android/ndk/android-ndk-r29
# exit 0
python3 core-build/verify-android-probe-evidence.py 35 \
  --work /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/core-stage8-qualification/input-bound-010
# exit 0: PASS actual Android standalone scope
```

API35 used serial `emulator-5592`, 54 owned-serial ADB operations, and raw result
SHA-256 `554697ffe28ec1ff56c293f4ba1e3df6cc03ffb92ed4004f98e4ffc93f99d66f`. Its
verification receipt SHA-256 is
`9cc6641dcc9325c8e17c707b65493dd8209ece8999775846f25e3094171856ce`. Network
isolation evidence has Wi-Fi state readback `0`; the exact successful raw
`service list` output (SHA-256
`5b16cac1bc9c37c645101367994832fc795f015a6bf4d8703c59bfd70a3befd6`) contains
`207	phone: [com.android.internal.telephony.ITelephony]`. The recorded
`svc data disable` operation used the owned serial and owner identity and exited
0. All configured probe and proxy endpoints were owned loopback fixtures.

The first API35 setup attempt is preserved but not counted: its system image had
no phone binder service, so the combined Wi-Fi/data command returned 20 with
`Can't find service: phone`; the emulator nevertheless shut down normally and
was reaped. Attempt 002 had the service and disabled cellular data successfully.
The final verifier now accepts either properly evidenced branch and rejects
inconsistent summaries; it does not require absence of the service.

One local command wrapper used during the final verifier rerun exited 1 after
the API26 verifier itself returned PASS because the wrapper mis-sliced the
`api26` name while locating its receipt. The API35 verifier was then run
directly. The valid API26/API35 receipts above match the unchanged raw records;
this wrapper error did not rerun or alter either AVD phase. The wrapper note and
pre-refactor receipt copies are retained under `input-bound-010/verifier-history`.

## Preserved incomplete attempts

Failed or stale attempts remain in the evidence history and are not counted as
qualification: the API26 attempts using stale probe/YAML (001), escaped
diagnostic expectations (002), the earlier ambiguous-alias and expanded-group
oracles, the DNS fixture mismatch, and the scope-B membership expectation
mismatch; and API35 attempt 001 without a phone service. Each retained failure
includes its actual phase record and applicable stdout/stderr, failure, owner,
and teardown evidence. None replaces the successful final API26/API35 receipts.

## Qualification boundary and delivery status

The full upstream host suites, all three API26 ABI builds, same-version
legacy/new executable gates, and owned API26/API35 standalone runtime gates are
complete. Source/archive and toolchain binding are recorded against the exact
stage7 canonical patch and 1142-file source map. The final stage8 source and
verification commit is the deliverable from this checkout; the coordinator is
sealing the immutable evidence bundle and will provide its independent
hash/read-only/link readback separately. The native stage8 goal remains active
until that delivery readback is accepted.

This stage does not change the Android app or its core pin. It does not qualify
Android app conversion and preflight, TUN/protect, TProxy, ARM runtime
execution, physical devices, CI app smokes, signing, releases, or publishing;
those remain separate gates.
