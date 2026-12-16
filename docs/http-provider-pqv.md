# HTTP URI subscriptions with required REALITY verification

When an HTTP proxy provider reads a URI list (plain or base64), a malformed nonempty `pqv` on an otherwise parseable entry no longer discards valid neighbours. Partial admission requires the adapter's specific ML-DSA-65 key error and independent validation of the same top-level key. The importer emits a count, the first affected proxy index and the reason. It never retries the entry without verification.

Provider filters run before admission. Native YAML, errors from other adapter options and `override-expr` failures remain atomic. A change to a required URI key or protocol by an override rejects the update. Ambiguous duplicate or malformed `pqv` query encoding also rejects the update. If nothing usable remains, the previous accepted membership and cache stay in use. A successful partial update caches the original subscription and publishes only the usable adapters.

The group applies its filters to the rejected names as well. On a cold failure, or if filtering leaves only rejected entries, the implicit empty-group route becomes `REJECT`. An explicit `empty-fallback` still governs an empty group. Ordinary empty matches retain their previous behaviour. Native least-load keeps its own fallback policy.

An explicit selection of a rejected name in `select`, `fallback` or `url-test` fails until a new selection or publication resolves it. This also applies when another source in the same group offers the same name. The rejection ends the current TCP or UDP attempt even if the operator switches to a working neighbour immediately afterwards. Ordinary removal without a verification error retains the existing selection behaviour.

The regression tests are in `adapter/outboundgroup/pqv_provider_test.go` and `tunnel/pqv_retry_test.go` after applying the canonical patch. Run `go test -run '^TestPQV' ./adapter/outboundgroup ./tunnel` in that tree.
