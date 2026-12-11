# Pure leastLoad / costs model: step 1 verification

Date: 2026-12-11. Status: local mathematical model and tests only. The
load-balance parser still has no least-load strategy, observer, fallback wiring
or capability declaration.

- Mihomo v1.19.34: `0455d0d28c4526937380505153e65a843d8612e8`.
- Xray v26.10.31: `a4a3dff5b20c2faae567b742c172c7b95e75c083`.
- Downstream base: `fac163d5e0b7e493cfba3cbf4d06dec643b85a7c`.
- Canonical patch SHA-256:
  `21f137cedb74316bad61c1dc4477fd32710184b7868d3cc5f2d03f9ff205fe2e`.

The previous patch is preserved as the first 48,461 bytes, byte-for-byte,
including its complete header and diff. Its SHA-256 remains
`8ceaebb810ebf6579de08ecf9e9f30046b0330f0d517599fe618c0158d455c26`.
The three added patch sections are `adapter/outboundgroup/leastload_model.go`,
`leastload_model_test.go` and `testdata/leastload_xray_v26.10.31.json`.
The final patch applies to a clean archive of the pinned Mihomo commit; all
18 patched paths, including previously added tests, match the scratch source.

## What is checked

The final shared fixture has **12 cost rule sets (41 expected scalar costs)**
and **43 pool vectors**. Both implementations are checked against the same
explicit expected outputs. The fixture includes Xray's existing weight vectors
and all six existing expected/baselines selection vectors.

Coverage includes first-match case-sensitive substring/Go RE2 matching,
empty matches, extraction from the matched substring only, zero and fractional
auto costs, nonpositive explicit values, decimal number grammar, nonnumeric
and overflowing auto numbers, float32 explicit values, sqrt(cost) and duration
truncation. Nodes have opaque names, with additional generated tests for
0, 1, 2, 7 and 257 arbitrarily named nodes.

Pool vectors cover unobserved/dead/nonmember nodes, exact candidate names,
maxRTT equality and submillisecond truncation, failure-ratio equality,
float32 tolerance rounding and zero tolerance, the basic observer's separate
1/1-counter behavior, all five sorting keys, all three expected/baselines modes,
oversized expected, baseline expansion/order and empty pools. No implicit
first-node, DIRECT or COMPATIBLE route is returned.

The model consumes ready snapshots. Sample-backed fixtures independently check
Xray's actual burst statistics for stable vs lower-last-ping distributions,
one-sample half-average deviation, and liveness after a failed latest sample.
This validates those input vectors, not a new Mihomo sampler or expiry pipeline.

The model's settings are copied and regexes are compiled without mutable
caches. A concurrent test reads the same snapshots and mutates returned pools
to check that neither settings nor caller data is aliased for writes.

## Actual verification sequence and results

Every heavy command ran sequentially in Docker with `--cpus=2 --memory=3g`,
`GOMAXPROCS=2`, `GOMEMLIMIT=2GiB`, `GOFLAGS=-p=2`, `-mod=readonly` and a
120-second per-package test timeout. Mihomo used `golang:1.26`. Xray used the
installed Go `go1.27.5-X:nodwarf5` mounted inside a bounded container, with its
own module and build caches. Its dependency graph never entered Mihomo.

The initial complete focused run used:

```sh
LEASTLOAD_WORK_PARENT=/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work \
LEASTLOAD_KEEP_WORK=1 \
LEASTLOAD_XRAY_GOROOT=/usr/lib/go \
LEASTLOAD_XRAY_GOMODCACHE=/home/misha/go/pkg/mod \
LEASTLOAD_XRAY_GOCACHE=/home/misha/.cache/go-build \
./core-build/test-leastload-model.sh \
  /tmp/mihomo-upstream-1.19.34 /tmp/xray-core-26.10.31
```

The runner's actual Go commands were:

```sh
go test -mod=readonly -p 2 -count=1 -timeout 120s \
  -coverprofile=/work/leastload.cover ./adapter/outboundgroup
go test -mod=readonly -p 2 -race -count=1 -timeout 120s ./adapter/outboundgroup
# Separate pinned Xray module:
go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run '^(TestMihometLeastLoadReference|TestWeight|TestSelectLeast.*|TestHealthPingResults.*)$' \
  ./infra/conf ./app/router ./app/observatory/burst
```

| Check | Actual result |
| --- | --- |
| Complete affected Mihomo package | PASS, 0.011 s; package coverage 24.0% |
| New model coverage in that run | 97/97 statements, 100%; before the final filter-order correction below |
| Complete affected package, race | PASS, 1.044 s |
| Xray shared vectors | PASS, initial 12 cost sets + 41 pool vectors; `infra/conf` 0.066 s |
| Xray's original six selection tests + weight test | PASS, `app/router` 0.011 s |
| Xray's original two burst statistics tests | PASS, `app/observatory/burst` 0.025 s |

The reference fixture copies a small bridge into the archived Xray router and
one test into `infra/conf`. It calls the real config builder and the existing
`pickOutbounds` / `getNodes` / sorting / selection methods unchanged, with an
in-memory observer. There are no network probes. Xray's error log for an
out-of-range auto number is expected: its asserted result is the default cost
of one, and the test passes.

### Confirmed filter-order regression and incremental check

Two additional vectors were added after the initial run. They use a finite
but very large auto cost on a node excluded by maxRTT or failure ratio.
Xray returns an empty pool before computing weighted deviation; the first
model incorrectly attempted the multiplication and returned overflow errors.
Both regressions failed before the fix (package 0.008 s), and passed against
Xray's actual methods (`infra/conf` 0.010 s).

Filtering now runs before node construction/scaling, matching Xray. Only the
two new scenarios were run again after this change; earlier successful
leastLoad/package/reference checks were not restarted or repeated:

```sh
go test -mod=readonly -p 2 -timeout 120s -count=1 \
  -run 'TestLeastLoadXrayPools/(maxRTT_filter_precedes_weight_scaling|failure_filter_precedes_weight_scaling)$' \
  ./adapter/outboundgroup
# PASS, 0.015 s
go test -mod=readonly -p 2 -race -timeout 120s -count=1 \
  -run 'TestLeastLoadXrayPools/(maxRTT_filter_precedes_weight_scaling|failure_filter_precedes_weight_scaling)$' \
  ./adapter/outboundgroup
# PASS, 1.083 s
go vet -mod=readonly -p 2 ./adapter/outboundgroup
# PASS, exit 0
# Separate Xray module, using the updated shared vector file:
go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -run 'TestMihometLeastLoadReference/pool/(maxRTT_filter_precedes_weight_scaling|failure_filter_precedes_weight_scaling)$' \
  ./infra/conf
# PASS, 0.010 s
```

`gofmt -l`, `bash -n core-build/test-leastload-model.sh`,
`git diff --check`, final `git apply --check` and byte comparisons also pass.
The original full-suite coverage is not presented as a fresh full-suite run
of the final two-line ordering correction.

## Intentional limits and differences

For finite supported inputs there are no observed differences in the checked
vectors. Invalid regex and nonfinite explicit costs/tolerance are rejected
when constructing the pure model. Invalid statistics or unrepresentable
weighted durations on qualified nodes produce an error and no pool. Xray's
internal paths skip malformed regex rules or perform unchecked numeric
conversions; the stricter errors are intentional and are not a parser contract
exposed to applications. Nonnumeric/overflowing auto numbers retain Xray's
fallback-to-one behavior.

Raw samples, expiry, actual probe cadence/precision, provider refresh, lifecycle
cancellation, random per-connection choice, fallback/graph validation, parser
integration, capabilities and Android/client runtime evidence remain later
stages of the compatibility plan. API 26 and all three ABI settings are
unchanged. ML-DSA verification suites, Android builds, ADB and physical smoke
were not repeated. No application pin, APK, release or social service changed.

All heavy Go/race/reference processes have finished. Build resources are free
for the application and rendering tasks; no monitor or background scan remains.
