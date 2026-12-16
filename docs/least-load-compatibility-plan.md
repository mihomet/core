# Xray leastLoad: next downstream core stage

Status: the pure model, native bounded-burst runtime and separate finite pinned-Xray
observatory/runtime contract are implemented and verified locally in the canonical
patch. Executable capability discovery distinguishes their revision-1 contracts.
Unrestricted lossless profile import, Android and application integration remain
gated. No app converter, subscription, core pin or release changes belong to this
stage.

## Pinned reference and evidence

- Xray `v26.10.31`, commit `a4a3dff5b20c2faae567b742c172c7b95e75c083`:
  `app/router/strategy_leastload.go`, `weight.go`, `balancing.go`,
  `infra/conf/router_strategy.go`, `app/proxyman/outbound/outbound.go`, and
  `app/observatory/burst/{healthping.go,healthping_result.go,burstobserver.go,ping.go}`.
- Mihomo `v1.19.34`, commit `0455d0d28c4526937380505153e65a843d8612e8`:
  `adapter/outboundgroup/{loadbalance.go,urltest.go,parser.go,groupbase.go}`,
  `adapter/adapter.go`, `adapter/provider/{provider.go,healthcheck.go}`,
  `constant/adapters.go`, `config/utils.go`, `hub/executor/executor.go`, and
  `tunnel/tunnel.go`.
- Orchestrator (Neon) independently reviewed the first fifteen source snapshots
  and sixteen follow-up snapshots. Codex checked the core algorithm and the
  remaining graph/lifecycle definitions against the full pinned trees. Static
  review is not Android runtime or client compatibility evidence.

## Required behavior

A provider's names are opaque. There is no intrinsic `tier` field in the
reviewed Xray balancer configuration. Selector prefixes and explicit weight
rules can refer to any names and any number of nodes. A flat URI list does not
carry missing balancer relationships; the converter must not invent them.

With burst observatory data, leastLoad ranks successful recent measurements by
`RTTDeviation * sqrt(cost)`, then average RTT, failure count, descending sample
count, and tag. It does not rank by the last ping or current traffic load.
One successful sample receives deviation `average / 2`; two or more use
population standard deviation. Failures contribute to the failure ratio, not
RTT averages. Samples expire after `2 * interval * sampling`. Burst liveness
means at least one successful sample in this window, even if the latest failed.
The basic non-burst observer is a separate mode: it supplies its last delay as
both average and deviation; it cannot silently stand in for burst statistics.

`costs` uses the first matching rule. Plain matches are case-sensitive
substrings; regex rules use Go RE2. A positive explicit value wins. Otherwise
Xray extracts the first decimal number from the matched substring, not
arbitrarily from the whole tag; no number means the default cost of one.
Auto-extracted zero is a real edge case and must not be silently replaced by
one. Float32 config values and duration truncation belong in differential tests.

The eligible pool excludes unobserved/dead nodes, nodes at or above `maxRTT`,
and nodes above the configured failure ratio when tolerance is positive.
Tolerance zero disables that ratio filter. With burst data, `maxRTT` compares
Xray's average delay in milliseconds; equality is rejected.

Selection follows Xray's three `baselines`/`expected` modes. A passing baseline
can retain more than `expected` nodes. `expected > eligible count` returns all
eligible nodes before considering baselines. With baselines and expected zero,
no passing baseline yields an empty selection. Each connection chooses
uniformly from the selected pool. Empty selection uses the configured fallback;
it must not quietly select the first member or use DIRECT/COMPATIBLE.
Xray itself returns an error without a fallback; any default-handler behavior
outside its balancer is a separate routing contract, not an inferred Mihomo rule.

## Architecture decision and remaining gates

Prefer `type: load-balance` with a new `strategy: least-load` over a new
AdapterType. This preserves the existing REST type `LoadBalance`. Verify its
JSON and client handling before claiming application compatibility. New YAML
fields still require a capability/version contract, since an older core may
ignore unknown fields.

Reuse provider health-check scheduling where it preserves the required data
and cadence. Do not add a second independent probe loop per group. However,
Neon's smallest proposal of using only `DelayHistoryForTestUrl` is insufficient
for an unrestricted Xray-compatible claim:

- The history is capped at ten entries and stores uint16 milliseconds; Xray's
  statistics use durations and permit a configurable sample count.
- History is keyed by URL, not the balancer's observer settings. Manual probes
  and differing expected-status policies can contribute to that same history.
- `unified-delay` can change the measurement. `AliveForTestUrl` reports only
  the most recent result, unlike Xray's window-based liveness.
- A provider's nonzero check interval is retained by `registerHealthCheckTask`;
  deriving window validity from a different group interval is incorrect.
- Ordinary Mihomo periodic checks do not reproduce Xray burst scheduling.

Before implementing the runtime, choose and test an explicit supported
measurement contract. A restricted native strategy can reject unsupported
sampling/method/observer combinations, but the app must not advertise it as a
lossless conversion for other Xray configurations. Exact burst compatibility
needs bounded observer data at the existing check layer, including its actual
cadence and precision. It must not be approximated by guessing those values.
Direct `connectivity` probes and override APIs remain unsupported until their
VPN/TProxy routing and capability contracts are designed and tested.

Do not introduce a group-owned background loop relying on an uncalled Close.
In pinned upstream, `tunnel.UpdateProxies` only replaces maps under a mutex.
Provider wrappers close health checks through their finalizers, and ApplyConfig
requests GC; that does not give a new group explicit cancellation automatically.
Step 2 below adds explicit retirement and cancellation to these paths. Future
runtime registration must preserve that tested reload contract.

In pinned upstream, `config/utils.go:proxyGroupsDagSort` builds and traverses
only `GroupCommonOption.Proxies`. A runtime fallback to a group must participate
in graph construction, topological traversal and cycle reporting, not just the
parser lookup. Forward references, self-cycles and mixed member/fallback cycles
must work correctly. Keep fallback separate from the candidate pool so its
members are not accidentally selected as ordinary balanced nodes.

## Bounded implementation sequence

1. Add pure weight/filter/sort/selection functions and differential vectors
   from the pinned Xray implementation. No Android or app format change yet.
2. Resolve the observer contract above. Extend the existing check pipeline
   only as necessary; test sample precision, cadence, isolation, bounded memory,
   lazy operation, provider refresh and cancellation before wiring selection.
3. Add the `least-load` strategy inside load-balance, explicit fallback and
   full graph validation. Reject invalid regex, nonfinite weights/durations,
   unsupported observer settings and irrelevant strategy options during parsing.
   Use a distinct failure-ratio field; do not reuse url-test's millisecond
   hysteresis `tolerance` without a documented mapping.
4. Add capability reporting and parse/runtime tests proving old cores cannot
   silently accept unsupported required behavior. Converter integration is a
   separate app change after both bundled and root-updated cores qualify.
5. Run focused/race and complete upstream suites, Android API 26 cross-builds,
   client emulator gates and relevant VPN/TProxy checks before release.

## Step 1 checkpoint (2026-12-11)

The canonical patch now includes unexported helpers and tests in
`adapter/outboundgroup/leastload_model{,_test}.go`, with shared pinned vectors in
`adapter/outboundgroup/testdata/leastload_xray_v26.10.31.json`. The existing
patch header and all previous diffs are retained byte-for-byte.

The model compiles first-match substring/Go RE2 costs, retains float32 explicit
values and auto-extracted zero, scales deviation by sqrt(cost) with nanosecond
truncation, filters observer snapshots, applies all five sort keys and implements
all three expected/baselines modes. Configuration normalization matches the
pinned Xray builder for finite inputs, including baseline order and negative
expected/maxRTT/tolerance handling. The selected pool remains empty when no
observation qualifies or no baseline passes in speed mode.

Inputs are immutable copies of the observer's already-computed Alive flag,
integer-millisecond Delay and optional burst statistics. The helper does not
compute sample windows, infer liveness from the last ping, collect measurements,
choose a random connection target, invoke fallback or register a strategy.
A basic observer explicitly uses delay as both average and deviation with Xray's
1/1 counters; it is not substituted for burst data.

The shared vectors include the pinned weight test and six selection tests,
plus boundary, precision and ordering cases. A separate Xray archive exercises
its actual config builder and existing private selection methods; sample-backed
vectors are also checked against its real burst statistics. No Xray dependency
is added to Mihomo. `core-build/test-leastload-model.sh` reproduces the ordinary,
race and reference checks with sequential, resource-bounded containers.

Invalid-input policy is intentionally stricter than Xray's unchecked internal
paths: malformed RE2 and nonfinite explicit costs/tolerance return constructor
errors; negative/inconsistent statistics and invalid or overflowing weighted
durations on qualified nodes return errors without a pool. Xray skips malformed regex rules and
can propagate nonfinite or overflowing values internally. Nonnumeric or
out-of-range auto-extracted numbers still use Xray's default cost of one and
stop at the first matching rule. This is a model input contract, not a newly
exposed configuration parser or runtime compatibility claim.

The [step 1 verification record](least-load-model-verification.md) records exact
commands, fixture counts, coverage and results. The observer contract and
bounded lifecycle were the next checkpoint, recorded below. Graph/fallback
handling, capabilities and all Android/client/release gates remain open in
steps 3–5.

## Step 2 checkpoint (2026-12-11)

An internal opt-in observer is implemented in the existing provider health-check
pipeline. It retains raw duration samples, bounded burst windows and immutable
statistics per complete policy and provider generation. No runtime strategy or
public parser fields call it. Ordinary/manual checks retain their own histories.

The accepted `bounded-burst` policy uses Xray's initial probe, jittered burst
period and window math, with explicit limits and one shared ten-request budget.
Saturation and Mihomo's HTTP/TLS measurement differences prevent an unrestricted
exact-Xray claim. Unsupported methods, connectivity and unified-delay policies
fail registration. Lazy wakeup, refresh, cancellation, saturated-round queue replacement and
reload teardown pass deterministic and concurrent tests. Legacy URLTest,
expected-status, histories, alive and unified-delay behavior have regression
coverage. Retired providers are explicitly closed on reload/shutdown.

The final observer runner passed focused tests, race and vet, then the real
pinned Xray statistics/scheduler/Observer.createResult reference checks.
The previous 94,983-byte patch remains an exact prefix; all 37 patched paths
match a fresh canonical-patch application. The
[observer verification record](least-load-observer-verification.md) records
the finite mapping, numerical bounds, exact commands/results, patch hash and
remaining gates. Runtime strategy, fallback graph, capability and all
Android/client/release work remain in steps 3–5.

## Step 3 checkpoint (2026-12-12)

`type: load-balance`, `strategy: least-load` now invokes the accepted model and
provider observer from real TCP/UDP admission paths. The native `least-load`
settings map is strict and explicitly selects bounded-burst. Costs, expected,
baselines, max-rtt and a distinct failure-ratio field retain the model semantics.
A uniform per-connection draw selects only the eligible pool. Empty/failed
observations use the separate explicit fallback or return an error; filtered
empty lists never manufacture COMPATIBLE. Existing strategy defaults remain.

Fallback participates in every graph phase, with forward/cyclic/unknown and
duplicate-reference tests. One configuration owns conservative numerical
registration/sample/provider budgets; refresh cannot publish a new membership
with the old observer generation. Group removal closes leases even with a
retained provider; partial parse, reload and shutdown have explicit cleanup.
DNS route preflight pins the selected route so L3 resolver handling and dial
agree, including nested groups and legacy parent advancement.

All affected ordinary packages, focused race, vet and pinned Xray math
reference passed. Final DNS changes additionally passed focused ordinary,
repeated race and vet on clean final-patch archives. The prior 192,906-byte
patch remained byte-for-byte; the initial stage-3 candidate reproduced all
50 unique patched paths against its tested source.
The [runtime verification record](least-load-runtime-verification.md) records
the native schema, limits, exact commands/results, final hash and test scope.
An independent acceptance followup found that discovery's old depth cutoff
could hide a native mixed L3/L7 pool behind 65 legacy parents and bypass DNS
pinning. Discovery now iteratively visits actual adapter vertices without that
cutoff; shared DAGs and cycles remain bounded by distinct reachable vertices.
Route preparation retains its explicit depth-64 error before leaf dial. Real
DNSDialer/parsed-group mixed-pool boundary and shared-DAG/cycle regressions,
plus the original independent acceptance tests, are recorded in the runtime
verification record. The DNS followup passed targeted ordinary, race count=5
and vet, including the four independent acceptance tests. It reproduces all 52 unique patched
paths from a fresh canonical apply. The previous candidate and accepted
stage-2 patch remain exact unchanged prefixes.

Steps 4–5 remain open: capability negotiation, exact imported Xray contract,
converter/client integration, full-core/API26/ABI/VPN/TProxy and release gates.

## Step 4 checkpoint (2026-12-12)

A schema-1 executable capability report is available through early
`-capabilities` JSON and the existing authenticated `/version`, from one
registry. Separate revision-1 IDs advertise native bounded-burst least-load
and accepted REALITY ML-DSA-65 verification. Strict top-level
`required-capabilities` validates unknown/repeated/malformed requirements
before config resource construction and full reload. Legacy omission stays
valid; a requirement cannot relax native policy or REALITY parser limits.

Actual binaries built from pinned old, accepted runtime parent and new source
share an identical synthetic version. The old/parent silently accept unknown
YAML requirements and cannot produce capability discovery; selected-binary
preflight rejects them. The new executable passes early CLI, real authenticated
REST, parsed native runtime, strict/raw malformed-node cases, the 27-row
old/parent/new matrix and replacement sequence. Ordinary, race count=3 and vet
pass; all 60 canonical patched paths reproduce exactly with accepted prefixes
unchanged. See [the capability contract](core-capabilities.md) for exact IDs,
revisions, limits, commands/results, binary hashes and the required future
client behavior for bundled/root-updated/replaced executables.

This core stage does not implement client preflight. A signed manifest, version
string, ignored marker or another process's REST response cannot stand in for
checking the executable actually selected before passing a profile. Full
imported Xray basic/burst measurement/cadence/saturation/transport semantics,
app integration, complete upstream/API26/ABI/client/VPN/TProxy and release
remain separate required gates.

## Acceptance tests

- Stable RTT distribution beats a lower last ping with greater deviation;
  a single sample never receives an artificial zero deviation.
- First-match substring/RE2 costs, positive vs auto values, zero, decimals and
  arbitrary labels reproduce the pinned Xray selection, without tier heuristics.
- Window liveness differs correctly from the last probe; maxRTT and failure-ratio
  equality boundaries, zero tolerance and unobserved nodes match Xray.
- All three baseline/expected modes, oversize expected counts, baseline pool
  expansion, all five tie-breaks and per-connection pool selection are covered.
- No eligible node invokes explicit fallback or rejects traffic. Recovery returns
  to the primary pool. A first-member or implicit DIRECT route cannot pass.
- Fallback leaf/group forward references work; self and mixed cycles fail.
- Fake-clock expiry, sample replacement, actual provider cadence, distinct probe
  policies, lazy wakeup and reload are bounded and deterministic under tests.
- Concurrent sampling, selection, provider refresh and reload pass the race
  detector; existing load-balance strategies and REST output remain compatible.

## Step 5 source checkpoint 1 (2026-12-12, historical)

The first stage-5 checkpoint adds real pinned-Xray-style basic GET and burst
HEAD/GET HTTP/TLS measurements to owned named observers in the existing
provider HealthCheck/executor pipeline. Subject and balancer prefix sets are
independent, overlapping balancers share leases, and old bounded-burst remains
separate. Default/clamp, warmup/round cancellation and no-ten-worker-queue
behavior have actual pinned reference tests. Native parsed HTTP observations
exercise costs/baselines, arbitrary labels, explicit fallback and TCP/UDP.
The original independent constructor-refresh race is fixed and its unchanged
regression passes ordinary and race count=3 on fresh canonical application.

At this checkpoint, unified old/new reservation accounting, remaining
lifecycle/reference/admission cases, the new capability revision and the final
proof/bundle audit were still open. The final verification below closes that
source-level work. Connectivity is implemented
only behind an explicit core routing/protect hook; public admission remains
gated on actual client integration. No exact/lossless imported-Xray claim is
made. The [stage-5 measurement record](xray-observer-compatibility.md) records
current mapping, finite limits, actual commands/results and remaining gates.
The final verification below covers the full assigned core-stage5.md scope.


## Step 5 final source verification (2026-12-12)

The full assigned source-level stage now passes: real pinned-Xray basic/burst
HTTP/TLS measurement and cadence in the existing provider HealthCheck pipeline,
separate observatory/balancer prefix selectors, shared leases, bounded requests
and unified old/new sample reservations, strict native schema and independent
finite capability revision 1. The accepted costs/expected/baselines model,
explicit fallback, TCP/UDP and DNS route pinning remain in real admissions.
Public connectivity remains gated behind the tested core routing/protect hook.

Actual adapter graph validation now joins subject, group, fallback and
dialer-proxy edges before activation and again on provider publications. Cycles,
missing/retired targets and exhausted graph budgets fail explicitly, including
before fallback. A publication revision binds each stream to its applied source
composition; a delayed callback cannot start a stale adapter after the new graph
becomes valid. No-op/excluded refresh preserves history, while selected identity
changes and graph invalidation retire and join workers. Group removal with a
retained source, recovery and actual recursive TCP/UDP dialer paths have tests.

Final ordinary, race count=3, vet, canonical apply/path equality and actual
executable gates pass. All five original constructor/excluded-refresh/parser-cycle/selection-publication
regressions are unchanged in the corpus. Actual pinned HTTP/reference results
are reused only with their source/fixture digests; the corrected 45-second
warmup timeout exceeds its 20-second period. The final 30-row actual old/
accepted/new matrix binds the freshly built binary, with CLI=authenticated REST,
held-fd/mapped-executable identity checks and real observer reload cancellation.
See [the final measurement record](xray-observer-compatibility.md) and
[capabilities](core-capabilities.md) for exact hashes/commands and finite mapping.

The accepted 317723-byte patch and tested checkpoint remain exact prefixes.
No broad lossless Xray claim is made. Complete upstream suites, Android API26
three-ABI builds and emulator executables, actual bundled/root-updated client
preflight, TUN/TProxy/protect integration and release/signing remain mandatory
separate stages. App/pin/release/phone were not changed. The final outer lock
has returned; all owned heavy commands and test subprocesses finished.

## Stage7 — scoped original subjects

The new opt-in [scoped subject contract](core-scoped-subjects.md) separates
`(explicit scope, original tag)` from unique actual runtime adapter identity.
Original strings drive observer/balancer prefixes, cost rules, serial order and
ties; graph/fallback/publication and TCP/UDP keep actual runtime pointers/names.
The separate `mihomet.least-load.scoped-subjects` revision1 capability, together
with finite-observatory revision1, gates the new strict mapping. Fields absent
retains accepted finite/bounded revision1.
All initial entries resolve against coherent actual static+provider snapshots;
provider removal after admission retires histories and later restoration starts
fresh. Initial mapping entries must resolve against coherent static+provider membership;
unrelated providers cannot excuse missing mapped names, and a provider cannot shadow
a different runtime adapter under the same lookup name. Expanded logical pools require client rejection until a selection policy
is specified. [Verification](core-semantic-identity-verification.md) records the
actual reference/runtime/executable gates. New platform/client/release
qualification follows separately from the accepted stage6 artifacts.
