# DNS cache flush on network changes

For a running core with a stable configuration, wait for HTTP `204 No Content`
from `POST /cache/dns/flush` before issuing lookups that need the new network.
Send the controller bearer token when a secret is configured. A wrong token
returns `401` without flushing. A timeout leaves completion unknown. Repeating
the request retires another generation and may discard newly cached answers.

The same endpoint on older cores (including `5df40a6`) returned `204` before
clearing finished. The HTTP status alone cannot identify a fixed binary.

## What completion guarantees

`hub/route/cache.go` calls `component/resolver.ClearCache` synchronously. This
clears the system resolver even with DNS disabled. When configured, the default
resolver tree also clears its bootstrap (`default-nameserver`), main, proxy and
direct answer caches. `hub/executor.updateDNS` uses the main resolver for
missing proxy or direct overrides. The system resolver here is Mihomo's own
resolver in `dns/system.go`.

Each `dns.Resolver` uses one singleflight group per cache generation. On a
miss, equal DNS questions in the same generation still share in-flight work.
Clear and conditional cache insertion use the same mutex. Clearing detaches the
old group without waiting for upstream I/O. Old callers can still receive their
own replies, but a lookup started after completion cannot join their work or
read a cache entry written by it. Retries, stale refreshes and work continued
after caller cancellation keep the initiating generation. LRU and ARC retain
their TTL and stale-answer behavior.

The operation is ordered per resolver. Concurrent requests can populate a new
cache while another resolver is still being cleared. No globally empty instant
is promised. Serialize configuration replacement with this operation. If a
reload is required, finish it before flushing the published resolver tree.

## Transport resets

Mihomo 1.19.35 can reset connections on startup, before any DNS lookup, or
immediately after a flush. A transport reset detaches in-flight work both
before and after resetting the clients. It also blocks cache insertion for
the duration of all overlapping resets. A request can still finish while a
transport is resetting. Its caller gets the reply, but the next generation
cannot reuse it. Already cached answers keep their original expiry. Use the
explicit DNS flush to invalidate those answers.

Each reset snapshots the published default resolver under the same lock as
configuration changes. Transport I/O runs outside both the publication lock
and the per-resolver cache lock. The upstream asynchronous reset API does
not provide a completion acknowledgement.

## Changing the physical network

For a network change, send exactly one `X-Mihomet-Network-Change: 1` header
on the authenticated DNS flush. The core clears DNS, resets the active named
Xray observatories in the published provider map, then replies with `204` and
`X-Mihomet-Network-Change: 1`. The acknowledgement also applies to an empty
map. An absent, duplicated or unrecognized value requests only a DNS flush.
Older controllers may return `204` without acknowledging the extra operation.

The reset clears basic and burst history. It cancels outstanding measurements
and starts fresh probes as request slots become available. Until a fresh
measurement is eligible, the configured fallback applies. A late response
cannot populate the new history. Cancellation does not wait for network I/O.
The existing observers keep their subjects, shared leases and request limits.
This does not affect native bounded-burst or ordinary URL tests.

The client then calls `DELETE /connections` if the same network event and
controller are still active. Deleting connections by itself leaves the
observation history intact. A repeated network reset starts a new generation,
so avoid sending it for each update of unchanged capabilities. A simultaneous
configuration reload can replace the published providers. Serialize reloads
with resets if the new configuration must receive that specific reset.

## Limits

The endpoint does not refresh the OS nameserver list, flush OS or upstream
caches, reset transports, close existing connections, change host mappings,
clear private resolvers outside these trees, or flush the FakeIP pool. A new
lookup may receive the same IP again. Discard stale results in client work
that spans a network change.

## Regression checks

From the patched Mihomo tree, use Go 1.25+ for `testing/synctest` (verified
with Go 1.26.12). The controller tests call the actual router with in-memory
HTTP requests and a controlled UDP server on loopback. CI also runs
`python3 core-build/check-startup.py /path/to/mihomo` from the fork repository
against a Linux `with_gvisor` build. A private Unix socket lets the fixture
confirm the active DNS mode after startup and two reloads. Configuration
validation alone skips the transport reset at the end of `ApplyConfig`.

```sh
go test -mod=readonly -p 2 -race -count=5 -run '^TestReset(Handoff|Publication)' ./dns ./component/resolver
go test -mod=readonly -p 2 -race -count=5 -run 'NetworkChange' ./adapter/provider ./hub/route
go test -mod=readonly -p 2 -count=1 -run '^TestDNSFlush' ./dns ./hub/route
go test -mod=readonly -p 2 -tags with_gvisor -count=1 -run '^TestDNSFlush' ./dns ./hub/route
go test -mod=readonly -p 2 -race -count=5 -run '^TestDNSFlush' ./dns ./hub/route
```
