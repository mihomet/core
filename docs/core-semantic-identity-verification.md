# Stage7 semantic identity verification

Assigned parent `115edf6a291c29ff193c7523e726725ff597cff8`; the accepted stage6
production baseline is `4c0cb30a180a1c72339d0684acee0153c90ca3bb` and its verified
native result was recorded before this stage began. The stage7 source implementation
is committed locally after that baseline. The exact final production patch is
**688,137 bytes**, SHA-256
`59f4a8485cf6fbef98c4acd13749395b8cde72a81a65833622f58636e1915553`.
Its accepted 566,235-byte prefix remains byte-for-byte exact, SHA-256
`bf6401f6daa0f25f9d27df8b80ccb9069fa4345816df21ccbcd80b87a166b735`.

The final applied Mihomo input contains 1,142 source files. The frozen source input
map and the final build/executable binding are committed as
[`stage7-source-inputs.json`](../core-build/stage7-source-inputs.json) and
[`stage7-final-build-binding.json`](../core-build/stage7-final-build-binding.json).
The final canonical patch was applied to a clean archive and every resulting file
matched the executed source map. Five earlier independent provider/graph regressions
remain exact in the accepted prefix. The additional original mapped-subject
regression is preserved unchanged in the stage7 delta; its SHA-256 is
`36ea18e8808a4f46c612bd11a17dee382bb428bdf50180c1e342596c3be4ea3c`.

The scoped schema and downstream contract are specified in
[core-scoped-subjects.md](core-scoped-subjects.md). The explicit pair
`(scope, original tag)` drives subject selection, prefixes, cost rules, ordering
and ties. Actual runtime adapter identity remains responsible for lookup, graph,
fallback, publication and TCP/UDP traffic. A scoped `subject-map` requires both
exact finite-observatory revision 1 and scoped-subjects revision 1. Existing
finite-observatory revision 1 without `subject-map` retains its accepted Name-based
meaning. No Android or application source/pin was changed.

## Source tests and reference

The accepted Mihomo base is `0455d0d28c4526937380505153e65a843d8612e8`; the pinned
Xray reference is `a4a3dff5b20c2faae567b742c172c7b95e75c083`. The final source run
used the pinned Go 1.26.12 container
`golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f`.
Ordinary tests passed in all 8 affected packages with 496 test/subtest pass events,
zero skips and zero failures. Race tests passed at count 3 in the same 8 packages
with 1,488 pass events, zero skips and zero failures. `go vet` and the source-matched
Linux/amd64 build both exited 0. Raw JSON event logs, build information, exact
commands, container limits and source input hashes are in the delivery bundle.

The real pinned Xray reference exercised actual config construction,
`WeightManager`, least-load selection and `Manager.Select` for 9 shared cases.
The reference corpus includes 1,187 pinned Xray files unchanged and only its two
existing test bridge files. It passed without changing pinned algorithm sources.
Core tests cover original-tag costs and tie behavior, runtime-name disagreement,
scopes and aliases, provider refresh/removal/replacement, epochs and coherent
publication, graph cycles, bounded reservations and teardown. Basic and burst
loopback HTTP cases return the actual intended adapter; controlled TCP and UDP
payloads and per-call counters verify which adapter carried traffic. The synthetic
client fixtures preserve exact expected configs and admission/membership behavior.

The additional actual unresolved-mapped-subject regression was first reproduced
against the prior implementation: a missing mapped runtime target was accepted
when an unrelated provider existed. The unchanged original test now passes with
legitimate provider-resolution and reservation-reuse controls. Its ordinary and
race-count-3 results are retained with the final run evidence. The stock control
accepted a standalone unknown `required-capabilities` marker, while it rejected
some mapped-observatory configs; therefore a marker cannot guarantee fail-closed
behavior and the application must preflight the exact selected executable.

## Executable capability and parser gate

The final new Linux/amd64 executable is **71,935,271 bytes**, SHA-256
`3bd275afcc25a6c29b37dd86164f40950c3a3b9bc6f5c2edd576594fa9359d6c`. The same
actual bytes were used by the corrected local verifier and the independent
coordinator readback. The unchanged accepted-stage5 executable was
`9ec569ce35cf2826a43710115355cda3ba36867952d8a8f9a128cd592ab11570`; the stock
control was `1d62f0df508e3837eab605fcb148d2e0dc284b175ef47044c0ad9995223bc8a4`.
These host binaries are test controls, not Android artifacts.

The corrected verifier completed **42 parser admissions**: 14 actual config
rows against stock, accepted-old and new executables. Standalone
`scoped-only-requirement` is accepted by new and stock; it contains no `subject-map`
and therefore does not activate mapping constraints. Mapping cases missing either
required capability remain negative for all three binaries. Legacy finite-only
configuration preserves old Name semantics. Same-path, same-version held-image
sequences were old→new→old `[false, true, false]` and new→old→new
`[true, false, true]`; after atomic path replacement, the held new FD continued to
report the new capability while the path reported accepted-old. Authenticated
loopback `/version` matched CLI output for both Mihomet controls: missing, wrong
and wrong-scheme credentials returned 401; the correct Bearer token returned 200.
Both owned controller processes exited 0 and were reaped. The raw local run is in
`executable/corrected-local/`; the independent coordinator result is in
`executable/independent-readback/` in the immutable bundle.

An earlier verifier attempt failed on an incorrect test expectation for the
standalone scoped capability. The actual new executable accepted it correctly.
The corrected expectation admits `{new, stock}` for that row, leaves the two
mapping-with-missing-capability cases unchanged, and the rerun passed. The failed
log and pre-correction verifier are retained as harness-defect evidence; production
semantics were not changed to satisfy the bad expectation.

The actual verification commands, all run under one outer shared lock with Docker
limited to 2 CPU and 3 GiB, `GOMAXPROCS=2`, `GOMEMLIMIT=2GiB` and Go `-p 2`, were:

```sh
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  sh /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/semantic-identity-stage7/final-attempt-4/run-go.sh

flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  sh /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/semantic-identity-stage7/reference-final/run.sh

flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  docker run --rm --init --network=none --cpus=2 --memory=3g \
  -v /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/semantic-identity-stage7/final-attempt-4:/work \
  -e GOMAXPROCS=2 -e GOMEMLIMIT=2GiB -e GOFLAGS=-p=2 -w /work \
  golang@sha256:5f240956f965ebed294243ca174e775f8357e25d3a7bce8923d69c0909b08f7f \
  python3 /work/scripts/verify-scoped-subject-capabilities.py \
  --new /work/bin/core --accepted /work/bin/accepted --stock /work/bin/stock \
  --fixtures /work/mihomo/config/testdata/scoped-subjects \
  --output /work/executable-evidence-corrected-1
```

The local corrected verifier script SHA-256 is
`8d7d68b7f4d2825e90713e1234e675b4cf1d9a8d593abc07ae10919dd46485d2`; the
base capability helper SHA-256 is
`8c2f8d6b2b18f68168bf44ec8232586198a6fda319890f03cb0cf9422174b776`. The
independent result records its own corrected verifier digest and the same three
binary identities. The stage5 and stage6 immutable bundles remain unchanged.

## Scope limits and next gates

This completes host-side source, reference, controlled-traffic and executable
capability evidence for this stage. It does not qualify Android builds or runtime
for the new patch. Full upstream ordinary/`with_gvisor`, three ABI/API26 NDK/CGO
builds, new API26/35 Android runtime, app converter/preflight and immutable launch
binding, protect/TUN/TProxy, ARM execution, physical-root and release/sign/pin
qualification remain separate gates. The accepted stage6 Android ELFs qualify
only their earlier source and are not stage7 artifacts. No application source,
pin, release, phone or external user VPN was changed or used.

The immutable stage7 delivery bundle contains the exact committed repository,
canonical patch and prefix, the source-input hash map, Xray provenance and vectors,
raw ordinary/race/reference/executable results, the independent corrected
verifier result, and the classified failed harness attempt. Its checksum manifest
and read-only readback receipt are delivered beside this repository in the
Codex outputs directory.
