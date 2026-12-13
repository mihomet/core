# Android UID routing

Use `mihomet.android.connection-owner-uid` revision **1** on the actual selected
executable whenever a profile relies on UID rules. Check `-capabilities` before
launch and authenticated `/version` after launch. A profile may also enforce
this requirement on a core that implements `required-capabilities`. An older
core can silently ignore unknown YAML.

```yaml
mode: rule
find-process-mode: strict
required-capabilities:
  - {id: mihomet.android.connection-owner-uid, revision: 1}
rules:
  - UID,110080,server-B
  - UID,10079,server-A
  - MATCH,REJECT
```

The two server names refer to configured outbounds. Choose an explicit default
according to the user's policy. A miss continues through the rules, so a default
of `DIRECT` allows unmatched traffic. Use the full Android UID across users.
Apps sharing a UID share that choice. The core never uses a package name as a
substitute for socket ownership. `off` disables lookup. DNS intercepted by the
internal DNS handler does not enter the outbound rule path.

## Choosing the lookup

| Mode | Launcher | Lookup |
| --- | --- | --- |
| VPN, API 29+ | `-android-uid-socket mihomet.uid.<32 lowercase hex digits>` | TUN sends the original tuple to the active `VpnService` for `ConnectivityManager.getConnectionOwnerUid`. |
| VPN, API 26–28 | No argument | Kernel socket owner via INET_DIAG or `/proc/net`. |
| Root, TProxy or redirect | No argument | Kernel socket owner, independently of the package database and access to the owning process. |

`listener/sing_tun` uses `C.TUN`, `listener/tproxy` uses `C.TPROXY`, and
`listener/redir` uses `C.REDIR`. `listener/sing` copies the source and
destination into the flow metadata. In `tunnel`, TCP captures the original
endpoint before `preHandleMetadata` can clear a fake IP. UDP keeps the original
packet metadata through sniffing and mapping of the clone. `rules/common.Uid`
asks for the owner once per rule evaluation, including misses. IPC-enabled TUN
UDP sessions include the original destination in the NAT key. An existing
session retains its route. New policy or ownership may require a new flow.

Previously Android's `FindProcessName` could return the correct UID together
with an error resolving the name. The tunnel discarded both on error. The
Android UID rule now asks separately for a live socket, leaving `Process` and
`ProcessPath` untouched. Explicit process-name rules still need process access.
TCP matches both endpoints. UDP accepts a connected peer or an unconnected
socket with a matching bind, including a wildcard bind. Equally specific rows
with different owners yield unknown. Zero inodes, foreign peers and port-only
TCP guesses cannot establish ownership. IPv4-mapped IPv6 sockets are considered.
Kernel and SELinux restrictions can still prevent lookup. In particular, a
modern non-root VPN should supply the private channel.

## Private channel v1

The launcher creates an abstract `LocalServerSocket` before starting the core,
using 16 freshly random bytes encoded in the name above. Pass the bare name as
an argument, without `@`. This option is process-scoped and cannot be selected
by YAML or changed on reload. Stop the listener and its accepted sockets when
the VPN stops. No IP listener is added.

Both processes must check the other endpoint's UID via `SO_PEERCRED` before
exchanging data. The service should bind the caller PID to its own child when
available. The core uses at most 32 concurrent lookups, a single 250 ms deadline
and one request per Unix stream connection. The service reads exactly 40 bytes
without waiting for EOF. Integers are big-endian.

| Offset | Field |
| --- | --- |
| 0–3 | Version 1, protocol 6 or 17, address family 4 or 6, reserved zero |
| 4–7 | Local port and remote port, two unsigned 16-bit values |
| 8–23 | Local address, raw bytes |
| 24–39 | Remote address, raw bytes |

IPv4 occupies the first four bytes of each address slot, followed by 12 zero
bytes. Use `InetAddress.getByAddress` and the original addresses and ports.
Return a single signed 32-bit UID, flush and close. Use `-1` on lookup failure.
Only 1 through 2147483647 are accepted. Malformed replies, another peer UID,
missing service, saturation, timeout or rejection all mean unknown. No second
lookup by process name can override this result. The channel logs neither the
application identity nor the flow tuple. Only synthetic data belongs in tests.

## Reproduction and results

The canonical patch on Mihomo `0455d0d28c4526937380505153e65a843d8612e8`
has SHA-256 `5a0a85857df6e4a726938a93b645e34eec4dfddd8bf0f179f08d3e273fc4024b`.
Its first 688,137 bytes are the accepted scoped-subjects patch, unchanged.
All 1,149 files in the clean apply matched the tested tree. The changes touch
15 upstream paths, including the Go regression tests. Check whitespace on
the applied Go diff. The leading single spaces of unified-diff context lines
are required by the outer patch format.

Run the following in the patched tree with Go 1.26.12. Use an absolute path
for `CHECKS` pointing at this repository's `core-build/uid-check` directory,
`OUT` for fresh output, and `NDK` for the NDK r29 installation. The `-race`
command needs host CGO. Run each heavy phase under the shared build lock with
the project's two-CPU, 3 GiB, zero-swap limits.

```sh
export GOMAXPROCS=2 GOMEMLIMIT=2GiB
pattern='^Test(Android|SocketUID|CoreCapabilities|CapabilitiesVersion|CapabilitiesAuthenticatedConfig)'
go test -mod=readonly -p 2 -tags with_gvisor -count=1 -v -run "$pattern" ./component/process ./tunnel ./constant ./hub/route
go test -mod=readonly -p 2 -tags with_gvisor -race -count=3 -v -run "$pattern" ./component/process ./tunnel ./constant ./hub/route
go vet -mod=readonly -p 2 -tags with_gvisor ./component/process ./tunnel ./constant ./hub/route ./rules/common .
go build -mod=readonly -p 2 -tags with_gvisor -o "$OUT/mihomo" .
python3 -B "$CHECKS/check_cli.py" "$OUT/mihomo" "$OUT/cases"
GOOS=android GOARCH=amd64 CGO_ENABLED=1 CC="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/x86_64-linux-android26-clang" \
  go test -mod=readonly -p 2 -tags with_gvisor -trimpath -buildvcs=false -ldflags '-w -s -buildid=' -c -o "$OUT/libuidtest.so" ./tunnel
python3 -B "$CHECKS/build_fixture.py" "$OUT/libuidtest.so" "$OUT/apks"
python3 -B "$CHECKS/run_android.py" 26 "$IMAGE26" "$OUT/apks" "$OUT/api26"
python3 -B "$CHECKS/run_android.py" 28 "$IMAGE28" "$OUT/apks" "$OUT/api28"
```

The emulator checks use local userdebug x86_64 image directories (Google
APIs API 26 r16 and default API 28 r4), SDK build-tools 35.0.0, JDK 21 and
the existing local Android debug key. They reuse the checkout's emulator
ownership helper. Each command creates its own AVD. The runner accepts no
external serial. Each ADB operation checks both listening ports and the direct
child PID, start time and executable. The two test-only packages use separate
UIDs and loopback sockets. One holds an established TCP connection and an
unconnected UDP socket while the other executes the installed Go test. The
runner checks that test image's digest and repeats the owner tests as UID 0
on the same enforcing guest. It does not change the ADB daemon or SELinux.

| Check | Result |
| --- | --- |
| Host ordinary and race | 12 top-level tests, 45 passes including subtests, 135 passes across three race repetitions, zero skips or races |
| Host executable | All 11 cases passed, including old profiles, the new requirement with and without the flag, bad flags, duplicate requirements and future revision. Authenticated `/version` and rejected reload are also covered by Go tests. |
| API 26 | Owner 10077, caller 10078 and separate UID 0. TCP and UDP matched the second UID rule for Tun, TProxy and Redir. |
| API 28 | Owner 10067, caller 10068 and separate UID 0. Same six combinations passed for each caller. |
| Android test transport | Both guests passed `TestAndroidUIDRouting` with actual abstract Unix sockets and synthetic owner replies, fake-IP preprocessing and adapter invocation. |

Both guests passed the foreign TCP destination control and normal cleanup.
The installed test executable exercises the real tunnel rule lookup from the
same source as the candidate builds. The tests supply flow metadata directly,
so they do not certify packet interception, kernel TProxy rules or a live
API 29+ `VpnService` integration. Different kernel or OEM policies can affect
socket-table access. ARM64 was cross-built only.

The local client test artifacts are `v1.19.34-local-uid-5a0a8585`, compiled
with CGO, `with_gvisor` and NDK r29 targeting API 26. Both are 64-bit PIE
with `/system/bin/linker64` and 16 KiB PT_LOAD alignment.

| ABI | Bytes | SHA-256 |
| --- | ---: | --- |
| x86_64 | 69296160 | `17c80d8d038c04f1cd561487d7f9f18c6e0f6c8c1bbf9bdec08046b7d20d9f13` |
| arm64-v8a | 64451424 | `0cfc72104b0dabd4b7a74a30c862282210c563529fcf051df30fd3574cf77b20` |
