# Executable capability contract, schema 1

For the [current integration](xray-runtime-compatibility-plan.md), Android and
Linux builds from this source report seven revision-1 IDs: the initial two,
finite observatories, scoped subjects, Android UID matching, DNS non-IP queries
and explicit DNS capture.
The example reports and test matrices are specific to their named stages.

Stage 4 introduced discovery for the executable selected by the client.
Each contract covers a defined subset of Xray behavior. Application integration, app pin, release and Android/device work
are separate gates. Accepted parent: `84085003dfbec903e0b5f275aa49233cb7b0f06d`;
its 289,580-byte canonical patch is an exact prefix of the stage 4 patch (SHA-256
`a4c7cce005ba1c297486ae7ccf50a1c4e46e8cc9844b1041e5f6615996748083`).
Stage 4 Mihomo source: `0455d0d28c4526937380505153e65a843d8612e8` / v1.19.34.

## Discovery schema and source of truth

Run the selected executable with `-capabilities`. On success it exits 0 after
writing exactly one JSON document and a newline to stdout, with no status log.
This branch is the first action in main, before resolver setup, maxprocs,
profile/home initialization, decoding a profile, controller/listener creation,
provider/observer registration or post-up scripts. Normal Go package/flag
initialization still occurs; this is not an OS sandbox or an attestation API.
Valid capability discovery takes precedence over `-v`/`-t` and valid profile
flags. Unknown CLI flags still fail through the ordinary Go flag parser.

Historical stage-4 report example (stage 5 adds its independent entry below):

```sh
./selected-core -capabilities
```

```json
{
  "meta": true,
  "version": "v1.19.34-local-capability-probe",
  "schemaVersion": 1,
  "implementation": "mihomet-core",
  "capabilities": [
    {"id": "mihomet.least-load.native-bounded-burst", "revision": 1},
    {"id": "mihomet.reality.mldsa65-verify", "revision": 1}
  ]
}
```

`meta` and `version` retain the existing `/version` types and meanings.
`version` is the existing build-stamped `constant.Version`; it is not a feature
predicate. The report omits build paths, toolchain/private build metadata,
HWID, subscription data, secrets and the active configuration. Contract
revision is a positive uint32 and is matched **exactly**. A later revision does
not implicitly satisfy an earlier one; compatible old revisions must remain
explicitly advertised if introduced. IDs are stable, case-sensitive and each
appears once. Capability order has no semantic meaning. Consumers must parse
JSON, not search text for an ID. Unknown additive report fields/IDs may be
ignored after validating known fields and uniqueness; an unknown schema,
missing/malformed required field, missing required ID/revision or failed
process must reject the feature request. No dependency on the order of fields
or an upstream version string is allowed.

`constant.CoreCapabilities()` is the single producer of CLI and REST reports
and the registry consulted by requirement validation. It returns an owned
slice: callers cannot mutate the registry by editing a returned report.
There is no independent hardcoded REST list, environment feature override or
config-based way to enable an unavailable feature.

`GET /version` adds these fields to its existing response inside the existing
controller route group. With a configured TCP/TLS controller secret, missing
or wrong Bearer credentials return 401; correct credentials return the same
report as the CLI. No new public endpoint or authentication bypass is added.
Existing empty-secret and trusted Unix/named-pipe controller behavior is
unchanged. Clients should configure a secret for network controllers.

```sh
curl -H 'Authorization: Bearer synthetic-controller-secret' \
  http://127.0.0.1:9090/version
```

The URL/secret above are illustrative synthetic values, not new defaults.
REST is useful for confirming the process a client already owns. It is not
pre-launch executable identity evidence when another process can answer it.

## Stage-4 contracts and retained limits

| ID | Revision | Actual contract and evidence |
| --- | --- | --- |
| `mihomet.least-load.native-bounded-burst` | 1 | Strict native `type: load-balance`, `strategy: least-load`; accepted costs/expected/baselines model, explicit fallback/fail-closed TCP/UDP admission, provider-owned precise bounded observer, validated graph and teardown. Stage-3 runtime/reference evidence plus stage-4 required-config/real admission/HEAD/TCP echo and unsupported-policy tests. |
| `mihomet.reality.mldsa65-verify` | 1 | Optional REALITY ML-DSA-65 server certificate extension verification via `reality-opts.mldsa65-verify` and corresponding accepted URI/JSON conversion; verified key/public-key/constructor/transport restrictions. The accepted REALITY verification record covers crypto and real pinned Xray loopback handshakes; stage 4 tests only requirement-to-parser wiring, malformed key and unsupported WebSocket rejection. |

The native observer remains **bounded-burst**, HEAD only, interval 10 s–1 h,
sampling 1–64, timeout >0 and <=5 min, HTTP(S) URL <=2,048 bytes, <=28 status
ranges, no connectivity and no unified-delay. Its initial/jittered schedule,
ten-request shared worker saturation and Mihomo HTTP/TLS/status/timeout
measurement restrictions remain described in the observer record. Per config:
32 native groups, 16 observed providers, 64 leases, 65,536 reserved sample slots;
per provider: 4 policies, 64 registrations, 256 nodes, 10 inflight checks.
Costs/baselines have at most 64 entries; cost matches have at most 2,048 bytes.
DNS discovery visits distinct actual adapters and route preparation explicitly
rejects paths beyond depth 64 before leaf dial. See the runtime verification
record for exact root/leaf counting, selection, graph and reload behavior.

REALITY needs a valid X25519 public-key and a valid unpadded base64url
ML-DSA-65 public verification key when verification is requested. Missing or
malformed key material and unsupported WebSocket combinations remain errors.
The capability does not promise every outbound/transport/server combination,
Android execution, complete VLESS application semantics or the absence of
other conversion losses. No crypto or transport source changed in stage 4.
The earlier [REALITY verification](reality-mldsa65-verification.md) is reused;
its completed large suites were not rerun.

Neither ID advertises basic observer mapping or unrestricted/exact imported
Xray burst/measurement/cadence/saturation/transport semantics. Capability
presence does not relax parser limits, invent missing observer settings, turn
native bounded-burst into another cadence, or manufacture fallback groups.

## Native configuration requirements

A future client may add a top-level requirement list to the full YAML profile:

```yaml
required-capabilities:
  - id: mihomet.least-load.native-bounded-burst
    revision: 1
  - id: mihomet.reality.mldsa65-verify
    revision: 1
```

This is an additional check in a new core. It is **not** a fail-closed mechanism
for old cores. Omission and `[]` keep legacy config defaults. At most 32 entries
are allowed; each must be exactly an `id`/`revision` mapping. The ID is a string
of 1–96 ASCII bytes, begins with a lowercase letter, continues with lowercase
letters/digits or single `.`/`-` separators, and cannot end with a separator.
Revision uses a canonical positive decimal uint32 YAML integer. Quoted
numbers, floats, booleans, nulls, zero, signs, leading zeroes, nondecimal and
overflowing numbers are rejected. IDs cannot repeat even with a different
revision. Unknown IDs/revisions/fields and malformed shapes fail. Entry/key/
value aliases and entry merges are rejected; ordinary top-level config merge
resolution is retained and inherited requirements are validated. Duplicate
root keys fail through YAML decoding. The requirement list is not accepted
through a runtime PATCH of unrelated general settings; full config updates
use the same parser as startup.

`UnmarshalRawConfig` validates the captured raw YAML node before returning;
`ParseRawConfig` revalidates before any general/provider/group/observer/listener
parse work. Programmatic raw-node odd mappings, nil children and inconsistent
scalar shapes fail with a typed error instead of indexing/panicking. Work is
bounded to 32 entries and exactly four mapping content nodes per entry.

Errors are `*constant.CapabilityRequirementError`, carrying an entry index and
a fixed reason, with context such as
`required-capabilities[0]: unsupported capability`. They do not echo the raw
ID/value/unknown field or profile input. General YAML syntax/decryption errors
retain upstream behavior and are not claimed to be universally redacted.
Full authenticated `PUT /configs` returns 400 on unsupported requirements
before replacing live state; an earlier valid controller remains available.

## Mandatory client preflight

The pinned old core ignores unknown top-level YAML, including this marker.
An old executable can accept a profile requiring an unavailable capability;
a known old error on one strategy does not protect another ignored option.
Therefore the next app stage must implement all of these admission steps for
**both bundled and root-updated** selection, including replacements:

1. Resolve the executable that will actually be launched. Verify its normal
   integrity/trust chain separately; a signed manifest or version string does
   not prove capabilities. Stage 4's binaries are unsigned local test evidence.
2. Run that executable's `-capabilities` before sending profile/secret/HWID or
   allowing startup. Use a sanitized environment, no profile args or secrets,
   a bounded output buffer and timeout. Unknown flag, nonzero exit, timeout,
   extra/non-JSON output, unknown schema, malformed fields, duplicates, or a
   missing exact required ID/revision must fail closed with a client error.
3. Keep the executable identity stable through discovery and launch: privately
   owned immutable content or a verified executable handle/controlled atomic
   installation. A path/version-only cache cannot survive replacement. If
   content/inode/selection changes, repeat integrity checks and preflight of
   the newly selected file. Do not query a bundled binary then launch a root
   update, or reuse another process's REST response. A hash observed before
   and after testing alone does not solve a hostile replacement race; the
   future client must own the install/launch lifecycle.
4. Derive requirements from actual requested behavior, require only supported
   native mappings, then send the full config with `required-capabilities` as
   defense in depth. Refuse unsupported/exact Xray semantics instead of
   dropping them, guessing measurements or adding dummy unused proxy groups.
5. Bind controller readiness/authentication to the process launched by this
   client. Authenticated `/version` can cross-check its report afterward; it
   cannot replace executable preflight. Repeat these gates after binary
   replacement, app restart or a bundled/root selection change.

The executable matrix below replaces one selected path new → pinned old →
accepted parent → new while all binaries deliberately carry the **same**
synthetic version. Preflight must admit/reject/reject/admit. The harness checks
content hashes around each serial operation; it does not implement Android's
future installation/TOCTOU defense.

## Actual old/new matrix and verification

All actual executable checks passed, runner exit **0**, on 2026-12-12 local
(UTC log timestamps are 2026-12-11). Three Linux/amd64 executables were built
with Go 1.26.12, `-trimpath -buildvcs=false` and the identical synthetic
`constant.Version=v1.19.34-local-capability-probe`:

| Binary | Source | Bytes | SHA-256 |
| --- | --- | ---: | --- |
| old | Unpatched pinned Mihomo `0455d0d` | 71,037,821 | `1d62f0df508e3837eab605fcb148d2e0dc284b175ef47044c0ad9995223bc8a4` |
| parent | Pinned source + accepted `8408500` patch | 71,387,446 | `2abd12050cf159d193d9c087f259b50385f50d20c0596e889cab037b2999e9ac` |
| new | Pinned source + stage-4 canonical patch | 71,400,999 | `06ddb5a8bf2ef1f358c346a7e9a7ee40457c5af047b4ffe740718f9054501e65` |

These are unsigned local build/test artifacts, not release binaries or an app
pin. Full hashes disambiguate binaries carrying the same version. The actual
27-case matrix (exit codes, no mocked parser/discovery) is:

| Actual operation | old | accepted parent | new |
| --- | --- | --- | --- |
| Legacy default config, no marker | 0 | 0 | 0 |
| Unknown required capability | 0, marker ignored | 0, marker ignored | 1, unsupported capability |
| Future native contract revision 2 | 0, ignored | 0, ignored | 1, unsupported revision |
| Null requirement list | 0, ignored | 0, ignored | 1, expected sequence |
| Native revision-1 marker only | 0, ignored | 0, ignored | 0, validated |
| REALITY revision-1 marker only | 0, ignored | 0, ignored | 0, validated |
| Real native least-load YAML | 1, unsupported strategy | 0 | 0 |
| Native method GET with revision-1 marker | 1 | 1 | 1, still unsupported |
| REALITY required but invalid verification key | 0, option ignored | 1 | 1 |

Additionally, old/parent `-capabilities` exits **2** (unknown flag), new exits
**0** with JSON. Same selected path replacement yields
**admit/reject/reject/admit** for new/old/parent/new, without any version change.
Each actual controller returns **401** for missing/wrong credentials or Basic
instead of Bearer and **200** for correct Bearer. Old/parent responses only
have legacy meta/version; new response equals early executable CLI discovery.
An authenticated new `PUT /configs` with an unknown requirement returns **400**
without echoing the private canary or replacing its working controller.

Three early CLI cases pass while a profile FIFO or stdin remains unread, or
invalid base64/age/controller/post-up overrides are present. No configuration
home or post-up marker is created, stdout is one JSON document and stderr is
empty. No secrets/canary/path values appear in JSON. The test keeps stdin open
and uses a timeout, so waiting for input cannot be mistaken for completion.
All controller subprocesses exit cleanly and their loopback ports close.

All ordinary tests of the changed `constant`, `config` and `hub/route` packages
passed: **19 named tests** with subtests, including **three unchanged independent
acceptance tests**. Focused capability/parser/runtime/auth tests pass race
**count=3**; vet passes for the executable and these three packages.

| Package | Ordinary | Focused race count=3 |
| --- | --- | --- |
| `constant` | PASS, 0.006 s | PASS, 1.066 s |
| `config` | PASS, 0.082 s | PASS, 1.265 s |
| `hub/route` | PASS, 0.012 s | PASS, 1.070 s |

Meaningful checks include an actual parsed required native config failing
admission before observations, then provider-owned HEAD observation and native
TCP echo; requirements cannot relax cadence/method/unified-delay/sampling
constraints. Required REALITY configs exercise valid TCP construction, malformed
key and unsupported WebSocket rejection against the existing production parser.
Unknown requirements outrank unrelated general/provider/listener errors and
stop `hub.Parse` before ApplyConfig. Auth tests execute the real router and
reload handler. Concurrent report mutation/serialization/requirement validation
and actual native collection exercise race paths. Focused statement coverage
is 34/39 in the registry and 36/38 in raw requirement validation; these are not
whole-core coverage claims.

An independent review found a programmatic `yaml.MappingNode` with odd Content
could panic at `entry.Content[j+1]`. Bounded shape validation now rejects odd,
oversized and nil-child nodes with typed errors before indexing. Its original
probe, SHA-256
`5b2b7ea0a94ec1b7608a482fcfaa2454450bb52fd412dcf6493a12dd1075df11`, was copied
unchanged and passed ordinary/race in the final archive. The initial independent
probe's failure log is retained separately from the successful final run. An
earlier local test setup needed the existing executor go:linkname connected;
the external integration test imports its actual executor, rather than adding
a production stub. The successful run includes both internal raw-node and
external parser/runtime paths. Completed ML-DSA crypto/reference suites and
the unchanged full stage-3 74-test run were not repeated.

## Reproduction and artifacts

The reproducible runner exports three fresh pinned source archives, validates
the accepted prefix, applies the exact new canonical patch, performs Go checks
and sequential builds, then runs the executable matrix. It holds exactly one
outer resource lock for the entire sequence. The live AVD wait was polled,
never restarted or interrupted. Actual invocation from the core worktree:

```bash
set -o pipefail
CAPABILITIES_WORK_PARENT=/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/capabilities-qjry9mt9 \
CAPABILITIES_KEEP_WORK=1 \
CAPABILITIES_INDEPENDENT_TEST=/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/capabilities-qjry9mt9/independent/coordinator_capabilities_test.go \
flock -x /home/misha/Projects/mihomet-collaboration/build-resources.lock \
  ./core-build/test-core-capabilities.sh /tmp/mihomo-upstream-1.19.34 \
  2>&1 | tee /home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/capabilities-qjry9mt9/final-run-attempt1.log
```

The retained fresh run is
`/home/misha/Documents/Codex/2026-12-11/mihomet-core-2/work/capabilities-qjry9mt9/mihomet-capabilities.SHr6aX`.
The runner's relevant commands are:

```bash
# Inside one sequential golang:1.26 container, 2 CPU / 3 GiB:
# GOMAXPROCS=2 GOMEMLIMIT=2GiB GOFLAGS=-p=2 GOTOOLCHAIN=local
# Separate pinned module/build cache volumes; no child flock.
go test -mod=readonly -p 2 -count=1 -timeout 120s -v \
  -coverprofile=/work/capabilities.cover ./constant ./config ./hub/route
go test -mod=readonly -p 2 -race -count=3 -timeout 120s \
  -run '^(TestCapabilities|TestCoreCapabilities|TestCoordinatorCapabilities)' \
  ./constant ./config ./hub/route
go vet -mod=readonly -p 2 . ./constant ./config ./hub/route
# Run separately in each new, old, parent source directory:
go build -mod=readonly -p 2 -trimpath -buildvcs=false \
  -ldflags '-X github.com/metacubex/mihomo/constant.Version=v1.19.34-local-capability-probe' \
  -o /work/bin/new .  # old/parent use their matching output names

# Still under the same outer lock, after container exit:
GOMAXPROCS=2 GOMEMLIMIT=2GiB python3 core-build/verify-core-capabilities.py \
  --new "$RUN/bin/new" --old "$RUN/bin/old" --parent "$RUN/bin/parent" \
  --output "$RUN/executable-evidence"
```

Here `$RUN` is the retained run above. The Python verifier is a test harness,
not an application feature or a replacement-safe client launcher. It runs
27 real `-t` parses, early CLI probes, selected-path replacement and three
actual loopback-only controllers; it does not use the retired smoke harness,
external user VPN, physical phone or ADB.

The canonical patch is **317,723 bytes**, SHA-256
`5d77bb778f5cb9784854cee4b48fd5cc55e7463167f6f26cc537b192a5d605a8`.
Its accepted **289,580-byte** prefix and earlier stage-2
**192,906-byte** prefix remain byte-for-byte. `git apply --check` and apply
on a clean pinned archive passed; all **60 unique patched paths** match the
tested source byte-for-byte. The stage-4 delta touches nine upstream files,
including tests. No upstream crypto/transport/runtime-selection source changed.
`canonical-apply.json` records every source digest and equality assertion;
`executable-evidence/result.json` records all actual binary hashes and matrix
exit codes. `go-test-results.json`, the full runner log and the independent
probe provenance preserve verification scope. Source/outer patch whitespace,
gofmt, shell syntax and Python compile checks pass.

All owned Go/build/race/vet/controller processes and the build container exited,
and the outer flock released the shared lock. A nonblocking probe afterward
found the shared lock busy; this is not a claim that other threads are idle.
The final local commit identity and bundle digests are recorded in the output
bundle's commit/result records; its source is identified here by exact patch
and executable hashes rather than a circular self-referential commit hash.


## Work remaining at stage 4

The next client stage still needs actual bundled/root-updated selection,
replacement-safe preflight and localized failure handling; no client code was
changed here. At stage 4, imported Xray basic/burst
observer/measurement/cadence remained open; the finite source-level stage-5 delta below closes that defined domain.
Unrestricted lossless import, complete upstream certification, fresh
Android API26/three-ABI builds, emulator/client VPN/TProxy gates and release
remain separate mandatory work. This stage does not close them with feature
bits, host builds, synthetic loopback or prior Android artifacts.


## Stage 5 finite observatory extension (source verified)

The new independent contract is
`mihomet.least-load.xray-observatory-finite`, exact revision **1**. Both earlier
IDs and revisions above retain their stage-4 meanings. A new report includes
this entry in the same `CoreCapabilities()` registry used by early CLI,
authenticated `/version` and strict `required-capabilities` validation. The
capability does not reinterpret the bounded-burst ID as Xray measurements.

This contract covers the strict named `xray-observatories` basic/burst schema
and separate balancer prefix selectors, actual GET/HEAD/navigation/status/
redirect/body/default-TLS measurement policies, finite no-queue cadence,
shared ownership and the accepted leastLoad model. Its finite limits,
explicit stricter cancellation/refresh behavior and deployment gaps are in
[xray-observer-compatibility.md](xray-observer-compatibility.md). In particular,
public `connectivity` remains an admission error until a qualified client
routing/protect hook exists. Unknown or conflicting fields and unsupported
resource reservations fail before background work. This ID never promises
lossless import of an arbitrary Xray profile or a qualified Android build.

The stage-5 actual-binary matrix adds required-only, basic native, burst GET,
unsupported method, unprotected connectivity, empty subjects, future revision,
existing bounded native and an unused observer declaration. Pinned old ignores
required-only/future/unused observer YAML. Accepted stage 4 rejects the unknown
new required ID. The new binary validates the contract and rejects unused or
unsupported declarations. Old/core YAML parsing is not a substitute for client
preflight of the selected executable.

The Linux executable harness now holds an executable file descriptor through
discovery/launch and checks the launched `/proc/PID/exe` image after replacing
its pathname. Held-fd launch retains the new contract while ordinary path launch
sees the replacement. This is host test evidence for identity handling; actual
Android bundled/root-updated installation and preflight were separate
client work at stage 5. Final graph-followup source/build/evidence binding passes: the
freshly built binary executes all 30 matrix rows and controller/reload checks. Exact final
patch/binary hashes, commands and limits are recorded in the measurement
record; earlier stage-4/checkpoint matrices above remain historical evidence.

Stage7 adds the separate `mihomet.least-load.scoped-subjects` exact revision1
contract. Its [RU/EN schema and client requirements](core-scoped-subjects.md) keep
original scoped tags for selection/cost/tie and real runtime adapters for traffic.
Existing capabilities retain revision1 semantics. A `subject-map` is accepted
only when the configuration explicitly requires both finite-observatory revision1
and scoped-subjects revision1; finite revision1 without `subject-map` keeps its
Name-based behavior. Clients still preflight both exact capabilities on the actual
opened selected image. New executable source qualification and later
Android/client qualification are tracked in
[stage7 verification](core-semantic-identity-verification.md).

## Android owner UID extension

`mihomet.android.connection-owner-uid` revision **1** covers the optional
`-android-uid-socket` protocol and independent Android socket UID matching
when process information is unavailable. Require it for per-app UID rules
on all supported Android versions, including launches without that flag.
The standalone Linux build exposes the same transport for integration tests.
[Android routing and protocol](android-uid-routing.md) describes the mode
selection, wire format and device-dependent limits.

## DNS non-IP queries

`mihomet.dns.xray-non-ip-query` revision **1** applies to a static proxy
in `proxies`, not to global DNS settings. For example:

```yaml
required-capabilities:
  - {id: mihomet.dns.xray-non-ip-query, revision: 1}
proxies:
  - {name: dns-out, type: dns, xray-non-ip-query: empty}
rules:
  - DST-PORT,53,dns-out
  - MATCH,REJECT
```

Check the selected executable before using the field. An older parser may
ignore unknown keys. Requiring the capability checks availability; it does
not enable a policy. Only the proxy field selects behavior, independently
for each outbound. Values are exact, case-sensitive strings.

| Field | Single-question DNS QUERY other than A or AAAA | Xray `a4a3dff5` control |
| --- | --- | --- |
| omitted | Use the existing Mihomo DNS service | No equivalence implied |
| `empty` | Empty NOERROR (0) | DNS outbound with `{}` settings |
| `reject` | Empty REFUSED (5) | Legacy `nonIPQuery: reject` |
| `drop` | No UDP datagram or TCP reply frame. Continue reading the same TCP stream. | Legacy `nonIPQuery: drop` |

`empty` names Xray's default **behavior**, not an Xray configuration
literal or an empty YAML string. The two replies preserve the ID and
question, set QR/AA/RD/RA and contain no resource records. The explicit
policies handle non-address questions before calling Mihomo's DNS service.
A and AAAA still use the service. Ambiguous multi-question requests are
not forwarded in these modes. Existing framing and UDP size limits apply.

When any static proxy opts in, UDP senders are separated by the proxy-map
generation, inbound, source and destination, including the explicit proxy
and rule selection. Otherwise Mihomo can reuse the first outbound for a
different destination on the same socket. This affects UDP session reuse
for the whole opted-in profile. Existing TCP connections keep their selected
outbound. This is not per-message re-evaluation of mutable selectors.

The field is not supported on other proxy types, groups, providers or
overrides. Do not combine it with a remote server, dialer, multiplexing or
Xray DNS options. The contract does not implement `skip`, DNS `rules`,
nonempty `blockTypes`, rewrite or Xray's resolver. Android DNS capture uses
the separate opt-in contract below.

## Explicit DNS capture, integration candidate

`mihomet.dns.xray-capture` revision **1** extends a named static DNS policy
to the local DNS listener and the TUN DNS relay. Both DNS capability IDs
are required. The root field `xray-dns-capture: dns-out` selects the named
outbound, with DNS enabled, rule mode and a `DST-PORT,53,dns-out` rule.
This field explicitly applies the policy before routing at those DNS entry
points. Earlier routing exceptions do not narrow capture. Ordinary DNS
outbounds and the controller resolver remain independent.

The Android Xray converter emits this opt-in only for an unconditional
destination-port-53 rule that is first in the source policy. Conditional,
shadowed and duplicate policy routes are refused. App-managed direct-domain
and UID rules keep their route-table order, and do not bypass DNS capture.
A native profile author must choose whether this device-wide DNS behavior
is appropriate before adding the capture field.

Service and capture policy are published together. Existing capture TCP
streams read the current pair for each frame after reload. A statically
selected DNS outbound keeps its own policy.

The x86_64 integration candidate and older pinned core were exercised on
API 35. API 26 verification is recorded separately in the app integration
evidence. These checks do not qualify ARM, physical root or TProxy, and the
application's bundled-core pin remains unchanged.
