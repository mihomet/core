# Xray observatory compatibility — stage 5

Stage 5's assigned **source-level scope is implemented and verified**, from
accepted core commit `82de8e39d1784a524c4c229195e67830eadc8290`. The final result
adds finite pinned-Xray basic/burst measurements and shared native observers,
with actual reference/runtime/lifecycle/graph/capability evidence below. Existing
bounded-burst revision 1 remains a separate contract. This is not a lossless
import claim or an Android/client/release qualification.

## Source and measurement contract

The source reference is Xray v26.10.31,
`a4a3dff5b20c2faae567b742c172c7b95e75c083`. The runner archives this exact
commit. It calls actual private `Observer.probe`, burst `newPingClient` /
`MeasureDelay`, `NewHealthPing`, `StartScheduler`, `doCheck`, ring statistics
and `Observer.createResult`. HTTP methods are not replaced in the reference.
Only scheduling clock/RNG/probe seams isolate long-running cadence tests.

| Behavior | Basic | Burst |
| --- | --- | --- |
| HTTP method | GET | HEAD default; explicit HEAD/GET |
| Successful status | Any received HTTP status | Any received HTTP status |
| Redirect | Return first response | Return first response |
| Body timing | Close without draining | GET drains to EOF; HEAD does not |
| RTT boundary | Before construction/navigation headers through body close | Immediately before Do through drain/close |
| TLS and CA | Standard Go verification/system roots | Standard Go verification/system roots |
| Request timeout | 5 seconds | Configured; nonpositive defaults to 5 seconds |
| TLS handshake timeout | 5 seconds | No separate proxy TLS timeout, as pinned Xray |
| Keepalive | Normal transport defaults | Disabled |
| History | Latest Alive and integer-millisecond delay | Raw durations, sampling ring, success-only population statistics |

Navigation headers are the pinned `common/utils/browser.go` implementation,
including CPU-seeded anchored browser identity/client hints. Its MPL-2.0
license and exact source hash are retained under
`adapter/provider/internal/xrayheaders`. The two binaries need not produce
identical randomly generated browser version bytes. Both execute that source
policy; tests assert navigation semantics and actual received headers.

Observations never use legacy URLTest history, expected-status filtering,
unified-delay, Mihomo custom HTTP TLS roots or client fingerprints. TLS of the
underlying proxy protocol remains a distinct proxy/converter qualification.
Go versions and platform CA stores also remain explicit deployment inputs.

## Cadence, finite admission and ownership

Basic serial mode sorts opaque names and waits the interval after each probe
finishes; concurrency mode launches the selected subjects and waits for the
whole batch, then the interval. Interval zero defaults to 10 seconds. Basic
has no sampling/connectivity fields. Latest failures use delay 99999999;
the model receives basic observations without burst statistics.

Burst interval zero defaults to one minute; other values below 10 seconds
clamp to 10 seconds. Nonpositive sampling defaults to 10 and nonpositive
timeout to 5 seconds. The initial one-time check is independent of the
immediately scheduled jittered round. Each sample draws jitter in
`[0, interval * sampling)`. Swapping rounds discards pending events and late
scheduled results without canceling fired requests or the independent warmup.
The existing raw-duration ring uses validity `2 * interval * sampling`, with
expiry equality retained. Failure contributes to the ratio; one success has
deviation average/2. Unobserved/expired windows are not alive.

New Xray policies have at most 256 subjects, 64 prefixes, 64 samples, a
one-hour normalized interval and five-minute request timeout. A named registry
has at most four declarations, sixteen provider sources and 64 leases per
observer. The registry admits at most 8192 conservatively reserved requests
and 65536 sample slots. For burst, a reservation is
`maxNodes * (1 + sampling * (ceil(requestLifetime / period) + 2))`, including
warmup and collector edges; connectivity doubles requestLifetime. Accepted
probes do not queue behind the old ten legacy workers. Violating a request
lifetime invariant fails the stream explicitly instead of changing cadence.
These reservations share the accepted old native per-config sample budget.
Reservation release follows the last observer retirement; partial parser failures
and full budget reuse are covered by executable source tests. Basic intervals
below one second are rejected as outside the finite request-rate domain.

One named observatory owns one existing HealthCheck pipeline. Multiple
balancers take leases on that owner; their prefix selectors are independent of
its subject prefixes. Source providers publish membership changes through an
owned subscription. Refresh cancels and joins the old generation before the
new pipeline generation starts. Histories do not cross proxy replacements,
even if names are reused. A selected identity change resets the aggregate observer generation; a no-op
or excluded provider refresh preserves its schedule, generation and history.
Dynamic identity replacement deliberately uses stricter generation retirement
than Xray's manager retention quirks; it is not a claim of identical arbitrary
dynamic-manager behavior.

An internal provider joins the existing executor `loadProvider` and provider
retirement paths, so parsing creates no measurement requests. It is excluded
from include-all inputs and cannot be supplied as a normal user provider.
Last-lease removal closes the observation owner, detaches subscriptions, stops
timers and cancels/joins workers, including when source providers survive.
HTTP transport dials have owned cancellation and a join; a returned client
timeout cannot leave an unowned dial running. Downstream closes failed GET
bodies and joins teardown more strictly than pinned Xray's leak/cancellation
quirks. Cancellation simultaneous with a result has no cross-runtime ordering
guarantee; comparisons release late results after the old collector exits.

## Current native schema

The strict schema uses capability
`mihomet.least-load.xray-observatory-finite`, exact revision 1. It does not change
`mihomet.least-load.native-bounded-burst`, revision 1. No client converter is
enabled. The final source/binary binding and graph followup passed the gates
recorded below; client qualification remains separate.

```yaml
xray-observatories:
  common-observer:
    mode: burst
    subject-selector: ["opaque/", "service/"]
    max-nodes: 32
    ping-config:
      destination: http://127.0.0.1:8080/check
      interval: 10s
      sampling: 2
      timeout: 5s
      http-method: GET
proxy-groups:
  - name: arbitrary-balancer-label
    type: load-balance
    strategy: least-load
    fallback: explicit-backup
    least-load:
      observatory: common-observer
      selector: ["service/selected/", "opaque/"]
      costs:
        - match: "service/"
          value: 0.01
      expected: 1
      baselines: [20ms]
```

Basic instead accepts `probe-url`, `probe-interval`, and
`enable-concurrency`; it rejects ping-config. Burst requires ping-config
(an empty map requests Xray's constructor defaults), and rejects basic fields.
Malformed/unknown/null/aliased/duplicate/unsupported fields and unsafe
programmatic yaml.Node shapes return errors before resource construction.
A named observer reference conflicts with inline bounded-burst observer,
proxies/use/include-all and regex group filters: its balancer `selector` is a
prefix set. Costs, expected, baselines, max-rtt, failure-ratio, explicit
fallback and TCP/UDP admissions continue to use the accepted runtime/model.

Direct connectivity has a tested **core-only** routing/protect interface. It
runs only after proxy failure; a failed connectivity check contributes no
sample, while success records the proxy failure. It follows redirects like
pinned Xray's direct client. Every dial must pass through the supplied protected
route. No implicit net.Dialer/DIRECT bypass exists. Public parsing rejects
connectivity because the client has no qualified hook. Environment HTTP proxy
redirection/global default-transport mutation is not part of that hook contract.
Actual Android VPN/TProxy routing integration remains mandatory before its
capability may be exposed.

## Checkpoint 1 evidence (2026-12-12)

The checkpoint canonical patch is 442443 bytes, SHA-256
`57e0feae0e4625abbf3cd7cc3df139ad21ac9a8ab69334e6f9c13bc3bde9287a`.
The accepted 317723-byte prefix is exact, SHA-256
`5d77bb778f5cb9784854cee4b48fd5cc55e7463167f6f26cc537b192a5d605a8`.
Fresh archive/apply and per-path SHA comparison passed against the executed
source. Full details are in checkpoint-001-verification.json in the saved
checkpoint output bundle.

Executed command (one outer shared lock):

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/xray-observer-5b7j7g07/run-clean-checkpoint.sh
```

The wrapper sets XRAY_OBSERVER_GOROOT=/usr/lib/go, the existing Xray host
module/build caches, KEEP_WORK=1, and calls:

```sh
./core-build/test-xray-observer.sh \
  /tmp/mihomo-upstream-1.19.34 /tmp/xray-core-26.10.31
```

Exit 0. Containers use network=none, 2 CPUs, 3 GiB, GOMAXPROCS=2,
GOMEMLIMIT=2GiB and Go -p 2. The runner records actual package/filter commands.
It passed affected ordinary checks, new observer/native race count=3 and vet;
pinned HTTP/HTTPS/status/redirect/navigation headers/body/default CA/request
and TLS timeout cases; pinned basic serial/concurrent/latest behavior; burst
defaults/clamps, initial+two-round vectors and a 72-fired-probe scheduler-seam
check. That early seam alone did not establish reachable real-timeout warmup;
the later corrected timeout45s/period20s comparison is recorded below. Real
native basic and burst HTTP observations drive parsed arbitrary-label/cost/baseline and fallback TCP/UDP
admissions. Old observer/runtime/DNS regression tests remain green.

The original independent constructor-refresh regression is preserved exactly:
SHA-256 `19959609a32ec55ba6dccc6bb37475bda66f079497d10aa2ee5bb0846a09b8b0`.
The fix reads owner.err once under owner.mu and closes after unlocking. That
original test passed both ordinary and race count=3 in this clean runner; the
coordinator independently confirmed the same fix on its own source snapshot.
The original failure, origin and independent after-result are retained in the
output corpus. No repeated narrow-only rerun is required for these input bytes.

## Final stage-5 source verification (2026-12-12)

The final source-level result is **PASS**. Canonical patch: **566235 bytes**,
SHA-256 `bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735`. Its accepted 317723-byte stage-4 prefix and tested
442443-byte checkpoint prefix are unchanged. A fresh pinned Mihomo archive
passes `git apply --check` and apply; every one of **89 patched paths**
matches the executed source byte-for-byte before and after tests/build. The
final Linux/amd64 executable is **71911091 bytes**, SHA-256
`9ec569ce35cf2826a43710115355cda3ba36867952d8a8f9a128cd592ab11570`. It is an unsigned local host test artifact, without an app pin
or release.

The final runner command was:

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/xray-observer-5b7j7g07/run-stage5-final.sh
```

It formats and freezes the scratch delta, appends it to the checkpoint prefix,
then invokes the repository runner with `XRAY_OBSERVER_SCOPE=lifecycle`,
`XRAY_OBSERVER_REFERENCE=0`, `XRAY_OBSERVER_BUILD=1` and an expected-source
path for exact per-file comparison. Actual Go commands are:

```sh
# Sequential network=none golang:1.26 containers, 2 CPU / 3 GiB.
# GOMAXPROCS=2 GOMEMLIMIT=2GiB GOFLAGS=-p=2 GOTOOLCHAIN=local.
go test -mod=readonly -p 2 -count=1 -timeout 180s -v \
  -run "$TEST_FILTER" ./constant ./adapter ./adapter/provider \
  ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route
go test -mod=readonly -p 2 -race -count=3 -timeout 180s \
  -run "$TEST_FILTER" ./constant ./adapter ./adapter/provider \
  ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route
go vet -mod=readonly -p 2 . ./constant ./adapter ./adapter/provider \
  ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel \
  ./hub/route ./hub/executor
go build -mod=readonly -p 2 -trimpath -buildvcs=false \
  -ldflags '-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe' \
  -o /work/bin/observatory .
```

The final ordinary run passes **107 top-level tests**, with subtests; all eight
affected packages also pass race count=3. `TEST_FILTER` includes XrayObserver/XrayNative/XrayDialer/CoordinatorXray,
HealthCheck, LeastLoadObserver/LeastLoadRuntime/ProviderReload and capability
cases. This reruns affected shared lifecycle/legacy checks after changing the
common replacement helper. Unchanged HTTP/TLS real-timeout and pinned-reference
suites are reused by exact source/fixture digests; the checkpoint log and
`refresh-warmup.log` retain their actual successful commands/results. The latter
compares a reachable 45-second timeout against a 20-second burst period for
24 subjects, with 72 fired requests and cross-round warmup/late-result checks.
Both new scheduler and actual pinned scheduler exercise the same initial and
two-round ring vectors. Transport reuse is bound specifically to checkpoint001:
`xray_measurement.go` SHA-256
`b35621764eb162f2036e4e9107bf7478dd145441a3b21a450fed0e743eb96944`.
The earlier foundation transport had different bytes; its result alone is not
the reuse proof. The independent HTTP-lineage receipt verifies all six unchanged
transport/fixture/header/license files against the successful checkpoint. No full upstream or unchanged ML-DSA suites are claimed.

| Requirement | Executed evidence |
| --- | --- |
| HTTP/HTTPS methods, navigation headers, any status, no redirect, body/EOF timing, default/untrusted/trusted CA, request and TLS timeouts | Shared HTTP contract corpus calls downstream measurement and actual pinned private HTTP methods via tagged localhost relay; `clean-checkpoint-001.log`, checkpoint001 source digests and independent HTTP-lineage receipt. |
| Basic sorted serial/concurrent batch cadence, latest integer delay, burst defaults/clamps/jitter/initial/warmup/window/saturation | Actual pinned background/doCheck and downstream fake-clock comparisons; initial+two-round vectors; reachable long-timeout reference in `refresh-warmup.log`; final observer tests. |
| Independent subject/balancer prefixes, overlapping leases, arbitrary labels, costs/expected/baselines/fallback/TCP/UDP/DNS | Parsed real native groups and HTTP observations, real localhost TCP/UDP echo and actual DNSDialer mixed L3/L7 route pinning in final tests. |
| Bounded admission, combined old/new sample budgets and retirement | Strict schema/conflict/default/limit and programmatic-node checks; request reservations; budget failure cleanup/reuse; zero/one/overflow/recovery; final parser/runtime cases. |
| Connectivity ownership | Core-only protected loopback route, proxy-failure/network-good/network-bad accounting; no implicit direct dial; nonempty public connectivity remains an admission error. |
| Constructor, excluded provider no-op, refresh/remove/reload/shutdown | Original independent regressions, final ordinary/race count=3, real inflight HTTP cancellation and actual executable `/configs` reload removal; source/constructor memberships and timers joined. |
| Subject/group/fallback/dialer graph and refresh safety | Original actual parser probe unchanged; mixed/shared/deep DAG controls; real provider SideUpdate with shared native groups, graph errors before fallback TCP/UDP; dependency-only refresh and guarded publication-before-callback test; actual by-name TCP/UDP recursion control. |
| Final capability and executable binding | Final canonical build used by 30 actual old/accepted/new YAML rows, early CLI, exact-revision rejection, two authenticated controllers with CLI=REST, held-fd launch/path replacement and mapped process executable identity, actual observer reload; all owned subprocesses joined. |

The matrix's same-version replacement sequence is **true, false, false, true**.
Pinned old still silently accepts required-only/future/unused observer YAML.
Accepted stage 4 lacks the new ID. Required YAML never substitutes for checking
the executable actually selected. The host harness demonstrates held-file and
mapped-image identity; actual Android client installation/preflight is a later
gate.

Five original independent regressions are preserved byte-for-byte in both the
patched source and runner corpus:

- Constructor refresh: `19959609a32ec55ba6dccc6bb37475bda66f079497d10aa2ee5bb0846a09b8b0`.
- Excluded-provider refresh: `755aa8d37d843edcb37b2fe0b7468b2831391c95d99314f27b54ac56675531e6`.
- Named subject/dialer cycle: `a41e6bc97ac96f5e96009a1c0898ad244c880580098b96c3a5626a414653751c`.
- Admission before membership callback: `05a0a93faae576b66547d923d327275fe1215c487eccf40fe8fa788c9bc8c374`.
- Coherent two-source publication: `3a72e938d6ba0b21b0e7f4886f1aaede30e3d1cc4f83e5faf04e4e1c46a113e6`.

The graph uses actual adapter vertices, provider publications and immutable
native selector/fallback definitions. It checks at most 8192 vertices and 32768
edges and returns an explicit error on exhaustion. Source snapshots are bounded
to 8192 entries per provider for this graph contract. Cycles and missing/retired
dialer targets fail before static activation; refresh errors park sampling,
cancel/join its invalidated generation and forbid fallback admission. Valid
membership recovery resets/wakes the generation. No-op/excluded changes keep
history. Publication revisions bind snapshots and scheduling to the composition
already applied by the owner, covering the publish-before-callback interval.
Actual dialer contexts independently reject recursive reentry and more than
8192 dialer hops, protecting a route changed after the last graph check. Closed
native groups retire their graph edges without taking recursive runtime locks.

A race test exposed the recovery publication gap during this followup; it was
fixed in the production stream-publication contract, with a deterministic test
holding the actual membership callback after actual provider publication. The
first local runtime fixture also passed a nil provider map to ParseProxyGroup;
that fixture was corrected. An interim wrapper was edited before it had fully exited and returned 127
after its successful narrow ordinary/race commands; its log is retained. The
final wrapper stays immutable through execution. Earlier failed attempts do not
count as successful gates. Final green commands execute the final source bytes.

The first final runner passed ordinary tests but stopped in race tests before
vet/build: a vector assertion could advance time before a same-value sample was
committed, and concurrent group parsing could read a joining membership. The
vector now requires zero inflight probes and an armed timer, without extending
its timeout. Parser selection validation joins an applying generation and double-collects
actual immutable provider snapshots with monotonic revisions, covering the gap
before a callback enters the owner. Equal revisions prove a coherent source
composition existed between the two passes. It permits at most four passes;
continued contention returns the typed `XrayPublicationError` before activation.
No generic parser errors are suppressed. Runtime snapshots and route admission
continue to fail closed while refresh joins. The new deterministic basic/burst regression checks current
fallback collisions and recovery; the reload race also requires both modes to
recover the exact current adapter and admit TCP/UDP after writers finish.

An actual by-name TCP/UDP reload probe additionally reproduced a global proxy-map
publication data race. Both public getters now use the existing atomic typed
snapshot; metadata resolution takes one such snapshot, while rule matching keeps
its existing config lock. This avoids recursively taking the routing read lock
when a writer is queued. Actual by-name lookup/reload and queued-writer controls
are in the final race corpus. The unchanged independent pre-callback probe first reproduced false admission
for both basic and burst. After the correction both original probes pass,
including the two-source move where the fallback remains selected throughout
validation. A separate actual four-provider publication test exhausts all four
passes, requires the typed refusal, then requires stable positive admission.
Failed final/followup commands and exact before source hashes are retained;
they are not counted as PASS gates.

## Explicit finite domain and separate mandatory gates

The supported finite mapping is the documented basic/burst schema, HTTP policy,
selector sharing and model above. Basic intervals below one second, more than
four observers/256 subjects/64 prefixes/64 sampling, normalized intervals above
one hour, timeouts above five minutes, excessive request/sample/graph budgets,
unsupported methods/custom probe TLS/status/unified-delay fields and conflicting
native mappings are explicit errors. Nonempty public connectivity is gated. Refresh
identity replacement intentionally cancels/joins and resets aggregate history;
Xray manager retention/leak/cancellation quirks are not a promised equivalence.
Go/platform trust stores, CPU-anchored browser-version bytes and underlying
outbound protocol/transport translation remain deployment inputs. A new feature
bit cannot certify them or invent missing profile relationships.

Complete upstream suites; Android API26 cross-builds for all three ABIs;
standalone emulator executables; actual client preflight for bundled/root-updated
and replaced executables; TUN/TProxy/protect integration; and release/signing
remain separate mandatory gates. No app, pin, release, physical phone, external
VPN or retired smoke harness was changed or used. All owned final Go, Docker,
build, HTTP/controller and reference processes finished; the final outer flock
returned and released its ownership. Other threads may acquire the shared lock
independently.
