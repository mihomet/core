# Stage7 semantic identity verification

Assigned parent `115edf6a291c29ff193c7523e726725ff597cff8`;
production baseline `4c0cb30a180a1c72339d0684acee0153c90ca3bb`.
The original 566235-byte canonical prefix is preserved byte-for-byte with SHA256
`bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735`.
Stage5 and stage6 immutable bundles remain unchanged.

The selected schema and bilingual downstream contract are in
[core-scoped-subjects.md](core-scoped-subjects.md). The implementation copies and
validates explicit scoped identities, uses original tag strings in snapshots and
math, and retains actual adapter pointers/names for graph, publication and traffic.
No Android/application source or integration pin is part of this stage.

## Inputs and actual regressions

Mihomo archive: `0455d0d28c4526937380505153e65a843d8612e8`.
Xray archive: `a4a3dff5b20c2faae567b742c172c7b95e75c083`.
A task-owned scratch source began as the exact 1114 accepted stage6 source files.
The accepted model/observer/native code was extended there, then the new delta
was appended after the accepted canonical prefix and applied to a fresh archive.
The final checks execute that fresh applied tree, with every source hash recorded.

The actual accepted parser fails the new original-tag regression with
`json: unknown field "subject-map"` (exit 1); the new implementation passes.
An independent candidate review then found a missing mapping admitted whenever an
unrelated provider existed. The original regression
`coordinator_scoped_unresolved_test.go`, SHA256
`36ea18e8808a4f46c612bd11a17dee382bb428bdf50180c1e342596c3be4ea3c`,
was copied unchanged. Its actual before run fails only the unrelated-provider case;
the corrected constructor/graph admission passes ordinary and race count3.
Positive actual inline-provider resolution, unselected mapping resolution,
reservation reuse, later removal/restoration and generation controls also pass.
The old dormant-on-any-provider draft is superseded by the strict initial gate.

All five prior original independent regressions remain exact bytes in the accepted
prefix and final source. The affected provider/config checks rerun their actual
constructor, excluded refresh, graph and pre-callback/two-source publication tests.
New scoped adaptations retain actual source publication and pause only callbacks
or returned snapshots, with runtime labels differing from semantic prefix tags.

## Reference and runtime coverage

The new shared corpus exercises 3 weight cases, 4 pool cases and 2 independent
scope/prefix cases. The real pinned Xray reference executes actual config Build,
WeightManager, private least-load `pickOutbounds`, and outbound Manager.Select.
Only the existing bridge exposes private selection and supplies immutable statuses;
no pinned algorithm files are changed. Go1.27.5-X:nodwarf5 runs in the same bounded
container with its separate existing module/build caches. It passes the 9 cases.
Core tests compare original-tag weights/nodes and returned adapter pointers with
oppositely ordered runtime names. Original lexical tie and overflow behavior are
checked against the same corpus.

Basic and burst real HTTP tests observe distinct actual adapters with identical
endpoint semantics. Original-tag auto-zero selects the intended renamed adapter;
its TCP and UDP connections exchange exact loopback payloads. Runtime chains retain
the actual runtime name. Per-call counter deltas prove the chosen adapter handled
each protocol; observer-only aliases remain independently observed. An unobserved
pool uses only its explicit fallback. Two borrowing groups share one stream and
retirement of one preserves the other until final teardown.

Deterministic clock tests cover original basic order, preserved controls/commas and
long UTF-8, scope isolation, deep copied metadata, replacement at the same runtime
name, no stale liveness, removal/restoration, no-op/excluded refresh, shared leases,
request/timer cancellation and actual concurrent sampling/snapshot/refresh/close.
Mapped subject→dialer→native cycles are rejected; valid unrelated transport-group
controls remain admitted. Parsed mapping sizes 1/67/256 pass and 257 refuses.
Malformed programmatic raw nodes, ambiguous aliases, expanded groups and builtins
are rejected before activation. Synthetic client fixture outputs are parsed by
actual config code and their runtime memberships are asserted.

## Final gates

Canonical final is **686398 bytes**, SHA256
`578b9d6aa6896ca5f53cb9416aec95319de3702294381bce6b6b31e593356f1e`.
All 1142 source files match the fresh applied tree. The accepted 566235-byte
prefix, all five earlier independent regression files and the new unchanged
unresolved-mapping regression are exact.

The runner used one outer
`flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock` for
each heavy phase. Docker was limited to 2 CPU/3GiB, GOMAXPROCS=2,
GOMEMLIMIT=2GiB and Go `-p 2`. Go source image was pinned
`golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f`
(Go1.26.12); Xray used installed Go1.27.5-X:nodwarf5 with separate existing
module/build caches. Each phase released the shared lock on exit.

Actual fresh-source commands in final-attempt-3, all exit0:

```sh
go test -mod=readonly -p 2 -count=1 -timeout=180s -json ./constant ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor
go test -mod=readonly -p 2 -race -count=3 -timeout=180s -json ./constant ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor
go vet -mod=readonly -p 2 . ./constant ./adapter/provider ./adapter/outboundgroup ./component/proxydialer ./config ./tunnel ./hub/route ./hub/executor
go build -mod=readonly -p 2 -trimpath -buildvcs=false -ldflags "-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe" -o /work/bin/core .
```

Ordinary: 8 package PASS, **496** test/subtest PASS; race count3: 8 package PASS,
**1488** test/subtest PASS; both have zero skips/failures. `go vet` and build pass.
The standalone exact-source executable is 71935487 bytes, SHA256
`35093447b0b179439d85ae626818444767c2ee60ec33ca0467f0658b254f5ae5`.

The same final-attempt-3 binary was executed in the full 33-case admission matrix
and authenticated controller gate. The earlier pre-shadow-guard executable result
is retained as intermediate evidence only.

The pinned Xray corpus passes against actual Xray `Manager.Select`, WeightManager,
config Build and least-load `pickOutbounds`; all 1187 pinned Xray files match the
archive, with only two reference bridges added. The corpus has three weight,
four pool and two scope/prefix cases. Provider tests compare ordered original
selection, actual adapter identity, graph/lifecycle behavior, and immutable
snapshots. Localhost runtime exercises real GET/HEAD measurement, named scopes
with the same original tag, different actual adapters, and TCP/UDP payloads;
per-call deltas prove the correct adapter carried traffic. Original-cost/auto-zero,
ordered substring, RE2, nonnumeric/overflow stop, baseline and tie cases are
compared to the pinned reference.

The final exact source executable ran 33 parser admissions. The same-path,
same-version selected-image sequences were old→new→old
`[false,true,false]` and new→old→new `[true,false,true]`; discovery and actual
parser admission executed through held FDs. Open-FD execution stayed new after
atomic path replacement while path execution became accepted-old. Actual launched
controller `/proc/<pid>/exe` hashes bound accepted-old and new; missing/wrong/
wrong-scheme auth returned 401 without capabilities, valid Bearer returned 200
with a report equal to that executable's CLI. Both owned controllers exited
normally with status0 and were reaped. Stock core accepted unknown required YAML,
so real executable client preflight is mandatory.

Six actual source regressions remain exact and pass ordinary/race: the five
accepted original constructor/excluded-refresh/graph/pre-callback/coherent-source
regressions and the newly preserved unresolved-mapping test. The independent
before run failed specifically when an unrelated provider caused a missing
mapped target to be admitted; the unchanged test now passes. Positive initial
provider resolution, failed-reservation reuse, removal/recovery and refresh
controls pass. A later narrow graph check prevents a provider from shadowing a
different adapter already found under the same runtime lookup name.

One failed fixture attempt is retained: an immutable bundle copy had mode444 and
could not execute. It failed before starting the copied binary; making only the
task-owned copy executable let the exact matrix pass. No source, pinned artifact,
accepted bundle or product binary was edited by that correction.

The committed [bounded phase runner](../core-build/test-scoped-subjects.sh), raw
unfiltered Go JSON logs, actual command arguments, executable outputs, pinned
reference, fixture corpus, initial/failed attempts, source hashes and accepted
bundle readbacks are all included in the immutable delivery bundle. Canonical
apply/source hashes are documented in `final-build-binding.json`.

## Subsequent qualification

Full upstream ordinary/with_gvisor, API26 NDK/CGO three ABI builds, new Android
API26/35 runtime, client converter/preflight and immutable launch binding,
protect/TUN/TProxy, ARM execution, physical root and release/sign/pin qualification
remain separate gates for this new production patch. The accepted stage6 Android
ELFs qualify only its previous source and are never presented as stage7 binaries.
There are no physical-phone, external-user-VPN or application-source checks here.
