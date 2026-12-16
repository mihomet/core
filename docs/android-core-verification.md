# Stage 6 Android core verification

Status: **PASS for the assigned stage6 verification scope**. Final local
delivery is bound to the verification commit and immutable bundle manifest. Accepted source commit
`4c0cb30a180a1c72339d0684acee0153c90ca3bb`, Mihomo pinned
`0455d0d28c4526937380505153e65a843d8612e8`. Canonical patch 566235 bytes,
SHA-256 `bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735`.
The accepted 317723/442443-byte prefixes and read-only stage5 bundle remain
unchanged. No app/pin/release/client/physical phone changes are authorized.

## Execution plan and ownership

1. Freeze a fresh accepted source archive, compare all 89 patched paths and
   full source digests, then run complete ordinary and `with_gvisor` Go suites
   separately with JSON package/test/skip records. Compare any failures against
   the same pinned upstream/conditions; no exclusions to make a green summary.
2. Build new CGO/NDK API26 `with_gvisor` executables for arm64-v8a,
   armeabi-v7a GOARM7 and x86_64, one ABI phase at a time. Record compiler,
   Go/NDK/dependency/cache/command inputs, inspect ELF API/architecture/interpreter
   and dependencies. Local version `v1.19.34-local-stage6-4c0cb30` deliberately
   cannot be mistaken for the release-only `v1.19.34-mihomet.N` stamp. These are
   unsigned verification artifacts; no release manifest or signature is made.
3. Use a fresh owned API26 AVD followed by API35, one at a time, with explicit
   serial and live PID/start-time/path ownership before every ADB operation.
   Exercise the actual x86_64 core, JSON/admissions/auth, controlled localhost
   TCP/UDP/DNS/native basic/burst/TLS and teardown. Verify the Android package
   permission path honestly; standalone tests do not prove VpnService datapath.
4. Read back all evidence/artifact/archive hashes, document actual limits and
   results, then create a local tested commit and a new immutable output bundle.

Every heavy phase uses exactly one outer shared lock:

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  <phase-command>
```

The lock is released between complete suites, ABI builds and AVD phases.
Docker: 2 CPU / 3 GiB, GOMAXPROCS=2, GOMEMLIMIT=2GiB, Go `-p 2`, pinned
production Go1.26 image. Live client phases and their waiters are not interrupted.
No agents/chats, default-device ADB, kill-server, old physical smoke harness or
foreign AVD/process mutation is used.

## Completed checks

The ordinary phase completed successfully on fresh accepted source: 65 packages
PASS, 122 packages without test files, 6566 test/subtest PASS, zero failures
or test-level skips. Source digests are unchanged after execution. Its command
was `go test -mod=readonly -count=1 -p 2 -timeout=20m -json ./...`.
The complete `with_gvisor` phase also passed with the same 65/122 package and
6566 test/subtest counts, zero test-level skips/failures. All three Android ABI builds have completed. Both owned API26 and API35 runtime phases are PASS. Full raw JSON and exact commands are retained in the
stage6 work directory; no focused package is presented as a complete suite.

Actual cached VMess peer provenance is preserved: V2Ray v5.51.2, Go1.26.12,
57158572 bytes, SHA-256
`ebd1de052f9f5ac9fd8802d8d2822415011e9f48ca955415cb64a944eb1f20e5`.
The actual binary, embedded module/build-info, go.mod/go.sum, timestamps and
inspection command are recorded. This is content identity, not an assumption
that a cache pathname proves a pinned binary. Each full suite contains 24 actual V2RayInterop PASS events: three top-level
tests and 21 leaf cases. They are not 24 independent leaf cases.

The standalone probe builds successfully with production Go/NDK API26. Its
host ordinary/race fixture checks and three Python guard/result checks pass.
They qualify the fixture itself; actual API26 and API35 runtime phases pass separately.

## Separate gates

The CI stable/regression app API26/35 matrix, actual selected bundled/root-updated
client identity/preflight and converter, VpnService TUN/TProxy/protect datapath,
physical root/phone traffic, actual ARM execution and release/signing remain
separate mandatory integration/release gates. Cross-built ARM ELF is not ARM
runtime evidence; standalone Android tests are not application qualification.


## ABI build checkpoint

All builds use frozen source manifest SHA-256
`6e5eae7fe1b1927358f65d05bf3b97adc80f5a55b6a1384098a5d9dfecf7d3ac`,
Go1.26.12 and NDK r29 (29.0.14206865), CGO=1, API26, `with_gvisor`,
`-trimpath -buildvcs=false`, stripped local verification artifacts.

| ABI | Bytes | SHA-256 | ELF / API note |
| --- | ---: | --- | --- |
| arm64-v8a | 64409600 | `d41189c88b619df3c522d8992a6cff161255f52c71dc60fbde0c2557b0ffcc5e` | ELF64 AArch64, linker64, API26 |
| armeabi-v7a | 59921824 | `4668c6d8797b47cc01931db371ef0e2caa35eef9b44931968139603dbabd7ff2` | ELF32 ARM, GOARM7, linker, API26 |
| x86_64 | 69246592 | `5a6d7e5afc8276bb18d60aab31be35146c1ef298e852764026803a32516658ad` | ELF64 x86-64, linker64, API26 |

All three ABI inspections verify real ELF headers, dynamic dependencies,
Android ABI notes and actual Go build-info, with exact compiler/driver/CRT/API26
link-input hashes. Neither cross-build is presented as actual ARM execution.
An independent program-header readback binds these same binary hashes: ARM64
and x86_64 PT_LOAD alignments are 16384 bytes, with offset/virtual-address
congruence modulo 16384. ARMv7 uses 4096-byte PT_LOAD alignment and is not
presented as a 16 KiB runtime artifact. These are file properties; no ARM or
16 KiB page runtime certification follows from them.
The strengthened probe passed its ordinary/race host fixture checks and API26
build. The first owned API26 attempt booted and executed the actual core `-v`,
then stopped before capability execution because Android denied creation of the
fixture FIFO. The emulator shut down normally with exit 0; the attempt, exact
helper bytes, logs and process records are retained. The corrected discovery
fixture uses a regular file with mode 0000 and first requires an actual read to
fail with EACCES under uid 2000. That corrected fixture passed real CLI
capabilities, all eleven admission cases and authenticated controller checks.
Its first mixed-DNS runtime case then exposed a fixture SOCKS UDP reply defect:
the relay returned the request domain instead of its actual numeric source IP,
which the real core outbound adapter requires for `net.PacketConn`. Core and
emulator both exited normally with code 0. This attempt is also retained.
The relay now emits a proper numeric loopback source address; fixture clients
assert both numeric type and expected source port. The next actual attempt
proved mixed L3/L7 routes in both protocols, then exposed a fixture reload path
outside the child home. Its negative HTTP 400 was a SAFE_PATHS refusal, so it
is **not** counted as capability admission evidence. Both update files now live
under the actual child home. One additional retained attempt reached the real
parser but failed an overstrict fixture assertion requiring the unknown ID in
the public error; that API intentionally reports only
`required-capabilities[0]: unsupported capability`. The final assertion requires
that exact typed message, then actual surviving TCP/UDP, followed by successful
removal/reload and no further measurements. All four unsuccessful runtime
attempts, helper sources/builds, logs and normal exit records are retained.
No production core input or ABI artifact changed for these fixture corrections.


## Actual host and build commands

The phase entry points below use `--work` for the frozen stage6 work directory.
Original outer wrapper scripts are retained with the evidence; the first
ordinary wrapper also prepared the fresh accepted source. Every phase records
the actual executed Docker argv, Go environment, complete module list, raw
stdout/stderr and terminal code. Locks were released between completed phases.

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/check-android-core.py ordinary --work "$STAGE6_WORK"
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/check-android-core.py with_gvisor --work "$STAGE6_WORK"
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/build-android-candidate.py arm64-v8a --work "$STAGE6_WORK"
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/build-android-candidate.py armeabi-v7a --work "$STAGE6_WORK"
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/build-android-candidate.py x86_64 --work "$STAGE6_WORK"
```

The inner full suite commands were:

```sh
go test -mod=readonly -count=1 -p 2 -timeout=20m -json ./...
go test -mod=readonly -count=1 -tags with_gvisor -p 2 -timeout=20m -json ./...
```

Both suites used warm named module/compiler/interop caches, with test result
reuse disabled by `-count=1`. There were no `-run`/`-skip` filters or skip
variables forwarded. All 122 package skips are genuine `[no test files]`
outputs, individually retained with provenance; no test was skipped. Since
neither full suite failed, no downstream/baseline failure comparison was
needed. The cached VMess V2Ray peer is distinct from the pinned Xray reference.

The Go image digest is
`sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f`.
Every build uses `GOTOOLCHAIN=local`, CGO=1, GOOS=android, an actual NDK API26
compiler driver, `-mod=readonly -p 2 -tags with_gvisor -trimpath -buildvcs=false`,
and `-w -s -buildid=`. Build time is the pinned upstream commit timestamp
`2026-11-11T13:53:39+08:00`, deliberately recorded separately from actual phase
start/finish times. The dependency list and actual embedded build-info are
preserved per ABI. ELF inspections show only `liblog.so`, `libdl.so` and
`libc.so` dynamic dependencies; this is an executable PIE despite the
app-compatible `.so` filename.


## Accepted source and retained stage5 evidence

The fresh immutable upstream archive plus accepted canonical patch produced
1114 input files. All 89 patched outputs match the accepted stage5 executed
source. Each full suite and each ABI phase checks the complete source digest
before and after its work. No production file was edited during stage6.

| Accepted patch prefix bytes | SHA-256 |
| ---: | --- |
| 317723 | `5d77bb778f5cb9784854cee4b48fd5cc55e7463167f6f26cc537b192a5d605a8` |
| 442443 | `57e0feae0e4625abbf3cd7cc3df139ad21ac9a8ab69334e6f9c13bc3bde9287a` |
| 566235 | `bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735` |

The prior immutable stage5 manifest remains
`4dee5eaded17b1276a0d888a055cc91e8384cb6cfdda8aee855b8af21ecf3526`.
Its model/observer/runtime/capability ordinary and race evidence, actual pinned
Xray reference, failed attempts and before/after regression corpus are reused
because their production inputs are identical. They are not represented as
new Android race or reference runs. The Android fixture's host race check is a
separate result for the fixture itself.

The five original independent regressions remain byte-for-byte in canonical
source and in the retained stage5 reference/provenance corpus:

| Original regression | SHA-256 |
| --- | --- |
| constructor/refresh | `19959609a32ec55ba6dccc6bb37475bda66f079497d10aa2ee5bb0846a09b8b0` |
| excluded-source refresh | `755aa8d37d843edcb37b2fe0b7468b2831391c95d99314f27b54ac56675531e6` |
| subject/dialer graph | `a41e6bc97ac96f5e96009a1c0898ad244c880580098b96c3a5626a414653751c` |
| publication before callback | `05a0a93faae576b66547d923d327275fe1215c487eccf40fe8fa788c9bc8c374` |
| coherent two-source snapshot | `3a72e938d6ba0b21b0e7f4886f1aaede30e3d1cc4f83e5faf04e4e1c46a113e6` |

The [capability contract](core-capabilities.md) and
[finite Xray measurement contract](xray-observer-compatibility.md) retain their
explicit admission limits. This stage does not add lossless Xray import or
prove client preflight against a selected executable. Old cores ignore unknown
YAML fields, so a marker in a generated profile remains insufficient proof of
client fail-closed behavior.

## Actual standalone Android results

API26 completed at `2026-12-12T01:08:28Z` (UTC), with a fresh owned writable
AVD `mihomet_core6_26_4dd63faa`, explicit serial `emulator-5590`, uid 2000,
two CPU and 1536 MiB RAM. All 32 ADB operations first verified the live emulator
PID/start ticks, task nonce, AVD path and both console/ADB listening socket
inodes held by that PID. The guest mapped the exact x86_64 candidate hash for
each of ten core processes. Every core process and the emulator exited normally
with status 0 and was reaped; no emergency cleanup was needed.

API35 completed at `2026-12-12T01:13:06Z` (UTC), after API26's normal
teardown and a separate lock acquisition. Fresh owned AVD
`mihomet_core6_35_436e30a2`, explicit serial `emulator-5592`, also used uid 2000,
two CPU and 1536 MiB. All 53 ADB operations passed the same live ownership guard.
It passed the same eleven admissions, eight runtime cases, 26 auth checks and
ten mapped core starts/normal exit-0 reaps. The emulator also shut down with
exit 0. The API35 mixed route counters were primary TCP 15 / UDP 13 and direct
TCP 18 / UDP 20, fallback 0 / 0. Failed measurements used explicit fallback
TCP 3 / UDP 3 with zero primary traffic in each negative case; its real TLS
stall lasted 4.992 seconds. Neither AVD was rooted or had an app installed.
Package lists and zero-account state before/after are retained with service
state dumps.

The API26 records contain actual `-v`, strict JSON `-capabilities`, unreadable
profile EACCES plus no discovery-home creation, eleven CLI admissions, eight
parse/start/route/reload cases, 26 authenticated version checks and both TUN
permission controls. Missing/wrong/Basic credentials return 401; correct Bearer
returns the same strictly parsed capability object as CLI.

| Runtime case | Real measurement / route result |
| --- | --- |
| basic mixed DNS | primary TCP 15 / UDP 17; direct TCP 18 / UDP 16; fallback 0 / 0 |
| basic GET body | response succeeds without draining body; seven observed body cancellations; primary TCP/UDP |
| burst default method | actual HEAD; primary TCP/UDP |
| burst GET redirect | actual GET; no redirect follow; primary TCP/UDP |
| burst GET body timeout | actual cancelled body; primary TCP/UDP 0 / 0; explicit fallback 3 / 3 |
| default Android CA | actual TLS server certificate rejection; primary 0 / 0; fallback 3 / 3 |
| explicit fixture CA | certificate verification succeeds through explicit process `SSL_CERT_FILE` and empty cert directory; primary TCP/UDP |
| basic TLS timeout | actual stalled handshake lifetime 5.000 s; primary 0 / 0; fallback 3 / 3 |

Route counts are deltas measured separately in each case. Mixed direct legs are
actual endpoint echoes minus counted SOCKS relay operations, with positive
TCP **and** UDP on both legs. No declaration or cumulative hit substitutes for
route proof. Only controlled loopback services are reachable through the
fixture relay. Raw navigation headers, methods, status/body behavior, DNS
queries, TLS errors and timeout lifetimes are preserved.

For every route case, an unknown requirement reload returns the exact typed
HTTP 400, the current controller and TCP/UDP still work, then a valid home-path
reload returns 204, removes both groups/observer, supports legacy TCP/UDP and
produces no more observation requests. Normal SIGTERM requires both a nil
`Wait` error and exit code 0.

Under actual uid 2000, `/data/system/packages.xml` cannot be read. With no package
filters the production patch logs `skip android package rules`, reaches the
expected TUN interface permission refusal, keeps the controller alive and exits
0. With an explicit package filter the rule-building error remains enforced.
Neither case panics. This is executable permission-path evidence, not a granted
VpnService TUN or controlled tunnel datapath.

The final helper is separate from the candidate core: source `main.go` SHA-256
`a842f12029723d54fe71d47000a19016e5bf723b2b37bc766f2e08ca83a42425`,
API26 x86_64 helper SHA-256
`678bd31e8e8efe3ac07e0ca45dbd3983b50f71895e0e4e9390fd8e476514b64f`.
Its host ordinary/race checks and build passed; those are not Android race tests.

Actual phase entry points (each through its own outer lock):

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 core-build/check-android-emulator.py build-probe --work "$STAGE6_WORK"
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 "$STAGE6_WORK/run-owned-avd-phase.py" 26
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  python3 "$STAGE6_WORK/run-owned-avd-phase.py" 35
```

The wrapper records actual commands, Python ownership negative controls,
SDK/NDK/base-image hashes, all raw ADB operations and separate terminal codes.
API35 starts only after API26 has passed verification and normal teardown.
The independent raw-record reader additionally requires the named eight cases,
ten matching mapped process starts/stops, every CLI admission, all 26 auth
checks, per-case route deltas, actual typed reload bodies and untouched package/
account state. It rejects archived failed attempts; these are not merged into
a PASS summary.

## Delivery and execution limits

The local commit contains the verification runners, standalone fixture and this
report. It does not change the production canonical patch. The immutable
`core-stage6-android-verification` output contains all three new ELF executables,
actual full-suite JSON and skip provenance, toolchains/dependencies/build-info,
input hashes, owned AVD commands/raw logs/guest evidence/normal teardowns, four
failed fixture attempts and their resolutions, and the accepted stage5 corpus.
The retained `accepted-stage5/SHA256SUMS.json` remains exactly
`4dee5eaded17b1276a0d888a055cc91e8384cb6cfdda8aee855b8af21ecf3526`.

`commit.json` distinguishes the final verification revision from the unchanged
compiled production revision. `archive-members.json` verifies every member of
the upstream, patched-source and verification-repository archives;
`SHA256SUMS.json` binds every delivered file. `terminal-verification.json` and
the adjacent delivery readback record verify file digests, local Markdown links,
source/output equality, preserved regressions and read-only permissions. Writable
AVD disks and caches are omitted explicitly; exact AVD configs, source system
image hashes and owned process records remain. The final raw reader also rejects
each of the four real failed attempts, preserving their negative provenance.

All heavy suites/builds and both AVD phases have ended; their outer shared locks
are released. The two owned emulators and all twenty final runtime core children
are reaped normally. A later independent job may acquire that same shared lock;
no claim is made that it remains globally idle.

These artifacts use a local synthetic identity and `publishable: false`.
Remaining mandatory integration/release gates are the existing CI application
stable/regression API26/35 smoke matrix, actual client selected bundled/root
binary preflight and conversion, VpnService TUN/TProxy/protect controlled
datapath, real ARM execution, physical-root/phone traffic and release/signing.
No source-level or standalone result closes those gates, and bounded/finite
capability support does not imply lossless import of arbitrary Xray policies.
