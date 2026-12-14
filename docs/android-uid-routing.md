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
`listener/redir` uses `C.REDIR`. The tunnel saves the original destination
before sniffing or reverse DNS can replace a fake IP. The socket lookup uses
this tuple even when routing subsequently sees a domain name.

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

## What `/connections` reports

A UID rule can match while `metadata.uid` is **0**. The socket owner returned
by `FindUID` stays inside one rule evaluation. The result, including a miss,
is reused by later UID predicates in that evaluation. It does not populate
`metadata.uid`, `process` or `processPath`. Those fields retain their existing
semantics. For example, a separate successful process lookup can set them.
A zero in an owner-only snapshot gives no evidence that the socket belongs to
root or that lookup failed.

Both HTTP and WebSocket `/connections` serialize the tracker snapshot.
`rulePayload` describes the configured predicate, which can be a range such
as `110079-110081`. Neither that string nor a process name proves which UID
owned a socket. Verify routing against the socket owner and the receiving
endpoint. The internal privacy marker is excluded from JSON. For protected
flows the tunnel suppresses endpoint and rule diagnostics even if an earlier
port rule wins. Sniffer diagnostics and TProxy return socket open, error and
close logs also omit the flow addresses. This does not remove the controller's
existing flow addresses or configured rule payloads.

## UDP route lifetime

The first packet creates a sender and selects its outbound. A source-only
key previously let a subsequent packet to another destination reuse that
outbound without evaluating rules. Native Android TUN and TProxy now use
separate key prefixes followed by the source IP and port and the original
destination IP and port. Changing either destination field selects a separate
sender. Repeating the same tuple reuses its live sender. TProxy stores the key
on the packet for replies and closes only that sender's return sockets, even
if the reply address differs or the policy has changed.

For native lookup this applies in rule mode with lookup enabled, no forced
proxy and an enabled UID predicate. Detection covers parsed logical rules,
named lists (also selectable by inbounds), wrapper switches and updated
classical rule providers. No UID predicate, disabled-only UID rules, `off`,
`direct`, `global` and forced outbounds retain source-only keys. So do other
inbound types and non-Android native routing. TUN with the private IPC option
keeps its previous destination separation independently of these switches.
An existing sender for the same key retains its decision until it closes.
Changing a rule or reassigning the same tuple does not force a new lookup.

### Closing an active UDP route

After changing the selected outbound, wait for the controller to finish
`DELETE /connections/{id}` for the old flow or `DELETE /connections` for all
flows. The next datagram from the same socket can then select a new route.
Previously the controller could return 204 while the old sender still held
its NAT key. The first datagram could reach an already closed socket.

For an active tunnel session, closing the tracker now stops the sender,
retires its reply path, closes its local return sockets and removes its NAT
key before removing the tracker. The read loop and the controller share this
cleanup. A late read completion cannot remove a replacement sender. A TProxy
reply can create a return socket, so closing that session waits for any
TProxy write already in progress. Other inbounds do not wait on a blocked
write. The separate DNS and proxy dialer trackers retain their own lifetimes.

This applies to sessions the controller finds and closes. A bulk close is
not an atomic snapshot. It does not cancel an unregistered dial, stop new
traffic or replay packets that were in flight. Clearing the DNS cache is a
separate operation described in [DNS cache flush](dns-cache-flush.md).

On Linux, run the controller, queue and concurrent close regressions from
the applied tree with the existing build limits. The controller test delays
read completion and includes single and bulk deletion, a late TProxy reply
and continued use of a second destination.

```sh
go test -mod=readonly -p 2 -tags with_gvisor -race -count=5 -run '^Test(UDPReconnect|UDPCloseDuringRetirement|UDPSenderConcurrentClose|UDPReplyRetirement)$' ./hub/route ./tunnel ./tunnel/statistic
```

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

The 782,864-byte canonical patch on `0455d0d28c4526937380505153e65a843d8612e8`
has SHA-256 `7159aaf03e2dc1ad418b7ed3d8264a78d0e7dc089fcd89f5e26774f523602685`.
The first 728,040 bytes are unchanged from `c5c7cc0`. Run `git apply --check`
and `git apply` on a clean upstream tree. All 1,152 resulting files matched
the Android test and host race inputs. Check whitespace on the applied Go
diff because unified diff context lines require their leading space.

Run the following in the patched tree with Go 1.26.12. Use an absolute path
for `CHECKS` pointing at this repository's `core-build/uid-check` directory,
`OUT` for fresh output, and `NDK` for the NDK r29 installation. The `-race`
command needs host CGO. Run each heavy phase under the shared build lock with
the project's two-CPU, 3 GiB, zero-swap limits.

```sh
export GOMAXPROCS=2 GOMEMLIMIT=2GiB
pattern='^Test(AndroidUID|AndroidOwner|SocketUID|UIDDatagram|Dispatcher|DomainStrategyDumpMrs)'
go test -mod=readonly -p 2 -tags with_gvisor -count=1 -v -run "$pattern" ./tunnel ./listener/tproxy ./component/process ./constant ./component/sniffer ./rules/provider
go test -mod=readonly -p 2 -tags with_gvisor -race -count=3 -v -run '^Test(AndroidUIDRouting|UIDDatagram.*)$' ./tunnel ./listener/tproxy
go test -mod=readonly -p 2 -tags with_gvisor -race -count=3 -v -run '^Test(AndroidUID|AndroidOwner|SocketUID|Dispatcher|DomainStrategyDumpMrs)' ./component/process ./constant ./component/sniffer ./rules/provider
go vet -mod=readonly -p 2 -tags with_gvisor ./tunnel ./listener/tproxy ./component/process ./constant ./rules/common ./rules/logic ./rules/provider ./component/sniffer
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

On the parent with only the reproducer added, both API levels failed all
four live UDP cases (TUN and TProxy, port-first and UID-first). The second
destination had no tracker and received packets from the first sender.
IPC TUN already separated the two destinations.

| Check | Result after the fix |
| --- | --- |
| Host | 15 top-level passes across six packages, 45 passes under `-race -count=3`, no skips or races. `go vet` passed for eight packages. Includes concurrent classical provider updates and TProxy `WriteBack` using real cached UDP sockets. |
| API 26 | Socket owner 10077, caller 10078 and a separate UID 0 run. All seven native UDP subtests passed for each caller. |
| API 28 | Socket owner 10067, caller 10068 and a separate UID 0 run. The same seven native UDP subtests passed for each caller. |
| IPC TUN | On each guest a real abstract Unix socket with synthetic replies passed original tuple, miss, lookup-off, unrelated inbound and both live routing orders. |

For both TUN and TProxy the test checks two live senders, four replies,
one UID rule hit, the owner-only JSON contract and independent retirement.
Another case keeps the allowed sender alive, changes just the port and then
just the IP. Both changes reached the deny adapter and neither receiver got a
packet. The original endpoint continued to use the same sender. Other modes
kept their previous key. TCP owner and foreign-peer controls also passed.

The fixture supplies the tuple of a live socket owned by a second APK.
It drives the sing TUN packet handler for the denial test and the tunnel
boundary for TProxy. It uses real loopback sends and replies. Coverage stops
short of OS packet capture, iptables interception, a live `VpnService`
lookup on API 29+, physical devices and ARM execution. The Android executable
is `tunnel.test`, SHA-256 `f5f619c4202ca4a9453bd998e7ed3997ec3554a4f85baafa3856ad7f34636bf1`.

## Historical client test binaries at `c5c7cc0`

These binaries predate the UDP fix. Revision 1 describes the lookup contract
and alone cannot distinguish the two builds. Verify the patched source and
binary digest when testing destination isolation.

The local client test artifacts are `v1.19.34-local-uid-5a0a8585`, compiled
with CGO, `with_gvisor` and NDK r29 targeting API 26. Both are 64-bit PIE
with `/system/bin/linker64` and 16 KiB PT_LOAD alignment.

| ABI | Bytes | SHA-256 |
| --- | ---: | --- |
| x86_64 | 69296160 | `17c80d8d038c04f1cd561487d7f9f18c6e0f6c8c1bbf9bdec08046b7d20d9f13` |
| arm64-v8a | 64451424 | `0cfc72104b0dabd4b7a74a30c862282210c563529fcf051df30fd3574cf77b20` |
