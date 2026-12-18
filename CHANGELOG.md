# Changelog

All notable changes to slpy are documented here.

---

## [2.2.0] — 2026-12-18

slpy now reaches the logs it did not write, puts a ceiling on the size of a line, and refuses a
configuration it does not understand. The last two change what existing applications do, so read
*Migrating* before upgrading.

### Migrating from 2.1.0

- **`init()` refuses keys it does not know.** They used to be ignored, so a config with a leftover or
  misspelled key stops starting. The error names every one and the closest valid key. Start your
  production config in a test before deploying. `context.propagation` and `context.targets`, from
  before 0.3.1, are `context.outbound`: if you still have them, your headers were not being sent.
- **Texts over 500 characters are cut,** and lists over 1000 items and dicts over 500 keys too. If you
  log long bodies or SQL, raise `logger.max_string_length`, `max_list_items` and `max_dict_keys`; `0`
  turns each one off. An audit ledger gets cut values too.
- **A dict or list more than 10 levels down is now `[MAX_DEPTH]`.** Raise `masking.max_depth` if you
  log deeper structures.
- **`correlation_id` can now be a trace id.** A request with no usable correlation header but with
  a W3C `traceparent` gets that trace id, 32 hex characters, where it used to get a new UUID. Set
  `context.parse_traceparent` to `False` to keep the old behaviour.
- Python's own `logging` is left alone until you turn `capture_stdlib` on.

### Added — `logger.capture_stdlib`

uvicorn, SQLAlchemy, httpx and nearly every library write through Python's `logging`, and those
lines went out as they were: another format, no context, no masking. With
`'logger': {'capture_stdlib': True}` they go through the same pipeline as your own.

- **It is off by default, and when on it takes over.** The handlers already installed, uvicorn's
  included, stop writing until `shutdown()` puts them back. Otherwise every line would keep an
  unmasked copy.
- **`extra={…}` and named arguments are fields**, so they are masked. A named argument is masked in
  the message too: `'user %(email)s'` goes out as `user j***@example.com`.
- **Positional arguments are free text**, like any message: `'user %s'` goes out as written. This
  includes uvicorn's access line, which carries the query string.
- **An exception travels whole**, with its traceback, in `exception`. A masking rule for that name
  redacts it.
- `critical` becomes `error`. slpy's level decides what comes in, and `set_level()` reaches it.
- What a transport, or the library it uses, logs while delivering is dropped and counted in
  `get_stats().sink_log_drops`: emitted, each line would produce another.

### Added — `traceparent`

The web middleware resolves `correlation_id` in SyntropyLog's order: your declared header, then
`traceparent`, then a new UUID.

### Added — a ceiling on the size of a line

A 5 MB text went out whole, and a list of 200,000 objects held the application for a third of a
second inside one log call.

- **A text keeps 500 characters** and ends in `...`, the message included. So does a value that is
  written as text, such as an exception or bytes.
- **`exception` is never cut.** The error is at the end of a traceback.
- **A list keeps 1000 items and a dict 500 keys,** as in SyntropyLog, with a note of how many were
  omitted. The fields slpy writes do not count and are never the ones left out.
- Values are masked whole and cut afterwards.

### Fixed — configuration

- **A misspelled key stops `init()`** instead of being ignored, in every section, in masking rules and
  their `spec`, in matrix levels and in retention policies. `'masking': {'rule': [...]}` used to start
  and send the field out in clear; `{'year': 7}` gave records no `retention_until`.
- **So does a value of the wrong shape:** `custom_headers: 'X-Tenant'` was read letter by letter, and
  an `inbound` list would have failed on every request.

### Fixed — masking

- **A sensitive field more than `masking.max_depth` levels down went out in clear,** in both engines.
  A dict or a list below that depth is now replaced by `[MAX_DEPTH]`, as SyntropyLog does.

### Changed

- `docs/` is rewritten. The three guides described a library that never shipped; now every example in
  them runs in the test suite. So does every script in `examples/`, and number 09 is fixed: it
  configured `context.targets` and printed empty headers.
- `PrettyConsoleTransport` writes a traceback on its own lines, below the entry.
- A log call costs about a third less than in 2.1.0, with the size limits on: the control-character
  check, which 2.1.0 made slower by also covering field names, now runs as one compiled expression.
- A value that contains itself is written as `[Circular]` where it repeats, for every transport.

---

## [2.1.0] — 2026-12-18

Everything here comes from one review of slpy against its siblings, SyntropyLog (Node) and sl4n
(.NET). It changes what some applications emit and what `init()` accepts, so read *Migrating*
before upgrading.

### Migrating from 2.0.0

- **More field names are masked by default.** `credential`, `session_id`, `connection_string`,
  `wallet_location` and their camelCase forms are now `[REDACTED]`; any name containing `phone`,
  `ssn`, `social_security` or `credit_card` is masked as that identifier. Matching is by substring,
  so `className` (cla·ssN·ame) has its digits masked too. To keep such a field readable, declare a
  rule for it: your rules now win.
- **Your rules come before the default ones.** A rule that used to lose to a default one now
  decides its field. Review any custom rule whose pattern also matches `email`, `phone`, `token`…
- **A field of yours cannot replace one of slpy's:** `level`, `message`, `timestamp`, `service`,
  `retention`, `retention_class`, `retention_days`, `retention_until`. In context, `child()` or a
  log call, yours is dropped, counted and reported once per name. Rename the field.
- **`init()` refuses configurations it used to accept and not honour.** The list is under *Fixed —
  configuration*. Try your production config in a test before deploying.
- **Transport failures you never saw will now be counted.** `transport_failures` may go up and
  `on_log_failure` may start firing: those entries were already being lost.
- **`on_log_failure(exc, transport)` can receive `transport=None`,** when no transport is to blame.
  A hook that reads `transport.name` must allow for it.
- **`AdapterTransport.log()` and the console transports raise when they fail,** for code that calls
  them directly. Through a logger nothing changes: a log call still never raises.
- **An inbound header longer than 128 characters is discarded.** Raise
  `context.max_inbound_length`, or set it to `0`, if your ids are longer.
- **`set_level()` also reaches loggers made with `child()`,** which used to keep the old level.

### Fixed — entries that were lost in silence

- `DurableFileTransport` around an `AdapterTransport`, the combination the README recommends for
  audit logs, lost every entry of an outage: the adapter swallowed the error and the spool never
  heard of it. The failure now reaches the spool, async executors included.
- A failing `executor` or `formatter` is counted and reported. An async one is too, when its task
  ends.
- The console lost any line holding a `datetime`, `UUID`, `Decimal`, `set` or exception. They are
  written as text.
- `NaN` and `Infinity` produced invalid JSON. They are written as `"NaN"`, `"Infinity"` and
  `"-Infinity"`.
- A cyclic value is written as `[Circular]`, and text that stdout cannot encode is escaped.
- A truncated line in the spool, what a crash mid-write leaves, stopped the application from
  starting. It is skipped, and the entry written after it is no longer glued to it.
- With a spool that could not be written, a recovered sink was never tried again.
- The spool is rewritten atomically.

### Fixed — masking

- The default rules cover every field name SyntropyLog's do, asserted against a fixture its own
  engine generates, in both the Rust and the Python engine.
- `add_rule()` puts the rule before the defaults too, and keeps the Rust engine.
- `spec` and `custom_mask` in a config rule were ignored, and the field was redacted some other
  way. They now work.

### Fixed — the logger

- `logger.info('m', level=…)` and `message=…` raised `TypeError` out of a log call.
- Context, bindings and call fields could forge `service`, `timestamp` or the retention policy.
- A field called `_force` bypassed the log level.
- An entry that cannot be built is counted in `failed_entries`. It used to raise.
- `set_level()` and `reconfigure_logging_matrix()` did not reach derived loggers.
- The sanitizer now covers field names, tuples and the C1 control characters (`\x9b` is a
  one-character escape sequence).

### Fixed — configuration

`init()` now raises, naming the entry, for:

- a masking rule without a usable `pattern`, or with an invalid `strategy`, `spec`, `mask_char` or
  `custom_mask`. An empty pattern used to redact the whole entry;
- a retention window that is negative, fractional, not a number, or ends past the year 9999. The
  last one used to raise from the log call. Inline policies follow the same rules, in
  `with_retention()`;
- a `logging_matrix` level that is not a list of names, which dropped all context;
- two fields sent under the same outbound header, compared ignoring case.

`set_level()` refuses a level that does not exist.

### Fixed — the web middleware

- A request served before `init()` got a 500. It passes through.
- The response header is added to the streamed response itself, and one the application set wins.
- It is plain ASGI and imports nothing from Starlette. Wrap the finished app,
  `app = SyntropyMiddleware(app)`, when the 500 of an unhandled exception must carry the header.

### Added

- `context.max_inbound_length`, 128 by default.
- `DurableFileTransport(on_outage_started=…, on_backlog_drained=…, on_corrupt_line=…)`.
- `get_stats().failed_entries` and `get_stats().reserved_field_drops`.
- `ReservedFieldError`, handed to `on_log_failure` and never raised.
- `MASK_KEYS['credential']`.

---

## [2.0.0] — 2026-08-23

slpy joins the family's masking contract, gains the retention model the Node reference shipped in
2.x, and lets one sink see the values unmasked. Three breaking changes, all of them about output
rather than API — the migration notes are in the sections below.

> **If you installed 1.1.0, install 2.0.0 instead.** 1.1.0 was published from a tree that already
> contained every change listed here, so it carries this release's breaking changes under a minor
> version number. It should not be used and is being yanked. Nothing in 2.0.0 differs from what
> that artifact contained; only the version number is honest. A `slpy-log<2` pin is safe again
> once 1.1.0 is yanked, and resolves to 1.0.0.

### Added — `llms.txt`, and it is asserted rather than asserted-to

The compact API contract a code-generating agent reads, mirroring the Node and .NET siblings. A
wrong line in it becomes wrong code in somebody else's repository, so every claim was checked
against the source — and then the checks were kept: `tests/test_llms_contract.py` pins 44 of them.
The document can no longer go stale in silence.

What the tests pin is the set of things an agent gets wrong from memory: the method is `warn`, not
`warning`; every facade call raises `RuntimeError` before `init()` and `is_initialized` is the only
one that does not; the six default masking outputs exactly as printed; a configured matrix with no
`default` drops all context on an unlisted level; `retention_days` is absent for a policy declared
in years; the degraded payload after a masking failure is exactly five fields and leaks no
metadata; and `SLPY_LOG_LEVEL` and `SLPY_NATIVE_DISABLE` are the only environment variables the
package reads — that last one asserted over the whole package rather than claimed.

It ships in the sdist. Not in the wheel: a wheel installs the package directory, and putting it
there would mean a second copy that can drift from the one at the repo root. sl4n ships its copy
inside the nupkg; this is the honest limitation of the Python packaging shape, stated rather than
papered over.

### Fixed — `py.typed` was declared and did not exist

`pyproject.toml` has listed `slpy = ["py.typed"]` under `package-data` since the beginning, and the
file was never created, so **1.0.0 shipped without the PEP 561 marker**. A type checker is entitled
to ignore every annotation in a package without it — which, for a fully annotated codebase that
advertises typing support, means the annotations were doing nothing for consumers who follow the
spec strictly. The marker exists now, ships in both wheel and sdist, and a test pins both halves:
the file is there, and it is still declared.

Running a type checker over the package for the first time also turned up four real annotation
defects, all fixed here: `RetentionRegistry.policies` was annotated `Dict` while returning a
read-only `MappingProxyType` — the signature promised mutability the object refuses — and is now
`Mapping`; `PrettyConsoleTransport(colors: bool = None)` had a default its own annotation rejected,
now `Optional[bool]`; `clean_tree` bound one name to both a dict and a list; and
`_exempt_transports` had no annotation. What remains is thirteen reports of one pattern mypy
cannot see through (`_require_initialized()` narrows the singleton's optional state, and mypy has
no way to know), plus starlette imports that resolve once the `[fastapi]` extra is installed.
Neither is a defect; both are recorded in `PARITY-ROADMAP.md` rather than silenced.

### Added — masking exemption per sink: the audit ledger gets the truth

Masking runs once, before the transport loop, so until now every sink received the same redacted
entry. That is right for consoles and APMs and wrong for exactly one: the compliance ledger, where
`j***@example.com` proves nothing.

```python
audit = AdapterTransport(name='audit-journal', adapter=UniversalAdapter(executor=to_ledger))
await slpy.init({
    'logger':  {'transports': [ConsoleTransport(), audit]},
    'masking': {'exempt_transports': ['audit-journal']},
})
```

A transport is addressed by its `name`, or by its class name when it has none — `transport_name()`
reads an attribute rather than requiring a base class, because slpy's transports are duck-typed and
plenty of real ones (including every sink in this repo's own tests) inherit nothing.

**Declared in app config, never by a transport about itself.** The check lives in the logger, where
the sink's identity is known; a transport has no way to ask for it. There is a test whose sink sets
`exempt_from_masking = True` and gets masked anyway. An unknown name raises
`UnknownExemptTransportError` at `init()` and lists the configured transports: exempting a sink
removes masking from it, so a typo would leave the audit ledger masked — silently, exactly where
the truth was required. Forgetting the key masks the sink, which errs safe.

**It skips masking and nothing else.** The Logging Matrix has already decided which context fields
exist, and the sanitizer still runs on the exempt line — an audit ledger must not receive ANSI
escapes either, because a forged log line is a forged log line whether or not the values are
masked. Both pinned by test.

**Cost when unused is zero,** and the proof is object identity rather than a benchmark: with no
exemption declared, every sink receives the same entry object, because the second projection is
never built.

`AdapterTransport`'s name is now public (`transport.name`, was `_name`) — it is how config
addresses the sink.

### Added — `retention_until`, the compliance window materialized at write time

An entry tagged with a retention policy now also carries the date its window ends, so a purge is an
indexable range scan (`WHERE retention_until < CURRENT_DATE`) instead of a computed expression, and
records filed under an older revision of a policy keep the window that was in force when they were
written. It is **not** an expiry: reaching it ends the obligation, it does not authorize deletion.

`RetentionPolicy` gained **`months`** and **`years`** alongside `days`. Declare exactly one — a
policy declaring two **refuses to start**, raising `RetentionConfigurationError` while the registry
is built, never from the logging path. An ambiguous compliance window has no safe default, and a
host that will not boot beats records swept on a date nobody chose. (The Node reference is lenient
here and lets `years` win, for a reason that is specific to its history: `months` was an unread key
in existing configs, so refusing would have *removed* a date from records that already got one. In
slpy both units are new, so no config can be carrying both by accident, and there is nothing to
preserve. Recorded as a deliberate divergence in `PARITY-ROADMAP.md`.)

**The arithmetic rounds long, on purpose.** 31-Jan plus one month has no 31-Feb to land on. Clamping
back to 28-Feb — what most date libraries do — ends the window up to three days early, the exact
failure retention exists to prevent, so slpy rolls forward to 3-Mar; 29-Feb plus a year lands on
1-Mar. Pinned across every short month and both leap-day cases.

**Anchored to the entry's own timestamp, not to when the logger was built.** `with_retention()`
returns a logger, and a logger built at startup would otherwise stamp the same date on records
written months later. The date is computed in `_emit` from the same instant the entry's `timestamp`
comes from — one clock read per entry, so the two can never disagree — and written after your
kwargs, because the framework owns this field and a caller must not be able to hand-write the date
a compliance sweep will read.

Emitted as an ISO `YYYY-MM-DD` string, never a `date` object, so no transport can format it by the
server's locale.

`retention_days` now travels **only when the policy is declared in days**. A policy declared in
years has no day count and slpy will not invent one — the materialized date is what such a policy
carries.

### Added — resolving a policy without going through a logger

A domain write path that persists retention in its own column now gets the same answer the logger
stamps, from the same registry and the same arithmetic. `RetentionRegistry` gained:

- `policies` — every policy, frozen, keyed by canonical name.
- `require(name)` — the policy, or `RetentionPolicyNotFoundError` carrying the sorted registered
  names. `resolve(name)` keeps returning `None` and is unchanged: making an existing call throw
  would be the worst kind of break — same name, same signature, different failure mode.
- `until(name, at)` — the same date the logging path stamps, anchored in UTC (an aware datetime is
  converted first: a record written at 21:00 in UTC-5 belongs to the next UTC day, and the two
  answers have to agree).
- `retention_until(at, policy)` is exported as the pure function underneath.

**The registry is now genuinely frozen.** It copied nothing before: the dict you passed to the
constructor stayed live, so editing it afterwards redefined a compliance window for records already
written under the old one. It now copies on construction and exposes a `MappingProxyType`; both
routes have a test.

### Changed (breaking) — retention contract

- **An unregistered policy name now raises** `RetentionPolicyNotFoundError` instead of stamping the
  name and continuing. It raises from `with_retention()` — where the logger is built, once, at
  wiring time — and **never from a log call**: the promise that logging cannot throw is unchanged,
  and there is a test that says so. A typo that travelled silently was a record persisted with no
  retention at all, discovered at audit time rather than at deploy time.
- **The emitted name is the registered spelling.** Lookup stays case-insensitive, but `resolve()`
  lowercased while `stamp()` echoed whatever the caller typed, so one policy could travel as
  `SOX_AUDIT` on some records and `sox_audit` on others. Everything downstream — Loki label
  matchers, index filters, a sweep's `WHERE` clause — matches an exact low-cardinality string, so a
  sweep on one spelling found half the records.
- **`retention_days` is omitted for policies not declared in days** (see above).

### Changed (breaking) — masked values now match the rest of the family

**What a masked value looks like changes for all five built-in strategies.** slpy's masking was
never canonical: the family expresses a strategy as a `MaskSpec` — data both engines interpret —
and asserts a shared 17-case fixture from every port. slpy had neither. It had six hand-written
masker functions in Python, six more in Rust, and thirteen expectations of its own.

| input | before | now |
| :-- | :-- | :-- |
| `john@example.com` | `j**n@example.com` | `j***@example.com` |
| `4111-1111-1111-1234` | `************1234` | `****-****-****-1234` |
| `123-45-6789` | `*****6789` | `***-**-6789` |
| `+1 (555) 123-4567` | `*******4567` | `+* (***) ***-4567` |
| `hunter2` under `password`/`token` | `*******` | `[REDACTED]` |

Two of those are security, not cosmetics. A credential is now redacted whole because a
length-preserving mask **publishes the length of the secret** — `*******` says the password has
seven characters, `[REDACTED]` says nothing — and for the same reason `mask_char` is now ignored
for `password` and `token`. And slpy's email mask used to keep the **last** character of the local
part as well as the first, revealing one character more than every sibling. Identifiers still keep
their last four digits and now keep their separators too: the format is what makes a masked value
readable in a log, and the last four of a card are not the secret.

**Migration.** If you assert on masked output — a snapshot test, a log-parsing rule, a dashboard
regex — the values above are what changes. Nothing else does: the API is the same, the rules match
the same field names, and an entry that was masked before is masked now. If you had set
`mask_char` on a `password` or `token` rule, it no longer has an effect; use `MaskingStrategy.CUSTOM`
if you want a full mask with your own character.

### Added — a masking strategy is data, and it crosses to Rust as data

- **`MaskSpec`, `apply_mask()` and `strategy_to_spec()` are public.** A `MaskSpec` says how to mask
  a string — `redact`, `unmask_start`, `unmask_end`, `scope`, `keep_after`, `mask_char`,
  `preserve_length` — and a `MaskingRule` now takes one directly via `spec=`, which **overrides the
  strategy and still crosses into the Rust engine**. Previously the only way to write a custom mask
  was a `custom_mask` callable, which cannot cross and quietly forced the whole logger onto the
  Python engine. Both slpy engines are transliterations of the canonical pair that already exists
  in the family, so the shared `tests/mask-parity-cases.json` — byte-identical to the copies in
  SyntropyLog and syntropylog-java — is asserted three ways here: against the pure primitive,
  against the Python engine, and against the Rust engine.

- **`preserve_length` does something.** It was accepted in config, stored on the rule, and read by
  neither engine — `slpy-native` was at least honest about it (`let _ = preserve_length;`). It now
  caps the masked run at 8 characters so the output does not publish the original length.

### Changed — internal

- **The Rust engine stopped owning a rule table, and stopped knowing what a strategy is.** It used
  to carry its own copy of the six default patterns and its own strategy→mask functions, kept in
  lockstep with Python's by comment. Python now resolves every strategy into a spec and pushes
  every rule across, defaults included; Rust only interprets specs. One rule list, one mapping, in
  one language — the two engines can no longer disagree about which rules exist, in what order they
  match, or what a strategy means. Note that the shared fixture would **not** have caught a drift
  in that mapping: it pins `apply_mask`, not the strategy presets.

- **The addon boundary is versioned.** `slpy_native.ENGINE_API` must match what `slpy/masking.py`
  requires; on a mismatch — an addon built from an older wheel — slpy falls back to the Python
  engine instead of running an engine whose semantics it cannot vouch for. The old code would have
  called a changed API, caught the `TypeError`, and carried on.

- **A transliteration trap, pinned by its own test.** Python's `str.isdigit()` is true for `'²'`
  and `'٣'`; Rust's `is_ascii_digit()` is not. Writing `mask_digits` with the builtin would pass
  all 17 fixture cases — every one of them is ASCII — and still disagree with the Rust engine on
  any non-ASCII digit. `_is_ascii_digit` is explicit, and
  `test_non_ascii_digits_do_not_diverge` covers what the fixture cannot.

### Added — internal

- **The gate runs on every push, and the engine-drift lock finally runs at all.** There was no CI
  workflow on push or pull request: `publish.yml` ran the suite only on a version tag and
  `benchmark.yml` never called pytest. Worse, the 14 tests that compare the Rust and Python
  masking engines — the regression lock against the bug family that hit SyntropyLog (Node) #2,
  two engines drifting until one leaks PII — could not run in either, because the one workflow
  that builds the addon does not test and the one that tests does not build it. They were built
  and run locally for this release: they pass. Coverage was never the problem; execution was.

  `ci.yml` adds three jobs. `test` runs the suite on 3.9/3.11/3.12/3.13. `parity-native` builds
  `slpy-native` with maturin, installs every optional dependency, and **fails if any test is
  skipped** — with all of them present, a skip means a control did not run. `floor` runs on
  CPython **3.7**, the version `requires-python` has always declared and nothing ever verified
  (the publish matrix starts at 3.9); it needs `ubuntu-22.04`, the last runner that provides it,
  and was confirmed green at 3.7.17 before the job was written.

- **The same gate as git hooks** (`.githooks/`, enabled with
  `git config core.hooksPath .githooks`). pre-commit refuses a commit on `main` and runs the
  suite; pre-push runs it and says out loud which optional dependency is missing and therefore
  which control did not run — silence there is how the parity lock stayed dormant for a year.
  Every path was verified by making it fail — on `main`, with no pytest available, and on a
  deliberately broken tree — not only by watching it pass on a clean one. Note for anyone with a
  global `core.hooksPath`: the repo-level setting overrides it, so the refuse-on-`main` guard is
  replicated inside this repo's hook rather than assumed from outside.

### Fixed — internal

- **pytest was configured in two places and one of them was dead.** `pytest.ini` and
  `[tool.pytest.ini_options]` in `pyproject.toml` declared the same two settings; `pytest.ini`
  wins, so edits to the other had no effect and nothing said so. The dead block is gone and
  `pytest.ini` says why it is the only one.

- **Three documents described a library that does not exist.** `docs/data_masking.md`,
  `docs/lifecycle.md` and `docs/logger_matrix.md` predate the slpy refactor and document eleven
  facade methods that were never in the shipped package (`add_masking_rule`, `mask_data`,
  `get_masking_stats`, `add_shutdown_handler`, `get_status`, `add_context`,
  `add_context_with_matrix`, `configure_logger_matrix`, and module-level `info`/`debug`/`error`),
  a flatten/unflatten architecture the engine does not use, and masked values it does not
  produce. Each now opens with what is wrong and where the accurate answer is; the rewrite is
  tracked in `PARITY-ROADMAP.md`.

- **`PARITY-ROADMAP.md` claimed a parity slpy does not have.** It stated that masking was
  `MaskSpec`-based and asserted the shared 17-case `mask-parity-cases.json` "same contract as
  JS/Rust/JVM". Neither is true: there is no `MaskSpec` in `slpy/`, no copy of that fixture in the
  repo, and the masked output differs from the canon on all five built-in strategies. The
  corrected state, the measured divergence and the decision to adopt the canon in 2.0.0 are now
  recorded there. The header was also two versions stale (0.4.0, 158 tests).

---

## [1.1.0] — 2026-08-23 [YANKED]

**Do not use.** Published from a tree that already contained the 2.0.0 breaking changes, so this
version number promises a minor and delivers a major. Use 2.0.0.

What this number was *meant* to carry is below — the two changes that were sitting unreleased when
the 2.0.0 work started. If a consumer pinned to `<2` needs them, they ship as 1.1.1 from the
`release/1.1.0` tree.

### Performance

- **Masking is 3.3x faster in the Python engine (5,576 → 1,697 ns/op) via a bounded
  per-key-name decision cache.** Field names repeat across log entries while values change,
  yet `_find_rule` re-scanned every rule regex per key on every log. The engine now caches
  the *decision* (truncated key name → rule-or-none), never the value. Safety properties:
  bounded at 4096 entries (hostile payloads generating unique key names cannot grow memory —
  past the cap, new keys still mask correctly, uncached); invalidated on `add_rule()` (a name
  cached as "no rule" is re-evaluated); deterministic by construction (keyed on the same
  truncated name the scan matches against); covers nested keys (the walk consults it at every
  depth). Masked output is byte-for-byte identical — shared parity fixture still green.
  `MaskingEngine.decision_cache_size` exposes it. The Rust engine is unaffected (it has its
  own hot path); this speeds up the always-available Python fallback and custom-callable mode.
  Family fix: found by the Java port's JMH suite (4,497→1,187 ns/op there), applied to
  SyntropyLog (JS, 442→183 ns/op) and slpy the same day.

### Security

- **ReDoS: explosive custom key patterns are rejected at rule construction** (shipped in
  `61b4dcc`, documented here). CPython's `re` has no timeout API and the 256-char key cap does
  NOT bound a nested quantifier — measured: `(a+)+$` hangs at 40 chars. `MaskingRule` now runs
  a static star-height check (`slpy/_regex_safety.py`, mirror of SyntropyLog's
  `regexSafety.ts`) and fails fast on nested unbounded quantifiers and counted repetition of
  unbounded bodies. Default rules and safe custom patterns are unaffected. Residual, pinned by
  test: overlapping alternation (`(a|a)*`) is not statically detectable; slpy-native (Rust
  `regex` crate, linear-time) remains immune by construction.

---

## [1.0.0] — 2026-07-09

**First stable release.** 0.4.0 brought slpy to conceptual parity with its siblings —
[SyntropyLog](https://www.npmjs.com/package/syntropylog) (Node.js, the reference implementation)
and [sl4n](https://www.nuget.org/packages/sl4n/) (.NET); 1.0.0 declares that surface stable.
From here the project adheres to semantic versioning: breaking changes only in major versions.

No API or behavior changes since 0.4.0. (0.4.1 was version-bumped but never published;
its docs-only change ships here.)

### Changed

- Development status: Alpha → **Production/Stable** (PyPI classifiers).
- README family links now point at the published packages only
  ([syntropylog on npm](https://www.npmjs.com/package/syntropylog),
  [sl4n on NuGet](https://www.nuget.org/packages/sl4n/)) — the criterion used across the family.
- Project URLs fixed to the actual repository (`Syntropysoft/syntropylog.py`) — the previous
  links pointed at a repo that does not exist.

---

## [0.4.0] — 2026-07-09

Parity release: slpy now covers the same conceptual surface as its siblings —
SyntropyLog (Node.js) and sl4n (.NET).

### Added

- **Logging Matrix** (`logging_matrix` config + `slpy.reconfigure_logging_matrix()`):
  a per-level whitelist of context fields. `default` fallback, `'*'` wildcard,
  strict-whitelist semantics. Filters only the auto-propagating context — core
  fields, `child()` bindings and per-call kwargs are never filtered.
- **Retention policies** (`retention_policies` config + `logger.with_retention(name)`):
  named compliance policies stamped as `retention` / `retention_class` /
  `retention_days` on every tagged entry. Inline `{'days', 'class'}` dicts work
  without a registry entry; an unregistered name still stamps `retention`.
  Stamps bypass the Logging Matrix (they are bindings, not context).
- **DurableFileTransport**: wraps any transport with a self-emptying disk spool.
  Happy path never touches disk; an outage spools the undelivered backlog to
  JSONL (order preserved); subsequent logs probe recovery and drain; the file
  deletes itself when drained; a leftover spool is recovered on construction
  (restart survival). Delivery is at-least-once — keep the executor idempotent.
- **Safety boundary**: ANSI escape sequences and control characters are stripped
  from every string value before transports (log-injection defense).
- **`slpy.get_stats()`**: pipeline health counters — `logs_processed`,
  `transport_failures`, `masking_failures`, `uptime_seconds`, `native_active`.
- **Hooks**: `logger.on_log_failure(exc, transport)` and
  `masking.on_masking_error(exc)` — both guarded; a broken hook can't break logging.
- **`MASK_KEYS` + `mask_pattern()`**: grouped sensitive-key aliases for building
  custom rules without string literals (the family's `maskEnum` / `MaskKeys`).
- **Testing toolkit**: `slpy.testing.SpyTransport` — `entries`, `count`,
  `first_entry` / `last_entry`, `clear()`, `at_level()`, `with_field()`,
  `any_message_contains()`. Captures post-masking output.

### Fixed (PII / data-integrity — in BOTH engines, Python and Rust)

- **Non-string values under a sensitive key leaked unmasked** (`password=12345`).
  Now stringified and masked by the matching strategy.
- **Nested structures under a sensitive key leaked unmasked**
  (`password={'hash': ...}`). Rules now inherit down the tree: once a key
  matches, everything beneath it is masked; a deeper matching key overrides.
- **Lists were corrupted to dicts** (`[1,2,3]` → `{'0':1,...}`) by the
  flatten/unflatten round-trip. Both engines are now a pure recursive walk
  that preserves structure.
- **Masking failure no longer returns the raw payload.** On failure the entry
  degrades to a safe payload (`_masking_failed: True` + core fields only).
- **Bare `credit_card` / `ssn` / `phone` field names were not covered** by the
  default rules (they required a `number`/`num`/`id` suffix, so `ssn='123-45-6789'`
  leaked). The defaults now also match the anchored bare aliases — the same
  coverage as sl4n's `MaskingPatterns`, plus the derived forms.
- Native `add_rule` patterns are now case-insensitive, matching Python.
- A shared parity fixture (`tests/test_masking_parity.py`) asserts both engines
  byte-identical — the regression lock against engine drift.

### Changed

- **Timestamps are ISO-8601** with milliseconds and offset
  (`2026-07-09T14:00:00.123+00:00`) — the family format. Previously epoch-ms
  int. `PrettyConsoleTransport` renders both; if your executor/formatter
  parsed the epoch number, switch to `datetime.fromisoformat(entry['timestamp'])`.
- Masking depth is bounded by `masking.max_depth` (default 10, now actually
  enforced). At the boundary, values under a sensitive key are replaced by a
  fixed-width mask; values outside pass unchanged.

---

## [0.3.2] — 2026-03-28

### Breaking changes

- **`context.outbound` is now a flat dict, symmetric with `context.inbound`.**
  The `propagation`/`targets` split inside `outbound` is replaced by a single flat
  dict where each key is a target name — exactly like `inbound` where each key is a
  source name.

  ```python
  # Before (0.3.1)
  'outbound': {
      'propagation': {'correlation_id': 'X-Correlation-ID'},
      'targets': {
          'kafka': {'correlation_id': 'correlationId'},
      },
  }

  # After (0.3.2)
  'outbound': {
      'http':  {'correlation_id': 'X-Correlation-ID'},  # TARGET_HTTP = 'http'
      'kafka': {'correlation_id': 'correlationId'},
  }
  ```

- **`get_propagation_headers()` with no argument uses the `'http'` key** in `outbound`.
  `get_propagation_headers('kafka')` uses the `'kafka'` key. No fallback for unknown
  targets — an unconfigured target returns `{}`.

- **`get_propagation_headers('unknown')` now returns `{}`** instead of using field names
  as keys. If a target is not in `outbound`, nothing is sent to it.

### Philosophy

`inbound` and `outbound` now have identical structure: `{name: {field: wire_name}}`.
One is keyed by source, the other by destination. The internal context is the translation
layer between them. Application code works exclusively with conceptual field names.

The only framework opinion kept: `'http'` is the default target key used when
`get_propagation_headers()` is called with no argument. Define `TARGET_HTTP = 'http'`
in your constants if you want explicit, IDE-friendly usage.

### Testing

- 101 tests, all updated for the new flat `outbound` structure.
- Renamed `test_get_propagation_headers_unknown_target_uses_field_name` →
  `test_get_propagation_headers_unknown_target_returns_empty`.

---

## [0.3.1] — 2026-03-28

### Breaking changes

- **`context.propagation` and `context.targets` moved under `context.outbound`.**
  The flat structure from 0.3.0 is replaced by an explicit `inbound`/`outbound` split.

  ```python
  # Before (0.3.0)
  await slpy.init({
      'context': {
          'propagation': {'correlation_id': 'X-Correlation-ID'},
          'targets': {'kafka': {'correlation_id': 'correlationId'}},
      }
  })

  # After (0.3.1)
  await slpy.init({
      'context': {
          'inbound': {
              'default': {'correlation_id': 'X-Correlation-ID'},
          },
          'outbound': {
              'propagation': {'correlation_id': 'X-Correlation-ID'},
              'targets': {'kafka': {'correlation_id': 'correlationId'}},
          },
      }
  })
  ```

- **`SyntropyMiddleware` now requires a `source` parameter** (default: `"default"`).
  The middleware reads inbound headers from `context.inbound[source]` instead of
  `context.propagation`.

  ```python
  # Before (0.3.0)
  app.add_middleware(SyntropyMiddleware)

  # After (0.3.1) — explicit source
  app.add_middleware(SyntropyMiddleware, source='frontend')
  ```

### New

- **Multi-source inbound mapping.** `context.inbound` is a dict of sources — each source
  declares its own header-name-to-field mapping. A BFF or API gateway that receives traffic
  from multiple origins (frontend, partner API, legacy internal) can declare each source
  separately with different wire names mapping to the same conceptual fields.

  ```python
  'context': {
      'inbound': {
          SOURCE_FRONTEND: {FIELD_CORRELATION: 'X-Correlation-ID'},
          SOURCE_PARTNER:  {FIELD_CORRELATION: 'x-request-id'},
          SOURCE_LEGACY:   {FIELD_CORRELATION: 'correlationid'},
      },
      'outbound': {
          'propagation': {FIELD_CORRELATION: 'X-Correlation-ID'},
      },
  }
  app.add_middleware(SyntropyMiddleware, source=SOURCE_FRONTEND)
  ```

### Philosophy

The inbound/outbound split makes the data flow explicit:
- **`context.inbound`** — what comes in, by source.
- **`context.outbound`** — what goes out, by destination.

Internal context is the translation layer between them. Application code only works with
conceptual field names and never sees wire names directly.

### Testing

- 101 tests (was 99). Added `test_inbound_config` in `test_config.py`.
- All tests updated for the new `inbound`/`outbound` config structure.

---

## [0.3.0] — 2026-03-28

### Breaking changes

- **No built-in propagation defaults.** `context.propagation` is now empty by default.
  In 0.2.0, four fields (`correlation_id`, `trace_id`, `session_id`, `transaction_id`)
  were pre-configured with HTTP header names. Now you declare exactly the fields your
  service needs — nothing is assumed.

  ```python
  # Before (0.2.0) — worked without any propagation config
  # After (0.3.0) — must declare explicitly:
  await slpy.init({
      'context': {
          'propagation': {
              'correlation_id': 'X-Correlation-ID',
          },
      },
  })
  ```

- **`get_correlation_id()`, `get_trace_id()`, `get_session_id()`, `get_transaction_id()` removed.**
  Replaced by the generic `slpy.get(key)` method.

  ```python
  # Before
  slpy.get_correlation_id()

  # After
  slpy.get('correlation_id')
  ```

- **`DEFAULT_PROPAGATION`, `FIELD_CORRELATION`, `FIELD_TRACE`, `FIELD_SESSION`,
  `FIELD_TRANSACTION` removed.** These were framework opinions about naming. slpy provides
  the mechanism — you declare the meaning. Define your own constants if you want IDE
  autocompletion and typo safety (the `FIELD_` prefix in the docs is a suggestion, not
  part of the framework).

### New

- **`slpy.get(key)`** — generic context accessor. Reads any field from the active context
  by its conceptual name. Works with any string key, including your own custom fields.

  ```python
  slpy.get('correlation_id')   # -> 'req-001'
  slpy.get('tenant_id')        # -> 'acme'
  slpy.get('unknown')          # -> None
  ```

### Philosophy

slpy provides the mechanism. You declare the meaning. No built-in opinions about what
fields your service should propagate, what they should be called, or what wire names
they should map to. One declaration in one file — the framework does the rest.

---

## [0.2.0] — 2026-03-28

### Propagation headers

- **`context.propagation`** — declare conceptual field names and their HTTP header names once.
  Default mapping: `correlation_id → X-Correlation-ID`, `trace_id → X-Trace-ID`,
  `session_id → X-Session-ID`, `transaction_id → X-Transaction-ID`.
  Fully overridable per `init()`.

- **`context.targets`** — per-destination key name mapping. Each target (Kafka, S3, Azure,
  gRPC, any protocol) gets its own field naming convention declared in config.
  ```python
  'context': {
      'targets': {
          'kafka': {'correlation_id': 'correlationId', 'trace_id': 'traceId'},
          's3':    {'correlation_id': 'Correlation_ID'},
          'azure': {'correlation_id': 'CorrelationID', 'trace_id': 'TraceID'},
      }
  }
  ```

- **`get_propagation_headers(target=None)`** — returns a dict with the key names for the
  given target, ready to pass directly to any outbound call. No boilerplate per destination.
  ```python
  await httpx.get(url, headers=slpy.get_propagation_headers())
  await kafka.send(topic, headers=slpy.get_propagation_headers("kafka"))
  await s3.put_object(Metadata=slpy.get_propagation_headers("s3"))
  ```
  Only fields that have a value in the current context are included.

- **Context accessors** — new methods on the singleton:
  - `get_correlation_id()` — current `correlation_id` or `None`
  - `get_trace_id()` — current `trace_id` or `None`
  - `get_session_id()` — current `session_id` or `None`
  - `get_transaction_id()` — current `transaction_id` or `None`
  - `get_propagation_header_name(field_name)` — the configured HTTP header name for a field

- **`SyntropyMiddleware` updated** — now reads all fields declared in `context.propagation`
  from inbound headers (not just `correlation_id`). Forwards all propagation headers in
  the response. `correlation_id` is the only field auto-generated when absent.

### Observability layer

A new observability channel, completely separate from the logging pipeline. Tracks what
context left the service, to which target, with which headers, and when. Not logs —
trazability records. Fields are never masked.

- **`OutboundEvent`** — emitted automatically by `get_propagation_headers()` on every call.
  Fields: `target`, `headers`, `correlation_id`, `trace_id`, `timestamp` (epoch ms).
  `to_dict()` returns a serializable dict with `event: "outbound"`.

- **`ObservabilityTransport`** — base class. Implement `emit(event)` to route outbound
  events to any backend: Jaeger, Zipkin, Datadog APM, a custom store, all at once.

- **`ConsoleObservabilityTransport`** — writes outbound events to stdout as structured JSON.
  Default when no observability transport is configured.

- **`ObservabilityEngine`** — fans out to all configured transports. Silent observer —
  a broken transport never propagates errors to the application.

- **`observability.enabled`** — set to `False` to disable the entire observability layer.
  Zero overhead, zero events emitted.

- **Fanout** — multiple `ObservabilityTransport` instances are all invoked per event.
  Connect to Jaeger + Zipkin + a custom store simultaneously with zero extra code.

### FastAPI middleware — breaking change

`SyntropyMiddleware` no longer accepts a `correlation_header` constructor parameter.
Header names are now read from `context.propagation` in the slpy config — declared once,
applied everywhere. Update your init config if you were using a non-default header name.

### Package name

The PyPI package name is **`slpy-log`** (not `slpy`, which was already taken).

```bash
pip install slpy-log
pip install slpy-log[fastapi]
```

The import name is unchanged: `from slpy import slpy`.

### Testing

- 99 tests (was 77). Added:
  - `tests/test_observability.py` — 9 tests covering `OutboundEvent` emission, target naming,
    header mapping, timestamp, `trace_id`, multiple events, disabled mode, silent observer,
    `to_dict()`.
  - `tests/test_fastapi_middleware.py` — 9 tests for the updated middleware.
  - `tests/test_adapter_transport.py` — 11 tests for `AdapterTransport` + `UniversalAdapter`.
- 85% coverage (unchanged — new lines are balanced by new tests).

### Examples

- `09_observability.py` — 5 scenarios: HTTP propagation, multi-target key naming
  (kafka/s3/azure), fanout to 3 simultaneous transports, `to_dict()` serialization,
  disabled mode. All 9 examples run clean via `py run_examples.py`.

---

## [0.1.0] — 2026-03-27

First public release. Complete rewrite of the original `syntropylog` Python prototype —
same declarative philosophy as [SyntropyLog for Node.js](https://github.com/Syntropysoft/SyntropyLog),
rebuilt from scratch for Python idioms.

### Core

- **`SyntropyLog` singleton** — `await slpy.init(config)` / `await slpy.shutdown()` lifecycle.
  Raises on double init. Safe to call `shutdown()` multiple times.
- **`get_logger(name)`** — named loggers cached per name. Same name, same instance.
- **`set_level(level)`** — runtime log level change, propagates to all existing loggers immediately.
- **Default transport** — if no transport configured, `ConsoleTransport` (structured JSON) is used automatically.
- **`SLPY_LOG_LEVEL` env var** — overrides the configured level at startup.

### Logger

- **`child(**bindings)`** — binds context once, carried on every log from the returned instance.
  Immutable — never mutates the parent logger. Fully composable.
- **`with_meta(payload)`** — attaches arbitrary structured metadata to every log as `logEntry['meta']`.
  Use cases: retention routing, compliance tagging, experiment tracking.
- **`audit(message)`** — always emitted regardless of configured log level.
  For compliance events that must always be recorded.
- **Log levels**: `debug`, `info`, `warn`, `error`, `audit`.
- **Silent observer** — transport errors never propagate to the application.

### Context propagation

- **`async with slpy.context(**kwargs)`** — opens a `contextvars` scope. All logs within
  the scope automatically carry the given fields.
- **Python-native `contextvars`** — replaces the previous `threading.local()` approach.
  Propagates correctly across `asyncio.gather()`, `asyncio.create_task()`, and thread-pool executors.
- Scopes are isolated — inner scopes do not mutate outer ones. Zero memory leak at 10M iterations.

### MaskingEngine

- **Flatten → match → unflatten strategy** — handles nested objects at any depth.
- **Default rules** — email, password, token/key/auth/jwt/bearer, credit card, SSN, phone.
  Enabled by default. Disable with `enable_default_rules=False`.
- **Custom rules** — add patterns at `init()` with any `MaskingStrategy`.
- **Custom mask function** — `MaskingStrategy.CUSTOM` with a `custom_mask: callable`.
- **Non-string values** — numbers, booleans, None are never masked.
- **Silent observer** — masking errors return the original data unchanged.

### Rust addon — slpy-native

- **`NativeMaskingEngine`** — Rust implementation of the full masking pipeline (flatten, regex, unflatten).
- **59% faster masking** — overhead reduced from 29 µs to 12 µs on complex nested objects.
- **Automatic activation** — `MaskingEngine` delegates to Rust when `slpy-native` is installed.
  No code changes required.
- **Transparent fallback** — if the addon is unavailable or the build fails, the Python engine
  is used automatically.
- **`custom_mask` fallback** — rules with Python callables always use the Python engine
  (Python functions cannot be called from Rust).
- **Disable with env var** — `SLPY_NATIVE_DISABLE=1`.

### FastAPI / ASGI middleware

- **`SyntropyMiddleware`** — pure ASGI middleware. One line wires automatic context propagation
  into every request: `correlation_id`, `method`, `path`.
- Extracts `X-Correlation-ID` from incoming headers or generates a UUID.
- Forwards `X-Correlation-ID` in the response.
- Works with FastAPI, Starlette, Litestar, and any ASGI server (uvicorn, hypercorn).
- No FastAPI-specific dependency — only `starlette` (already a FastAPI dependency).

### Transports

- **`ConsoleTransport`** — structured JSON to stdout. Default when no transport is configured.
- **`PrettyConsoleTransport`** — human-readable colored output for development. Zero external
  dependencies — pure ANSI codes. Auto-detects TTY: falls back to JSON automatically when stdout
  is not a terminal (CI, pipes, production). Colors per level: debug=dim grey, info=green,
  warn=yellow, error=red, audit=cyan. Format: `HH:MM:SS.mmm  LEVEL  service  message  key=value`.
  Masking remains active — sensitive fields are masked in pretty output too.
  `colors=True/False` to force on/off; default=auto-detect.
- **`UniversalAdapter`** — wraps an executor function (sync or async) that receives the clean,
  already-masked log entry and routes it to any destination. The entry arrives with context
  propagation applied, masking complete, and all bindings merged. The executor is the only
  thing the consumer writes.
- **`AdapterTransport`** — transport that delegates to a `UniversalAdapter`. Accepts an optional
  `formatter` to transform the entry before it reaches the executor (field mapping, type
  conversion, schema adaptation). One executor can fan out to N destinations via `asyncio.gather`.
  Silent observer — errors in the executor never propagate to the application.
- **`Transport` base class** — implement `log(entry: dict)` to route entries anywhere.
- Multiple transports supported — entries are sent to all of them.

### Performance (Windows 11, Python 3.14, local — Linux is 30–50% better)

| Scenario | logs/sec | µs/log |
|----------|----------|--------|
| Simple log (Rust addon) | ~51,000 | 19.4 |
| child() + log | ~34,000 | 29.0 |
| MaskingEngine only | ~30,000 | 33.6 |
| Complex log + masking | ~17,000 | 57.1 |
| Async context scope | ~12,000 | 79.2 |

Zero degradation from 100k to 10M iterations across all scenarios.

Compared to ecosystem peers (pyperf, null transport, Windows):

| Logger | Simple log | Complex + masking |
|--------|-----------|------------------|
| **slpy** | **6.2 µs ①** | **18.0 µs ✅ masking ON** |
| structlog | 8.0 µs | 10.8 µs (no masking) |
| logging (stdlib) | 18.8 µs | 20.4 µs (no masking) |
| loguru | 58.9 µs | 61.8 µs (no masking) |

### Testing

- 77 tests across config, masking, context, logger, core, transports, adapter, and FastAPI middleware.
- `CaptureTransport` pattern for asserting log output without I/O.
- `pytest-asyncio` with `asyncio_mode = auto`.
- 85% coverage. Uncovered lines are Rust addon paths (only active when `slpy-native` is installed) and silent observer `except` blocks.

### Examples

- `01_basic_setup.py` — init, get_logger, log levels.
- `02_named_loggers_and_child.py` — named loggers, child() composition.
- `03_context_propagation.py` — contextvars across asyncio.gather().
- `04_masking.py` — default rules, nested objects, custom rules.
- `05_with_meta_and_audit.py` — with_meta(), audit level bypass.
- `06_fastapi_middleware.py` — SyntropyMiddleware with lifespan.
- `07_pretty_console.py` — PrettyConsoleTransport colored output.
- `08_adapter_transport.py` — AdapterTransport + UniversalAdapter fanout to Postgres, MongoDB, Elasticsearch simultaneously.

### Package

- **Zero runtime dependencies** — `install_requires = []`.
- `pyproject.toml` (PEP 517/518) alongside `setup.py`.
- `py.typed` marker — full type annotation support.
- Optional extras: `slpy[fastapi]`, `slpy[dev]`.
- GitHub Actions: benchmark workflow runs on every push to `main`.

### Removed from original prototype

The following components from the original `syntropylog` Python prototype were removed.
They were unfinished skeletons that added complexity without delivering functionality:

- `HttpManager` — HTTP instrumentation skeleton
- `BeaconRedis` — Redis context storage skeleton
- `BrokerManager` — Kafka/RabbitMQ/NATS skeleton
- `SerializationManager` — custom serialization pipeline skeleton
- `standalone_logger.py` — parallel logger outside the framework
- Signal handlers registered at import time (`SIGINT`/`SIGTERM` in `__init__.py`)
- Async queue worker in logger (`deque` + background `asyncio.Task`)
- `threading.local()` context storage (replaced by `contextvars`)

---

## Prior history

The original `syntropylog` Python package (versions before 0.1.0) was an internal
prototype and is not documented here. This changelog begins with the public release.
