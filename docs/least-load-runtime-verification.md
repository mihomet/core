# Native least-load runtime: stage 3 verification

Task assigned after accepted observer commit
`f518602da512e7abd12218346d7000d2c302c919` on 2026-12-12.
Status: implemented and verified locally. No capability, imported-Xray, Android or release
compatibility claim is made by this native schema.

## Native contract

```yaml
proxy-groups:
  - name: native
    type: load-balance
    strategy: least-load
    proxies: [alpha, beta]  # or use: [provider-name], both may be empty
    fallback: backup       # optional separate leaf/group dependency
    hidden: false
    icon: icon://native
    least-load:
      expected: 2
      baselines: [10ms, 25ms]
      max-rtt: 500ms
      failure-ratio: 0.5
      costs:
        - {match: alpha, value: 0.25}
        - {match: 'cost[0-9.]+', regexp: true, value: 0}
      observer:
        cadence: bounded-burst
        url: https://probe.example/check
        interval: 10s
        sampling: 2
        timeout: 5s
        method: HEAD
        expected-status: '*'
        lazy: false
```

This is a native core schema for review, not an application import format.
`least-load` is required. Unknown group/settings/observer/cost fields and
irrelevant legacy `url`, `interval`, `timeout`, `lazy`, `tolerance`,
`hash-key`, `empty-fallback` and related strategy fields fail parsing.
`least-load`/`fallback` are rejected on other strategies. Common name/filter/
include/hidden/icon/proxies/use fields retain their meaning with strict types.
Native `disable-udp: true` is rejected: a false group SupportUDP would make
the existing tunnel skip a matched rule and potentially use DIRECT. If a
selected member lacks UDP, admission returns an error at that group.

Integer expected/sampling values, finite float32 costs/failure-ratio and
representable string durations are required; nulls and malformed/coerced types
fail before registration. Costs/baselines have at most 64 entries; each cost
match has at most 2,048 bytes. Cost RE2 compilation and stage-1 normalization
are reused. Positive cost values, first-match auto-cost and auto-extracted zero
keep their existing semantics. Negative expected/max-rtt/failure-ratio normalize
as the accepted finite Xray model; positive failure-ratio clamps to one;
nonpositive baselines are discarded without sorting the rest. Omitted expected,
max-rtt/failure-ratio/baselines/costs use the model's zero/empty behavior.

Observer values must satisfy the accepted stage-2 contract: bounded-burst,
HEAD, interval 10 seconds–1 hour, sampling 1–64, timeout >0 and <=5 minutes,
HTTP(S) URL <=2,048 bytes, <=28 status ranges in 100–599, no connectivity and
no unified-delay. Interval/sampling/timeout have no implicit defaults; empty
method normalizes to HEAD. That policy is kept separate from global
unified-delay and ordinary delay history. See the observer verification record
for jitter, initial run, timeout/TLS/headers/status and saturation differences.

## Runtime and bounds

Both TCP and UDP admission collect current provider snapshots, intersect them
by proxy instance/name with the group's filtered members, call the accepted
pure cost/filter/five-key-sort/expected-baselines model and draw uniformly with
production `rand.Intn` from its selected pool. Equal proxy instances across
providers are deduplicated; conflicting names fail. A fallback is never added
to the pool; overlap with candidates fails. Actual absent/filtered-empty members
remain empty even when GroupBase's legacy behavior would insert COMPATIBLE.
The same native filters apply to explicitly listed and provider-backed members.
Old strategies keep their existing empty-provider behavior.

An empty selection, observer error or concurrent membership change uses only
an explicitly configured fallback. With no fallback, both TCP and UDP return
an error. Unwrap has no error return, so connection extraction receives a
leaf error proxy that cannot dial; rule inspection returns no nested route
instead of selecting a random member or discovering a nested PASS bypass.
Closed groups return errors even with a fallback.

DNSDialer pins this request's selected route in a native graph before its L3
preflight. Legacy parents in that graph still touch/advance exactly once at
admission, including round-robin.
This preserves the supplied resolver for Direct/WireGuard-style routes,
including explicit fallback or native groups inside another group, and avoids
a second draw at dial. Old DNS routes have no additional selection step when
their reachable group membership has no least-load strategy. Per-request DNS
route preparation has an explicit depth limit of 64. Discovery iteratively
inspects reachable underlying adapters, marking them when enqueued so shared
DAGs and cycles visit each actual vertex once. Discovery has no depth cutoff
that could disguise a native group as a legacy route. A selected route that
exceeds the preparation limit returns an error before leaf dial. The legacy
IsL3Protocol bool remains a conservative all-pool check when a native route has
not been pinned.

One budget belongs to each parsed configuration: at most **32 native groups,
16 observed providers, 64 leases and 65,536 reserved sample slots**. Reservation
charges `256 * sampling` for every group-provider lease, conservatively including
identical shared policies. This bounds later provider growth, rather than
checking only a small initial payload. All stage-2 per-provider limits remain:
4 policies, 64 leases, 256 nodes, 10 raw/legacy inflight requests. Therefore
native collection has at most 160 inflight requests across its 16 providers;
no new per-group worker or timer exists. Reaching any limit returns an error;
there is no truncation. Configuration overlap during reload can temporarily
hold each configuration's separately bounded budget until old groups close.

Provider refresh resets and joins the observer generation before publishing
its new membership/version. Runtime checks versions around membership/snapshot
collection; a gather that crosses refresh fails closed. Snapshots are copied;
no group owns mutable observer statistics or a probe loop.

## Graph and lifecycle

Fallback is appended to the graph's decoded dependency list used by all three
phases: construction, topological traversal and cycle location. It remains
separate from the actual candidate configuration. Forward group fallback,
leaf fallback, unknown names, duplicate names, self-cycles, fallback cycles and
mixed fallback/member cycles are validated before registration.

The parser validates the new mapping before adding ordinary tasks or creating
native leases. Native compatible providers have legacy auto-checks disabled.
Each successfully constructed group owns its registration leases and budget
release. Partial registration closes earlier leases; partial parse closes
created groups/providers, including errors after parseProxies returns to
ParseRawConfig. A new config's removed/retired groups are explicitly closed
by tunnel.UpdateProxies outside configMux, even if their providers remain.
Retained underlying group instances keep their leases through wrapper/key
changes. Shutdown's existing UpdateProxies retirement reaches the same path.
Finalizers and GC are not the registration lifecycle.

## Evidence

The complete affected-package run exited **0**, followed by focused checks
for the final L3/DNS changes, also exit **0**. The commands below ran from
`/home/misha/.codex/worktrees/core-leastload/mihomet-core` under exactly one
outer lock each. Waiting handles were polled rather than restarted.

```bash
set -o pipefail
RUNTIME_WORK_PARENT=/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work \
RUNTIME_KEEP_WORK=1 \
RUNTIME_XRAY_GOROOT=/usr/lib/go \
RUNTIME_XRAY_GOMODCACHE=/home/misha/go/pkg/mod \
RUNTIME_XRAY_GOCACHE=/home/misha/.cache/go-build \
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  ./core-build/test-leastload-runtime.sh \
  /tmp/mihomo-upstream-1.19.34 /tmp/xray-core-26.10.31 \
  2>&1 | tee /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/runtime-ee3yiezq/runtime-final.log
```

The runner exports clean pinned Mihomo
`0455d0d28c4526937380505153e65a843d8612e8`, checks/applies the canonical patch,
and runs all ordinary tests in the affected packages:

```bash
go test -mod=readonly -p 2 -count=1 -timeout 180s -v \
  -coverprofile=/work/runtime.cover \
  ./adapter/outboundgroup ./adapter/provider ./config ./tunnel ./hub/executor

go test -mod=readonly -p 2 -race -count=1 -timeout 180s \
  -run '^(TestLeastLoadRuntime|TestLoadBalance|TestHealthCheck|TestLeastLoadObserver|TestProviderReload|TestValidateDialerProxies)' \
  ./adapter/outboundgroup ./adapter/provider ./config ./tunnel ./hub/executor

go vet -mod=readonly -p 2 \
  ./adapter/outboundgroup ./adapter/provider ./config ./tunnel ./hub/executor

# In an independent pinned Xray archive/module:
/usr/lib/go/bin/go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run '^TestMihometLeastLoadReference$' ./infra/conf
```

All **74 named ordinary tests**, their subtests, the focused race suite in all
five packages and vet passed. The separate Xray module at
`a4a3dff5b20c2faae567b742c172c7b95e75c083` passed its real config builder and
router model bridge with **12 weight cases and 43 pool cases**. It receives the
same immutable statistics vectors as Mihomo, including failure-ratio boundaries
and five-key ordering. No reference dependency enters production. Model and
observer tests were rerun because their real consumers, provider publication,
GroupBase and lifecycle paths changed; completed ML-DSA suites were not rerun.

| Package | Complete ordinary run | Focused race |
| --- | --- | --- |
| `adapter/outboundgroup` | PASS, 0.121 s | PASS, 1.567 s |
| `adapter/provider` | PASS, 0.019 s | PASS, 1.097 s |
| `config` | PASS, 0.045 s | PASS, 1.217 s |
| `tunnel` | PASS, 0.093 s | PASS, 1.398 s |
| `hub/executor` | PASS, 0.019 s | PASS, 1.176 s |
| Xray `infra/conf` | PASS, 0.014 s | Not requested |

The complete run used the immutable archive
`/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/mihomet-runtime.esqHD9`.
Four source/test files then changed for conservative native IsL3Protocol,
bounded DNS graph discovery and a mixed-pool single-draw regression. A second
clean archive of the updated canonical patch passed all 24 named runtime and
legacy load-balance tests in outboundgroup/tunnel, race **count=3**, and vet:

```bash
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  docker run --rm --init --cpus=2 --memory=3g \
  -v /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/runtime-ee3yiezq/final-delta:/work/mihomo \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
    -coverprofile=/work/mihomo/runtime-delta.cover \
    -run "^(TestLeastLoadRuntime|TestLoadBalance)" ./adapter/outboundgroup ./tunnel
  go test -mod=readonly -p 2 -race -count=3 -timeout 120s \
    -run "^(TestLeastLoadRuntime|TestLoadBalance)" ./adapter/outboundgroup ./tunnel
  go vet -mod=readonly -p 2 ./adapter/outboundgroup ./tunnel
  '
```

Results: ordinary 0.129/0.051 s, race 2.851/1.457 s, vet exit 0. The resulting
profile covers 100/113 statements of strict parsing, 122/138 of native runtime,
105/145 of shared load-balance and 35/48 of DNS route preparation. These are
focused-file numbers, not whole-core coverage.

One final DNS correction made legacy parents advance once, also when the chosen
branch of a native graph contains no native child. Only
`tunnel/leastload_dns.go` and its regression test changed after that delta.
A third clean archive of the final patch passed the three named DNS tests,
their subtests, **race count=5** and vet:

```bash
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  docker run --rm --init --cpus=2 --memory=3g \
  -v /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/runtime-ee3yiezq/final-dns:/work/mihomo \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
    -run "^TestLeastLoadRuntimeDNS" ./adapter/outboundgroup ./tunnel
  go test -mod=readonly -p 2 -race -count=5 -timeout 120s \
    -run "^TestLeastLoadRuntimeDNS" ./adapter/outboundgroup ./tunnel
  go vet -mod=readonly -p 2 ./adapter/outboundgroup ./tunnel
  '
```

Results: ordinary 0.009/0.007 s, race 1.032/1.031 s, vet exit 0. A full final
package rerun is not claimed after these focused changes. The full model,
provider, config and executor source matches the earlier tested archives;
changed DNS/runtime paths have the explicit subsequent results above.

Every Go container used **2 CPUs / 3 GiB**, GOMAXPROCS=2, GOMEMLIMIT=2GiB and
Go `-p 2`; Xray used its installed Go 1.27 GOROOT mounted read-only with separate
module/build caches. No child acquires the outer lock again.

That stage-3 candidate had **22 named runtime tests**. Coverage includes:

- 6,000 TCP plus 6,000 UDP admissions through parsed groups and the production
  RNG, with wide uniformity bounds; actual loopback HTTP observation and TCP/UDP
  echo through both eligible members and a separately referenced fallback group.
- Expected-only, speed and hybrid baseline modes, oversized expected, fractional
  and first-match costs, RE2 auto-zero and exact max-rtt boundary; shared pinned
  vectors cover the remaining mathematical limits on identical snapshots.
- Zero/one/many members, real empty filters for explicit/provider lists, no
  implicit COMPATIBLE requirement, no primary dial without an observation,
  observer errors, unavailable UDP, and recovery from removed/same-name refreshed
  members using the current proxy instance.
- Strict type/null/NaN/overflow/regex/unknown/irrelevant-option rejection before
  registration; provider/lease/sample/group budget limits and release on partial
  registration/partial parse; a post-proxy YAML/rule error cleanup path.
- Actual tunnel UpdateProxies removal with retained provider and retained group
  rename, concurrent admission/provider refresh/reload/close, provider generation
  publication and rejection of a deliberately interleaved snapshot gather.
- Native YAML with forward fallback and normal Shutdown; unchanged JSON type,
  all/hidden/icon fields and legacy hashing/sticky/round-robin tests; old
  configurations produce ordinary checks but no raw observer requests.
- Direct and nested L3 fallback using the caller's DNS resolver, heterogeneous
  pool metadata with exactly one RNG draw, and legacy round-robin parent
  advancement on two consecutive DNS connections.

`runtime-final.log`, `runtime-final-delta.log` and `runtime-final-dns.log` contain
actual output. Controlled dial errors and the fixture's missing cache-directory
warning are expected test output. There were no external VPN/device/ADB checks.

## Canonical patch and reproducibility

The stage-3 candidate at `63c29bf` was **279,033 bytes**, SHA-256
`7a06a58115cc29ebbcd17398617b539bd51afb93d626779d28fbeafa7a8d3c06`.
The accepted stage-2 patch remains an exact **192,906-byte prefix**, SHA-256
`6e1dcdfe7e70458e38671400741e829f06d4648265ac8bb8bfa29a5b5d9732a6`.
All **50 unique patched paths** after a fresh archive/apply matched that
candidate source byte-for-byte, including all 16 stage-3 source/test paths. Prefix
preservation also retains every previous model/observer/ML-DSA diff unchanged.
The narrow DNS acceptance followup below supersedes this candidate patch hash.

`git apply --check`/apply passed on each fresh archive. Stage-3 Go formatting,
source `git diff --check` and runner `bash -n` pass. The outer patch's required
context prefixes use the established
`git -c core.whitespace=-blank-at-eol,-space-before-tab diff --check` check;
source whitespace checking remains enabled. Exact command/output/hash evidence
is saved alongside the task and copied into the final output bundle.

All stage-3 heavy runner/Go/race/reference processes and containers have exited.
Their owning flock commands released the shared lock; subsequent owners belong
to other threads. No push, release, app pin or Android change is included.

## DNS depth acceptance followup (2026-12-12)

Independent acceptance of `63c29bf` found that discovery's `depth > 64` false
result could hide a native mixed L3/L7 group behind 65 legacy select parents.
The real DNS dialer then skipped pinning, because the mixed pool's conservative
IsL3Protocol bool was false. Independent evidence recorded 17 L3/15 L7 dials;
the L3 dials had an unresolved host despite the supplied resolver. The previous
homogeneous fallback and shared-DAG checks did not cover that case.

The fix removes only discovery's recursive depth cutoff and its unused depth
argument. An iterative traversal normalizes Proxy wrappers to underlying
adapters and marks them before enqueueing. Each actual reachable vertex enters
the pending stack at most once: O(V+E) discovery work, O(V) auxiliary memory,
no recursive discovery or repeated shared-subgraph expansion. This inspection
does not select a route or advance a legacy parent. Route preparation keeps
its explicit `least-load: DNS group chain exceeds 64` admission error. The
limit counts the root at depth zero and the leaf too: 63 legacy parents plus
native group plus leaf fit; 64, 65 and 66 parents are explicitly rejected
before any leaf dial or resolver lookup. Parser graph defaults are unchanged.

New committed regressions cover the actual DNSDialer and ParseProxyGroup with
both L3 and L7 members observed and eligible through the real native selection
API, then 64 admissions at each of 0/63/64/65/66 legacy parents. In-bound L3
routes receive the supplied resolver's address and cleared Host; L7 routes
retain the domain. Every out-of-bound admission must return the depth error
with zero leaf dials and zero resolver calls. Synthetic raw HEAD observations
return 1 ms; no external DNS or network is used. Separate internal tests cover
a 128-vertex shared DAG with different wrappers for the same adapters, deep
native discovery, and self/backedge cycles with and without a reachable native
vertex. Every expanded adapter is visited once.

The 65-parent mixed-pool regression was first run against the unchanged
candidate source and failed (expected red, exit 1):

```bash
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  docker run --rm --init --name mihomet-dns-depth-red --cpus=2 --memory=3g \
  -v /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/dns-depth-a8teey1y/mihomo:/work/mihomo \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  gofmt -w tunnel/leastload_dns_depth_test.go
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
    -run "^TestLeastLoadRuntimeDNSMixedPoolDepthBoundary$/parents=65$" ./tunnel
  '
```

Actual output: `deep mixed route skipped explicit admission rejection:
controlled mixed DNS dial`; the leaf was reached. The red source had the
original `7a06a581...` production code and the new external regression only.

Final checks use a fresh pinned Mihomo archive with the exact updated canonical
patch. The coordinator's `coordinator_dns_l3_test.go` is copied unchanged as
additional test-only evidence (SHA-256
`d0a23e282975c981d49cf9b53d3fa04590a10b459ccbd6cfd70ba7d65cf669ae`). Its separate
shared-DAG test changes only the internal function call from two arguments to
one; provenance and both hashes are in `independent-tests.json`. These two
independent files are not production code or canonical patch additions.

```bash
set -o pipefail
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  docker run --rm --init --name mihomet-dns-depth-final --cpus=2 --memory=3g \
  -v /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/dns-depth-a8teey1y/fresh:/work/mihomo \
  -v mihomet-core-gomodcache:/gomodcache -v mihomet-core-gocache:/gocache \
  -e GOMODCACHE=/gomodcache -e GOCACHE=/gocache -e GOTOOLCHAIN=local \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 \
  -w /work/mihomo golang:1.26 sh -ec '
  set -x
  test -z "$(gofmt -l tunnel/dns_dialer.go tunnel/leastload_dns.go tunnel/leastload_dns_depth_test.go tunnel/leastload_dns_graph_test.go)"
  go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
    -coverprofile=/work/mihomo/dns-depth.cover \
    -run "^(TestLeastLoadRuntimeDNS|TestCoordinator.*DNS)" ./adapter/outboundgroup ./tunnel
  go test -mod=readonly -p 2 -race -count=5 -timeout 120s \
    -run "^(TestLeastLoadRuntimeDNS|TestCoordinator.*DNS)" ./adapter/outboundgroup ./tunnel
  go vet -mod=readonly -p 2 ./adapter/outboundgroup ./tunnel
  ' 2>&1 | tee /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/dns-depth-a8teey1y/targeted-dns.log
```

Final result: **PASS, exit 0**. All **10 named DNS tests** (six native/runtime
and four independent acceptance tests), their subtests, race **count=5** and
vet passed. Ordinary results: outboundgroup **0.011 s**, tunnel **0.098 s**;
race: **1.036 s / 2.039 s**; vet exit **0**. The single-draw, direct/nested L3
fallback and legacy round-robin regressions remain in this selection.

| Legacy parents | L3 dials | L7 dials | Supplied resolver lookups | Result |
| --- | --- | --- | --- | --- |
| 0 | 31 | 33 | 31 | Both selected route contracts preserved |
| 63 | 27 | 37 | 27 | Both selected route contracts preserved |
| 64 | 0 | 0 | 0 | Explicit depth error on all 64 admissions |
| 65 | 0 | 0 | 0 | Explicit depth error on all 64 admissions |
| 66 | 0 | 0 | 0 | Explicit depth error on all 64 admissions |

The independent shared-DAG fixture recorded **24 distinct groups / 24 visits**.
The new 128-vertex DAG and cycle tests passed. An initial final-run attempt
failed setup because the new internal graph test imported `adapter`, creating
a test import cycle through DNS. Replacing that dependency with a test-only
Proxy wrapper fixed setup; the successful run above uses a fresh archive of
the resulting exact canonical patch. The failed attempt is retained in
`test-import-cycle.log`; no tests from that attempt count as final evidence.
`baseline-red.log`, `targeted-dns.log`, `targeted-results.json` and
`independent-tests.json` preserve reproduction, complete output and provenance.

The updated canonical patch is **289,580 bytes**, SHA-256
`a4c7cce005ba1c297486ae7ccf50a1c4e46e8cc9844b1041e5f6615996748083`.
The entire previous 279,033-byte stage-3 candidate and the accepted 192,906-byte
stage-2 patch are exact unchanged prefixes. A clean
`git archive 0455d0d28c4526937380505153e65a843d8612e8`, followed by
`git apply --check` and `git apply`, reproduces all **52 unique patched paths**
byte-for-byte against the development source. `canonical-apply.json` records
all file hashes, prefix hashes and equality assertions. The appended narrow
source/test diff has four paths and 10,547 bytes. Source `git diff --check`,
gofmt and the established outer patch whitespace check pass.

Unchanged full 74-test/reference/ML-DSA suites were not rerun for this narrow
DNS correction. Existing DNS leaf/nested fallback, mixed single-draw and legacy
round-robin contracts are included in the focused run. Capabilities, exact
imported-Xray measurement, app/Android/API26/ABI/VPN/TProxy and release remain
separate unassigned gates. All followup Go/race/vet processes and owned Docker
containers have exited; their outer flock released the shared lock. A final
nonblocking probe found the shared lock busy after our process exited, so
global resource idleness is not claimed. `resources.json` records that probe and absence of
owned processes/containers.

## Remaining gates

Exact imported Xray measurement mapping, capability negotiation, app converter,
Android API26/ABI builds, client/VPN/TProxy checks, full upstream certification
and release remain subsequent work. Mathematical/reference agreement and
loopback routing are not Android or transport equivalence certification.
