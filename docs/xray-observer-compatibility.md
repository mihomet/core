# Xray observatory compatibility — stage 5

Stage 5 is **in progress**, from accepted core commit
`82de8e39d1784a524c4c229195e67830eadc8290`. The first tested checkpoint
implements the measurement path, owned scheduling and named native observers.
It does not complete the assigned stage, advertise a new capability yet, or
qualify a lossless imported Xray profile. Existing bounded-burst revision 1
remains a separate unchanged contract.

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
Combining these reservations with the old native per-config sample budget is
still an open source-level gate for this stage.

One named observatory owns one existing HealthCheck pipeline. Multiple
balancers take leases on that owner; their prefix selectors are independent of
its subject prefixes. Source providers publish membership changes through an
owned subscription. Refresh cancels and joins the old generation before the
new pipeline generation starts. Histories do not cross proxy replacements,
even if names are reused. A refresh deliberately resets the aggregate observer
generation; it does not promise Xray's weaker dynamic-manager retention quirks.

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

This checkpoint implements the following strict schema; capability negotiation
for it is still an open stage-5 gate. No client converter is enabled.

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
defaults/clamps, initial+two-round vectors, and 72 concurrent fired probes with
warmup retained across round cancellation. Real native basic and burst HTTP
observations drive parsed arbitrary-label/cost/baseline and fallback TCP/UDP
admissions. Old observer/runtime/DNS regression tests remain green.

The original independent constructor-refresh regression is preserved exactly:
SHA-256 `19959609a32ec55ba6dccc6bb37475bda66f079497d10aa2ee5bb0846a09b8b0`.
The fix reads owner.err once under owner.mu and closes after unlocking. That
original test passed both ordinary and race count=3 in this clean runner; the
coordinator independently confirmed the same fix on its own source snapshot.
The original failure, origin and independent after-result are retained in the
output corpus. No repeated narrow-only rerun is required for these input bytes.

## Remaining source-level work before stage completion

- Finish the unified old/new per-config resource reservation and retirement
  accounting, including failure cleanup/reuse and overlapping refresh cases.
- Complete the new mode's shared reference fixtures/cadence comparisons,
  lifecycle/removal/reload/DNS cases and boundary/admission coverage required
  by core-stage5.md; checkpoint tests do not substitute for that final audit.
- Add the new capability ID/revision and exact source/evidence mapping,
  preserving old native bounded-burst revision 1. Verify executable discovery
  and strict requirements for the selected binary.
- Finish a clean final canonical application, source hashes, tested commits,
  docs and output bundle. Keep the full stage goal active until verified.

Complete upstream suites, Android API26 cross-builds for all three ABIs,
standalone emulator executables, actual bundled/root-updated binary client
preflight, TUN/TProxy integration and release/signing are separate mandatory
gates after source-level acceptance. App/pin/release/phone are untouched.
