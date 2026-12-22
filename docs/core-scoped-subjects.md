# Scoped original Xray subjects / Исходные Xray subjects

Stage7 adds `mihomet.least-load.scoped-subjects` **revision 1** as a separate,
explicit finite contract. A scoped `subject-map` requires both finite-observatory
revision 1 and scoped-subjects revision 1; the new identity meaning does not modify
the former capability. Existing `mihomet.least-load.xray-observatory-finite`
revision 1 and bounded-burst revision 1 keep their accepted Name-based meaning
when `subject-map` is absent. Platform/client qualification of this new patch
remains a subsequent gate.

```yaml
required-capabilities:
  - {id: mihomet.least-load.xray-observatory-finite, revision: 1}
  - {id: mihomet.least-load.scoped-subjects, revision: 1}
proxies:
  - {name: 'Display Ω (2)', type: direct}
xray-observatories:
  imported:
    mode: basic
    subject-selector: ['original/']
    subject-map:
      scope: 'explicit-source/東京'
      entries:
        - {tag: 'original/edge x0.25', proxy: 'Display Ω (2)'}
proxy-groups:
  - name: choose
    type: load-balance
    strategy: least-load
    fallback: DIRECT
    least-load:
      observatory: imported
      selector: ['original/']
      costs: [{match: 'x[0-9]+(\.[0-9]+)?', regexp: true, value: 0}]
      expected: 1
```

## English contract

The explicit pair `(scope, tag)` identifies an original logical Xray outbound.
An observatory contains exactly one scope. Its subject selector, a borrowing
balancer's selector, basic serial ordering, ordered substring/Go-regexp costs,
auto numeric extraction and lexical tie use the **original tag bytes**. Runtime
remarks and allocated names do not enter that math. Scope separates independent
source graphs; it is supplied by the client and is never derived from service,
account, tier or label. Different scopes may contain the same original tag when
their runtime adapters are distinct.

`proxy` refers to one unique actual runtime leaf adapter. Lookup, controller
names/JSON, fallback references, dialer-proxy edges, graph vertices, membership
revisions and TCP/UDP use that adapter and its existing `Name()`. The model's
result maps back to that actual pointer. Changing remarks does not rewrite an
original regex. An unknown mapping, duplicate original tag, ambiguous runtime
identity or contradictory scoped declaration fails admission before activation. A
scoped map without either exact capability is refused. Existing finite-observatory
revision1 declarations without a map remain accepted unchanged.
Across observatories, the same `(scope, tag)` must map to the same runtime name;
one runtime name cannot alias different scoped subjects. Unmapped adapters are
outside this observer's selection. Identical endpoint credentials under different
original tags still require distinct adapters; observer-only subjects participate
in this rule even if no balancer selects them.

Each original outbound must resolve to **one configured leaf**. Mapping a select,
load-balance or other group, a runtime-name list, or the same tag to multiple
leaves is rejected. A client must reject an original outbound expanded into
multiple users/servers/endpoints: this contract defines no internal selection
policy for that logical pool. Core validates the supplied graph; it cannot infer
omitted original endpoints from a client that sends only one flattened variant.
Client admission must check original cardinality before generating this schema.
Named configured `direct`, `reject` and `reject-drop` leaves retain distinct
identities. Generated global DIRECT/REJECT adapters are available as explicit
fallbacks but cannot stand in for several original subject tags.

All entries, including entries outside the subject selector, must resolve against
a coherent **initial actual** static/provider membership. An unrelated provider
cannot make a missing runtime target acceptable. Providers must already expose
the target in their owned initial snapshot (for example an inline payload).
An unresolved remote/empty provider is refused; config parsing does not add a
network fetch to make it resolve. Initial snapshot validation uses at most four
revision-checked attempts, returning a typed publication refusal under contention.
Graph validation repeats the initial resolution gate before activation.

After successful admission, provider removal leaves that subject unobserved and
ineligible; other remaining subjects and the explicit fallback follow the existing
finite strategy. Restoring or replacing the actual pointer retires the previous
observation generation and starts with no stale liveness or RTT. A no-op/excluded
publication preserves the existing generation. The accepted coherent publication,
cycle validation, four-attempt selection refusal and lease cancellation contracts
remain in effect. Final lease release joins inflight requests and timers. Reload
with a changed scope/tag creates a new owner/epoch; saved snapshots remain copies.

Bounds are UTF-8 scope 1..256 bytes, original tag 1..2048 bytes, runtime name
1..256 bytes, and 1..256 mapping entries per declaration. Original tags and scopes
preserve escaped controls, commas and Unicode exactly within those limits.
Malformed UTF-8, YAML aliases/anchors/nulls/duplicate or unknown fields are refused;
there is no sanitization. The existing limits remain four observers, 64 selectors
per policy/group, 256-byte prefixes, 256 selected subjects per observer, sixteen
providers, 8192 reserved requests and 65536 total sample slots. The strict subtree
has an 8192-node budget, bounded depth and sequences of at most 256 elements.

Before emitting this configuration, the client must query the **actual selected
executable** using its strict CLI discovery and require exact finite revision 1
plus scoped-subjects revision 1. It must bind discovery/admission/launch to the
same opened immutable image and validate the authenticated controller `/version`
against that launched image. A path, version string or YAML marker is insufficient.
Older stock cores ignore unknown top-level YAML. Older accepted cores report
finite revision 1 but lack scoped-subjects; they must be refused for this mapping.
The host evidence exercises old→new→old and new→old→new with equal path/version,
held FD execution and actual parser admission. Android binding/preflight remains
assigned to a later client/platform stage.

## Контракт на русском

Пара `(scope, tag)` задаёт исходный logical outbound. В одном observatory только
один явно заданный scope. Prefix selectors, порядок basic-проб, ordered costs,
Go regexp, извлечение auto-числа и lexical tie получают **исходный tag без
изменений**. Runtime names и remarks отвечают за поиск, API, graph/dialer/fallback,
публикацию и настоящий TCP/UDP. Результат модели возвращает исходный actual adapter.
Одинаковые tags в разных scopes допустимы при разных runtime adapters. Повторное
объявление одного scoped subject должно ссылаться на тот же runtime name;
один adapter нельзя использовать как разные scoped subjects.

Один original outbound соответствует одному настроенному leaf. Несколько
endpoints/users/servers внутри logical outbound клиент обязан отклонить до
генерации: внутренний выбор между ними в этом контракте не определён. Группа,
список proxy и повторное отображение tag отклоняются ядром. Ядро проверяет
полученный граф; незаявленные клиентом исходные варианты восстановить невозможно.
Equal credentials не разрешают dedup разных tags, включая observer-only subjects.
Если provider публикует тот же runtime name, что уже разрешён в actual runtime lookup,
но указывает на другой adapter, такой shadowing отклоняется. Для original DIRECT/REJECT нужны отдельные именованные adapters. Глобальные
встроенные DIRECT/REJECT остаются возможными явными fallback.

Каждая запись должна разрешиться в согласованном начальном составе static и
providers, включая запись вне selector. Наличие постороннего provider ничего
не разрешает. Пустой/ещё не загруженный remote provider даёт отказ до проб;
добавочного сетевого fetch во время parse нет. Проверка actual revisions
ограничена четырьмя попытками; дальнейшее пересечение публикаций возвращает typed
refusal. После принятия удаление узла убирает его observations, а возврат или
замена pointer создаёт свежий epoch без переноса RTT/alive. No-op/excluded refresh
сохраняет статистику. Смена scope/tag при reload создаёт нового owner. Последний
lease отменяет и дожидается запросов, timers и subscriptions.

Scope допускает 1..256 UTF-8 bytes, tag 1..2048, runtime name 1..256; записей
1..256. Escaped controls, запятые, длинные Unicode tags сохраняются точно.
Некорректные UTF-8, YAML aliases/anchors/null/duplicate/unknown fields отвергаются.
Остальные finite budgets/HTTP/cadence и ограничения stage5 сохраняются.
Для `subject-map` обязателен exact finite-observatory revision1 И новый exact
scoped-subjects revision1. Отсутствие `subject-map` сохраняет принятую finite
revision1 семантику по `Name()`.

Клиент до генерации обязан проверить exact finite+scoped capabilities настоящего
выбранного executable и связать CLI, admission и запуск с одним immutable image.
Одинаковый путь и версия этого не доказывают. Старое stock ядро игнорирует unknown
YAML; required marker сам по себе не обеспечивает отказ. Authenticated `/version`
сверяется с действительно запущенным image. Новый Android/client preflight,
converter integration, protect/TUN/TProxy/ARM/physical-root и release остаются
следующими отдельными gates.

## Fixtures and verification

Synthetic client inputs, exact output configs and expected admission/membership:
[fixture manifest](../core-build/scoped-subject-reference/client-fixtures/manifest.json).
The negative expanded-output fixture includes an explicit unsupported group;
clients must reject expansion before emitting any variant. The scoped corpus
covers original-prefix matching, first-match costs, RE2, auto zero, nonnumeric and
overflow extraction, control/long/Unicode tags and tie ordering. Tests compare
actual pinned Xray, model nodes, returned actual adapters and controlled TCP/UDP.

[Stage7 verification](core-semantic-identity-verification.md) binds actual commands,
source/canonical hashes, failures, final executable and delivery. HTTP and cadence
retain the [finite observatory contract](xray-observer-compatibility.md).

### Rule-only DNS alongside a scoped burst pool

Run `python3 core-build/check-startup.py /path/to/mihomo` on Linux. The
[loopback regression](../core-build/scoped_dns.py) checks parser admission,
probe identities, actual traffic and controller chains. Overlapping prefixes
select each original tag once. With both probes held, `pool` uses `freedom`;
releasing East and then West yields East and then West. Reversing the ordered
regexp costs (1 and 1000000000) on the same observations selects East.
`DST-PORT,53,dns-out` reaches only `type: dns` over TCP and UDP both before
and after warm-up. No external resolver or privileged listening port is used.

Keep a rule-only DNS service **out of `subject-map`**, even outside the
prefixes: leaf validation precedes filtering. If the source observer would
select DNS, omitting it would change membership; refuse that conversion.
The explicit fallback must not be a selected candidate. For burst JSON,
trim `httpMethod` as in pinned Xray, emit `HEAD` for an empty result, and
accept only case-sensitive `HEAD` or `GET`. Do not uppercase other methods.

This checks routing, not lossless DNS policy conversion. Xray's default DNS
outbound resolves A/AAAA internally and returns empty NOERROR for other types.
Even `blockTypes: []` activates the legacy policy (default REFUSED for TXT).
Mihomo's `type: dns` uses the enabled core resolver; the fixture changes the
local resolver and observes different TXT responses with the same route.
Do not silently discard Xray rules, rewrites or legacy settings, or infer
equivalence of the two resolvers from matching A/AAAA answers.
