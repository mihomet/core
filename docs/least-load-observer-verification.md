# leastLoad observer: stage 2 verification

Task date: 2026-12-11. Status: stage 2 implemented and verified locally. The
final runner completed at 2026-12-11 23:59 Asia/Yekaterinburg (18:59 UTC).
No runtime strategy, YAML, capability or application integration is exposed.

## Supported measurement contract

The Go-only `provider.RegisterLeastLoadObserver` registration explicitly selects
`Cadence: provider.LeastLoadBoundedBurst`. Ordinary configs create no observer
registration, windows or extra requests. The owner is the existing provider
health-check pipeline, which owns one scheduler and one shared ten-request
budget; groups do not own loops or detached probe tasks.

Accepted policy bounds are explicit: interval 10 seconds–1 hour, sampling
1–64, timeout >0 and <=5 minutes, HEAD only (an empty method normalizes to HEAD), unified-delay off, no direct
connectivity probe, HTTP(S) URL <=2048 bytes and <=28 HTTP status ranges within
100–599. Empty expected-status accepts every response status, as the pinned
Xray HEAD path actually does (including 503); it is not an implicit 204 policy.
GET/body measurement, other methods, connectivity probing, invalid
zero interval/sampling/timeout values, overflow and requests for an exact-Xray transport contract are
rejected. The cadence discriminator is deliberate: bounded-burst cannot be
silently treated as lossless transport compatibility.

A provider accepts at most four distinct full policies, 64 registration leases
and 256 current nodes per policy. Identical policies share collection, but
independent leases can close separately. At most 65 events per node are pending
in an initial round (one immediate plus up to 64 jittered samples), or 64 in
later rounds. At maximum, one provider holds 65,536 sample slots and 66,560
initial pending events. Node/event slices are preallocated to those limits.
Refresh is serialized: while joining one retired generation, at most one new
and one retired generation's windows/events can remain reachable (131,072
sample slots and 133,120 event slots for four maximum-sized policies), plus
bounded worker and registration state. Unregister/close drop window/event
references explicitly and join the workers. There are at most ten in-flight
raw/legacy requests combined and one scheduler timer; raw response headers are capped at 32 KiB,
requests have caller-owned deadlines, HEAD bodies are not consumed, and idle
HTTP transports/sockets close per measurement. Cancellation reaches both proxy
dial and HTTP I/O; a running socket-close context callback is joined before the
probe returns. These are per-provider limits;
a future runtime strategy must additionally budget across all providers.

Raw durations remain nanoseconds through measurement and statistics. Snapshots
contain copied value statistics and an explicit proxy instance/generation;
only their Xray-compatible Delay field is truncated to integer milliseconds.
The mathematical model receives another copy, never observer window storage.
An observer window retains the most recent `sampling` completion results and
expires a sample only when `now - completion > 2*interval*sampling`: equality
is valid. Failures count in All/Fail but never RTT averages or population
variance. A single success gets integer `average/2` deviation. Alive means
All > Fail. Successful zero RTT is ignored, matching Xray `doCheck`'s `>0`
check; negative or greater-than-timeout successful values stop the stream with
an error. Representable window multiplication is checked before allocation;
policy bounds also prevent duration-sum overflow. Time moving backwards is
excluded from a snapshot; production clocks retain Go's monotonic component.

## Mapping to the pinned Xray scheduler

Pinned source: Xray v26.10.31
`a4a3dff5b20c2faae567b742c172c7b95e75c083`, particularly
`app/observatory/burst/{healthping.go,healthping_result.go,ping.go}`.
Mihomo v1.19.34 is
`0455d0d28c4526937380505153e65a843d8612e8`.

For accepted non-lazy finite policies, the initial immediate one-sample check,
concurrent initial scheduled round, `interval*sampling` period, independent
uniform integer-nanosecond jitter in `[0, period)`, sample capacity and
`2*period` validity follow Xray. `StartScheduler` starts its scheduled `doCheck`
before waiting on the first ticker event; it does not defer that first burst by
a period. The shared sequence exercises actual StartScheduler/Check/doCheck/
PutResult/Get and Observer.createResult with one node, a 10-second interval,
sampling=2, initial jitter at 1/19 seconds, the next round at 20 seconds and
jitter at 22/28 seconds. All six snapshots, five probe outcomes, pending timers,
raw statistics, Alive and Delay are compared with Mihomo's scheduler. Default Xray values (interval 1 minute,
sampling 10, timeout 5 seconds, HEAD) are representable after explicit
normalization by a future converter. This registration requires explicit
positive values and does not silently apply Xray defaults/clamps. Lazy mode
is an intentional native extension: it pauses after an unused period and
Touch schedules an immediate warmup plus the next burst.

When the provider's ten-request shared budget saturates, due events queue in
the bounded event slice, and are canceled/discarded on the next round instead
of spawning one goroutine/timer per sample. This changes actual start times
and possibly retained results compared with Xray's unbounded concurrent
timers. New rounds cancel queued/in-flight previous-round requests; unlike
pinned Xray's ping client tied to its parent context, cancellation reaches
HTTP sockets and the close waits for completion. Mihomo also assigns the
one-time warmup to its first round; Xray's initial Check instead uses the parent
context and may survive several scheduled rounds. Thus finite policies map
cadence/statistics precisely when no budget contention delays a due event, no
probe survives a round boundary and the same ordered completion outcomes and
monotonic times are supplied. Concurrent equal-time completions have no ordering
guarantee in either implementation. A late wake-up preserves the ticker anchor
but starts the current round's jitter at actual wake time. Policies with timeout
longer than the period are accepted as bounded-burst and remain explicitly
outside an exact-Xray cancellation mapping.

HTTP measurements reuse Mihomo's existing proxy dial path, TLS/custom-CA
configuration and transport. Pinned Xray uses its tagged dispatcher, default
TLS and navigation headers, disables keep-alive and starts measurement just
before client.Do. Mihomo starts before its explicit proxy dial. HEAD permits
no body measurement; status ranges can intentionally differ from Xray's
any-status behavior. Raw requests have an independent policy timeout and a
32-KiB response-header bound; HTTPS additionally retains Mihomo's 10-second
TLS handshake timeout. These transport/header/status/timeout differences and
saturation are explicit remaining gates for any claim of exact imported Xray
measurement equivalence, even when cadence and statistics match. No converter
or capability currently claims that equivalence.

## Isolation and teardown

Windows are not keyed by URL or proxy name. Full policy identity includes
URL, cadence, method, status ranges, interval, sampling, timeout, lazy,
unified-delay and connectivity. Status ranges are copied/canonicalized.
Provider refresh creates new generations even for the same name or retained
proxy pointer, cancels/joins the prior generation and removes old histories.
An oversized or unsupported refresh errors rather than silently truncating
or falling back to uint16 history. Removal to zero nodes clears windows and
leaves no observer timer. Manual and ordinary URLTest never publish samples
into observer windows, and raw tests never write legacy histories.

The reviewed ApplyConfig path serializes config changes with executor.mux,
suspends the tunnel, calls tunnel.UpdateProxies, then provider Initial, and
requests GC. UpdateProxies previously replaced maps without Close; the
patch now closes retired provider instances outside configMux after publishing
new maps. Retained instances are kept even if their map key changes. Existing
provider Close cancels health-check contexts, timers, queued events and waits
for all owned scheduler/probe work. Shutdown takes the same executor mutex and also retires providers. Finalizers
remain a last resort, not the reload cancellation mechanism. The base provider serializes refreshes and marks itself closed before closing
the health pipeline. Fetcher refresh callbacks after close cannot restart
health checks. Fetcher's own unrelated
background lifecycle is not redesigned by this stage.

## Verification evidence

The final command was executed in `codex/core-leastload-model`, starting from
`3cd664ab08acf2cefdf7cd534cd3e588563a2e0e`:

```bash
set -o pipefail
OBSERVER_WORK_PARENT=/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work \
OBSERVER_KEEP_WORK=1 \
OBSERVER_XRAY_GOROOT=/usr/lib/go \
OBSERVER_XRAY_GOMODCACHE=/home/misha/go/pkg/mod \
OBSERVER_XRAY_GOCACHE=/home/misha/.cache/go-build \
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  ./core-build/test-leastload-observer.sh \
  /tmp/mihomo-upstream-1.19.34 /tmp/xray-core-26.10.31 \
  2>&1 | tee /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/observer-8027nj67/observer-verification-final.log
```

Exit status: **0**. One outer lock owns the entire run; children do not reacquire
it. Both containers use `--cpus=2 --memory=3g`, `GOMAXPROCS=2`,
`GOMEMLIMIT=2GiB` and `GOFLAGS=-p=2`. The Mihomo container uses Go 1.26.
The separate Xray container uses the installed Go 1.27 GOROOT mounted read-only;
its module/cache paths are separate from Mihomo's. No Xray dependency or
clock seam enters the production patch.

The runner exports clean pinned Git objects, checks/applies the canonical
patch, and executes these commands sequentially:

```bash
go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -coverprofile=/work/observer.cover \
  -run '^(TestLeastLoadObserver|TestHealthCheck|TestProviderReload)' \
  ./adapter/provider ./adapter ./adapter/outboundgroup ./tunnel

go test -mod=readonly -p 2 -race -count=1 -timeout 120s \
  -run '^(TestLeastLoadObserver|TestHealthCheck|TestProviderReload)' \
  ./adapter/provider ./adapter ./adapter/outboundgroup ./tunnel

go vet -mod=readonly -p 2 \
  ./adapter/provider ./adapter ./adapter/outboundgroup ./tunnel ./hub/executor

# In the independent instrumented pinned Xray archive:
/usr/lib/go/bin/go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run '^TestMihometObserver' ./app/observatory/burst
```

All 28 named Mihomo tests and their subtests passed; race passed in all four
packages, and vet exited 0. The three named Xray reference tests passed:
16 shared statistics vectors, initial plus two actual scheduler rounds and
real loopback HEAD/503 measurement. The deterministic sequence supplies only
clock/RNG/measurement-client seams; Xray's scheduling, collection, ring,
statistics and Observer.createResult implementations remain its own. It is
not live tagged-dispatcher or transport equivalence evidence. The Xray files
executed in the final archive were compared byte-for-byte with the reference
bridge/tests saved in this repository.

| Package | Ordinary result | Race result |
| --- | --- | --- |
| `adapter/provider` | PASS, 0.023 s | PASS, 1.057 s |
| `adapter` | PASS, 0.038 s | PASS, 1.263 s |
| `adapter/outboundgroup` | PASS, 0.011 s | PASS, 1.018 s |
| `tunnel` | PASS, 0.026 s | PASS, 1.132 s |
| Xray `app/observatory/burst` | PASS, 0.012 s | Not requested |

The final ordinary coverprofile reports 35/35 statements for statistics,
62/62 for scheduling, 83/85 for observer registration/snapshots/lifecycle,
21/22 for policy validation, 168/198 for the shared health-check pipeline and
5/5 for snapshot-to-model conversion. These are focused-file results, not
whole-core coverage. The real-clock wrapper has no isolated coverage counter
in this package profile; production-clock cancellation is instead exercised
through the tunnel loopback reload test.

Tests cover precise sub-millisecond and >uint16-millisecond data, empty/one/many
samples, integer-average population deviation, replacement, strict expiry
including equality/+1 ns, all/partial failures, last-failure liveness, ignored
zero success, backward clock exclusion and overflowing validity. Policy tests
cover minimum/maximum finite values, status canonicalization, invalid modes,
limits, copied input ranges and independent duplicate leases. Observer tests
exercise zero/one/32/256 nodes, oversize and unsupported refresh, same-name
replacement, removal, lazy pause/wakeup, active sampling versus snapshots,
refresh versus concurrent provider close, and real HTTP cancellation on reload.

The saturation regression keeps ten probes occupied across a round boundary,
checks replacement of the old 86-event queue by the next 64 events, and verifies
that even a late successful return after cancellation cannot enter any window.
It and three policy/clock edge regressions additionally passed ordinary and
`-race -count=10` under a separate single outer lock before the final runner:

```bash
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  docker run --rm --init --cpus=2 --memory=3g \
  -v /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/observer-8027nj67/mihomo:/work/mihomo \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
    -run "^TestLeastLoadObserver(SaturatedRound|AcceptedPolicyBoundaries|SnapshotExcludesFutureClock|RejectsUnsupportedPolicies)" ./adapter/provider
  go test -mod=readonly -p 2 -race -count=10 -timeout 120s \
    -run "^TestLeastLoadObserver(SaturatedRound|AcceptedPolicyBoundaries|SnapshotExcludesFutureClock|RejectsUnsupportedPolicies)" ./adapter/provider
  '
```

Legacy regressions exercise default/provider interval retention, idle/lazy
request counts, shared ten-request admission, histories/alive and
expected-status behavior, unified-delay's second HEAD, retaining the first
successful response after a failed second request, and separate raw-only
response-header limits. Raw regressions also cancel during proxy dial and
HTTP I/O, reject deadline-free requests, and verify no legacy history writes.
The expected warning logged when the legacy second HEAD fails is deliberate
test output. An earlier race run exposed a relative-timer fake-clock arm race;
absolute deadlines and `TestHealthCheckAbsoluteDeadlineSurvivesAdvanceDuringTimerArm`
fixed it. Both subsequent full observer runners passed.

Final fresh archive:
`/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/mihomet-observer.WcBRPc`.
`git apply --check` and `git apply` succeeded. All **37** patched paths from that
archive match the development source byte-for-byte, including all 19 stage-2
paths. The prior patch remains an exact **94,983-byte prefix**, SHA-256
`21f137cedb74316bad61c1dc4477fd32710184b7868d3cc5f2d03f9ff205fe2e`.
Final canonical patch: **192,906 bytes**, SHA-256
`6e1dcdfe7e70458e38671400741e829f06d4648265ac8bb8bfa29a5b5d9732a6`.
The coordinator independently checked this same patch against a clean archive;
its receipt is `core-observer-candidate-patch-review.json` beside the task.

`gofmt -l` produced no paths for stage-2/reference Go inputs; `bash -n` passed.
Source `git diff --check` and docs/runner `git diff --check` passed. For the
outer repository's text patch, use
`git -c core.whitespace=-blank-at-eol,-space-before-tab diff --check`:
ordinary outer whitespace checks otherwise flag the unified diff's required
blank/context prefixes. No source whitespace check is disabled.

All heavy Go/race/reference processes from this stage have exited, their
containers were removed by `--rm`, and their owning flock released the shared
lock. Other threads' later Gradle/render owners are independent of this run.

## Remaining gates

No parser strategy, random per-connection selection, fallback graph, API/REST
capabilities, converter, Android build or runtime certification is part of
this stage. A later strategy must budget registrations across providers,
handle observer errors explicitly, select/validate its exact supported policy
subset, own registration leases and verify reload behavior after full wiring.
No completed ML-DSA or stage-1 suites were restarted.
