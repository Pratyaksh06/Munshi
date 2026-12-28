# Munshi: system design review

A review of the whole application as it stands on 2026-12-22, and the structure to grow it into.
[architecture.md](architecture.md) says how the pieces work today; this file says what is good,
what is weak, where the code should go, and in what order. Numbers below were measured on the
repository, not estimated, unless marked *assumed*.

What was not measured: test coverage (no coverage run exists), `mypy` (it runs in CI; it cannot run
on the review machine), rebuild time on a large ledger, and the Android app beyond its tests.

## 1. Requirements

**What it does.** Reads the alerts and statements a person's bank already sends (Gmail, `.eml`,
SMS from a phone app, PDF and CSV statements), turns them into one list of transactions in any
currency, classifies them with rules plus the owner's answers, and reports spending, net worth,
loans and tax pack. An optional assistant answers questions over a read-only view.

**Qualities, in priority order**

| # | Quality | What it means here |
|---|---|---|
| 1 | Privacy | Financial data never leaves the machine unless the owner turns on Gmail or the assistant. Names and numbers are masked before anything goes to a model. |
| 2 | Correctness | A number must be explainable. Nothing is counted twice, and money is never summed across currencies. A doubt goes to a review queue; it never silently changes a total. |
| 3 | Durability | The owner's answers survive re-imports and parser changes. A lost key must not mean lost data (recovery kit, restore drill). |
| 4 | Operability by one person | Install, start, update and recover without an operator. |
| 5 | Extensibility | A new bank is a data file, not a code change. |
| 6 | Speed | Pages open in under a second on a ledger of 100k transactions (*assumed target*). |

**Constraints.** One user, one machine, Windows first. Small team. Python 3.12, SQLite
(SQLCipher), React. A phone app that is released separately and so keeps old API calls alive.

**Not goals.** Multi-user, a cloud service, moving money, live bank connections.

## 2. Review of what exists

### What is already done the way an experienced team would

- **The ledger is derived, the evidence is not.** Artifacts and decisions are stored; transactions
  are rebuilt from them. This one choice makes parser fixes, new currencies and migrations safe.
- **Money is integer minor units plus a currency code**, and the pipeline refuses to pair across
  currencies. The whole bug class of float and mixed-currency sums is gone.
- **Security is layered:** loopback-only bind with a refusal to change it by accident, Argon2id,
  server-side sessions, CSRF tokens on every unsafe method, a strict content security policy,
  host-header checks, a one-time setup code, an OS credential store for keys, a revocable phone
  token stored as a hash, and masking before the assistant.
- **Durability:** SQLCipher, WAL with `synchronous = FULL`, daily encrypted backups, compact
  backups that are test-restored, a recovery kit.
- **Reads and writes do not block each other** (read-only sessions for GET, one writer).
- **Tooling:** `mypy --strict`, ruff with the security rules, deprecation warnings as errors in
  tests, CI on Linux and Windows, actions pinned by hash, 418 backend tests plus frontend and
  Android tests, Alembic migrations tested on old data.

### Findings, worst first

| # | Finding | Evidence | Why it matters | Fix (section 4) |
|---|---|---|---|---|
| F1 | **The API has no declared contract.** | 83 endpoints, 58 still return untyped dicts (was 80); `frontend/src/api.ts` (550 lines) is typed by hand | A backend change can break the UI or the installed phone app and nothing fails until a person notices | P2 |
| F2 | **Business logic sits in route handlers.** | 71 direct query sites in `api/` (19 in `routes_finance.py`) | It cannot be reused by the CLI, MCP or jobs, and it is only testable through HTTP | P2 |
| F3 | **God modules.** | `ledger/pipeline.py` 1,407 lines; `pages.tsx` 1,517; 18 functions of 80+ lines (`tips()` is 327) | The most important logic is the hardest to read and change | P1, P3 |
| F4 | **Layers leak.** | `ingest` and `sources` import each other; `ingest` imports `security`; `ledger` imports `ingest` and `sources`; `assistant` imports the MCP server module | A change in a parser can break the ledger; cycles are hidden only by function-local imports | P1 (guarded now) |
| F5 | **A bank's name is inside the core.** | One bank's rules written into `pipeline.py`, `cleanup.py` and `models` | The "a new bank is a data file" promise stops at the pipeline | P1 |
| F6 | **A flat top level.** | 3,001 lines across 13 loose modules (`cli`, `jobs`, `backup`, `money`, `prefs`, `config`...) | No place says "this is infrastructure" or "this is domain" | P1 |
| F7 | **Process-wide mutable state.** | `ContextVar`s in `display.py` and `csv_statement.py`; a global time zone in `timeutil` | Safe for one user and one process; a trap the day two requests or tests disagree | P1, noted |
| F8 | **Thin frontend tests.** | 15 tests in 3 files for 7,000 lines | UI regressions are found by eye | P3 |
| F9 | **Supply chain and hygiene gaps.** | No dependency audit, no Dependabot, no pre-commit, no changelog, no ESLint, no coverage gate; package version still `0.1.0` | Known-vulnerable dependencies and unreviewed changes are not caught | P0 |
| F10 | **No release story.** | No installer, no signed build, update is "pull and re-run" | Each install is a small project | P4 |

None of these is an emergency. F1 and F4 are the ones that get more expensive every month.

## 3. Target architecture

Four rings, and imports only point inward. This is the structure the code should converge on.

```
                 delivery (talks to the outside)
   api (HTTP)      cli      mcp_server      assistant      jobs (scheduler)
        │            │           │               │              │
        └────────────┴───────────┴───────┬───────┴──────────────┘
                                         ▼
                 application (use cases, no HTTP, no CLI)
        ledger: pipeline · reports · spending · networth · loans · flags · tips · export
                                         │
              ┌──────────────────────────┼──────────────────────────┐
              ▼                          ▼                          ▼
      adapters (in)                domain (pure)              platform (infrastructure)
   ingest: gmail, eml, sms,     money · timeutil · display   config · db · migrate · models
   pdf, csv · sources           parsed types · ids           security · backup · logging
   (bank specs)                 rules of the ledger          bootstrap
```

**Rules**

1. `domain` imports nothing from the project. It holds `Money`, time-zone handling, the parsed
   types that `ingest` produces and `ledger` consumes, and pure ledger rules.
2. `ingest` and `sources` produce `domain` types. They never import `ledger`.
3. `ledger` uses `domain` and `platform`, and reads parsed types from `domain`, not from `ingest`.
4. Delivery code (`api`, `cli`, `mcp_server`, `assistant`, `jobs`) only calls `ledger` functions and
   wires things together. No query lives in a route.
5. Nothing below delivery imports delivery.

These rules are written as a table in
[`backend/tests/unit/test_architecture.py`](../backend/tests/unit/test_architecture.py), which
**fails the build on any new import between packages that is not listed**. Today it records the
real dependency graph, and lists the five imports that break the rules above as `KNOWN_DEBT`, each
with its way out. Fixing one means deleting its line.

### Target layout (backend)

```
backend/src/munshi/
  domain/        money.py  timeutil.py  display.py  parsed.py  (pure; no I/O)
  platform/      config.py  prefs.py  db.py  migrate.py  bootstrap.py  logging_setup.py
                 security/  models/  backup/  (encrypted copies, compact backups, restore drill)
  ingest/        gmail.py  eml.py  sms.py  pdf/  csv/  (readers only)
  sources/       base.py  registry.py  declarative.py  builtin/
  ledger/
    pipeline/    match.py  classify.py  reconcile.py  identity.py   (was one 1,407-line file)
    reports/     spending.py  networth.py  loans.py  trail.py  tips.py  flags.py ...
    export/      csv.py  capack.py
  api/
    routers/     one file per area, thin
    schemas/     pydantic request and response models (the contract)
    deps.py  app.py
  cli/           one module per command group
  mcp/           server.py  tools.py  (the tools the assistant also uses)
  jobs/          scheduler.py
```

This is a mechanical move (no behaviour change) and is staged in P1 so each step is small and the
guard test shows it is safe. Do not do it in one commit.

### Target layout (frontend)

```
frontend/src/
  app/        App.tsx  routes.ts  providers (currency, refresh)
  shared/     ui/  charts/  format.ts  api/ (generated types + client)  glass.ts
  features/   overview/  transactions/  spending/  networth/  statements/
              review/  family/  trail/  reports/  sources/  settings/
  styles/     base.css  skins.css  motion.css
```

`pages.tsx` becomes one folder per feature, each with its page, its components and its tests.

## 4. Design deep dive

### Data model

Four kinds of rows, and the line between them is the design:

| Kind | Tables | Rule |
|---|---|---|
| Evidence | artifacts, observations | Append-only. Never edited. |
| Decisions | classifications, notes, flags, rules, people, accounts, holdings, budgets | Owned by the user. Survive every rebuild. |
| Derived | transactions, links, journal lines | Rebuilt from the two above; safe to drop. |
| Operations | users, sessions, devices, audit | Never rebuilt; audited. |

Every amount row carries a currency. Identity keys for non-rupee rows end in `@CUR`, so rupee keys
never changed. Keep these two invariants under test: *rebuild is idempotent* and *rebuild never
loses a decision*.

### API design

- **Contract first.** Give every endpoint a pydantic `response_model`. FastAPI then publishes an
  OpenAPI file; generate the TypeScript types from it (`openapi-typescript`) and delete the
  hand-written ones. Add one test that fails if the committed OpenAPI file differs from the code.
- **Versioning.** The phone app is installed on a device and updates when its owner chooses. Put
  its endpoints under `/api/v1/devices/...` now, keep the old paths working for at least two
  releases, and never change a v1 response shape. The browser UI is shipped together with the
  server and can follow the server.
- **Errors** use one envelope (`{"error": {"code", "message", "fields"}}`) with stable codes, so
  the UI can show messages without string matching.
- **Pagination.** List endpoints take `limit` (capped) and `offset`, and return `total`
  (transactions already do). "Show all" is capped by what the server allows per request.
- **Idempotency.** SMS upload must be safe to send twice: key it on the message hash. (It is
  de-duplicated by identity today; add a test that names the guarantee.)
- **Currency scope** stays a header read by one dependency. The risk is the raw `text()` queries,
  which bypass the ORM filter; list them (there are a few) and give each a test.

### Pipeline (the heart)

`pipeline.py` is now a package split along its real seams: `identity` (stable keys), `context`
(people, accounts, rules, answers), `grouping` (alerts into candidates, statement rows reconciled
with them), `refunds`, `classify`, and `rebuild` (the entry point). Bank-specific special cases moved
behind `AlertQuirks` on the source, so the pipeline names no bank. A characterization test froze
today's output first, and the split left it byte-for-byte the same.

### Background work, caching, errors

- One scheduler thread (sync, daily backups, purge). Keep it a single thread: SQLite has one
  writer, and the retry policy (exponential back-off, stop on auth failure) is already right.
- Expensive reports are cached against the data fingerprint. That is the right key; keep it the
  only cache, and put a size limit on it.
- Rule for errors: parse failures are data (an observation with a reason), not exceptions;
  infrastructure failures are exceptions and are logged with secrets redacted; user-facing
  messages never contain a stack trace.

### Security model

| Threat | Control | Gap to close |
|---|---|---|
| Another local process claims the first login | One-time setup code | none |
| Web page in the user's browser calls the API | Loopback, CSRF token, host check, CSP, `SameSite` cookie | add a test that every unsafe route rejects a missing token (a loop over the router) |
| Stolen disk or backup | SQLCipher, key in the OS store | recovery kit must be taken seriously: the first-run flow now asks for one |
| Stolen phone token | Hash stored, revocable, SMS only | rate-limit the device endpoint |
| Data sent to a model | Masking, read-only tools, off switch | log what was sent (masked) in the audit trail |
| Malicious dependency | Pinned lockfiles, pinned actions | add `pip-audit` and `npm audit` to CI, Dependabot |

### Observability

A local app needs a log and a health page, not a metrics stack. Keep the rotating redacted log and
`/api/health`; add `/api/system/diagnostics` (versions, migration revision, last sync, last backup,
last start error, database size) and show it in Settings. That is what a support request needs.

## 5. Scale and reliability

**Load (*assumed*).** A heavy user has about 30 transactions a day: about 11,000 a year, 100,000 in
nine years, with two to three observations each. SQLite handles that comfortably. What grows with
it, in order:

1. **Rebuild time** (linear in observations). Benchmark a synthetic 100,000-transaction ledger and
   set a budget; if a rebuild passes about 30 seconds, rebuild only from the changed day forward.
2. **Report queries** per page load. Cached by fingerprint; verify with the same synthetic ledger.
3. **UI list rendering.** Paging at 15 rows and a capped "Show all" keep this bounded.

**Horizontal scaling is a non-goal.** Vertical headroom is large and the design (single writer,
local file) should not be bent to hide that.

**Failure and recovery.**

| Failure | Behaviour |
|---|---|
| Process dies | Task Scheduler relaunches within 5 minutes; `serve` retries with back-off |
| Bad migration | A snapshot is taken first; the start error is written for `status.ps1` and the UI |
| Source change breaks parsing | Reparse rebuilds from stored artifacts, after a snapshot |
| Disk lost | Restore the compact backup with the recovery kit; the restore drill proves it daily |
| Windows reinstall | The key is gone with the credential store: only the recovery kit saves you |

## 6. Quality system

| Layer | Today | Add |
|---|---|---|
| Types and lint | `mypy --strict`, ruff (with `S`, `B`, `DTZ`), `tsc`, ESLint (hook rules, unsafe patterns) | type-aware ESLint once TypeScript 7 is supported; `ruff` for tests as well |
| Architecture | **`test_architecture.py` (new)** | frontend: a test that `features/*` do not import each other |
| Unit | 428 backend tests here, more in CI (incl. a frozen pipeline scenario), 18 frontend | Backend coverage floor is in CI (83%); add a frontend floor |
| Contract | none | OpenAPI snapshot test; one test per phone-app endpoint |
| Property | hypothesis on `money` | money round-trips for every currency; rebuild idempotence |
| End to end | none | one Playwright smoke test: set up, import a fixture statement, see a transaction, open the drawer |
| Frontend | 15 tests | a component test per feature page; test the paging and currency switch |
| Supply chain | locked, pinned actions, `pip-audit`, `npm audit`, Dependabot | SBOM on release |
| Process | one commit so far | trunk with short branches, required checks, conventional commits, `CHANGELOG.md`, semantic versions |

## 7. Trade-offs, made explicit

| Decision | Chosen | Gave up | Revisit when |
|---|---|---|---|
| Storage | SQLite + SQLCipher | Concurrent writers, easy server hosting | A second user or a sync service is wanted |
| Ledger | Derived and rebuildable | Cheap incremental updates | Rebuild passes the time budget |
| Money | Integer minor units, no FX | Cross-currency totals | A user asks for a converted net worth (a view with a dated rate, never stored) |
| Sources | Declarative TOML | Full parsing power | A bank needs code (an escape hatch already exists: entry points) |
| UI | One bundled React app, hash router | SSR, deep links per record | Sharing a link to one record is needed |
| Auth | Local password, one user | SSO, roles | A second person shares the machine |
| API | REST, versioned only where a client is installed | A single global version | A third-party client appears |
| Assistant | In-process tools, masked | A richer agent with writes | Never allow writes without a confirm step |

## 8. Roadmap

Each phase leaves the app working and releasable. Effort is for one developer.

**P0: hygiene (days).** No behaviour change.
- [x] Layering guard test (`test_architecture.py`).
- [x] One-step start (`Munshi.bat`, `munshi start`).
- [x] Dependabot (uv, npm, Actions, Gradle), `pip-audit` and `npm audit` in CI (`audit` job).
- [x] ESLint in CI (`npm run lint`): hook rules and unsafe patterns are errors; 12 React Compiler
  hints are warnings that may not grow (`--max-warnings 12`). It parses TypeScript with Babel
  because `typescript-eslint` needs the TypeScript JS API, which TypeScript 7 does not ship.
  Revisit when `typescript-eslint` supports TypeScript 7; type-aware rules come with it.
- [x] Backend coverage in CI with a floor (`fail_under = 83`, measured 85%; raise it, never lower it).
- [x] `CHANGELOG.md`, version policy (CONTRIBUTING), `CODEOWNERS`, pull-request template.
- [x] `/api/system/diagnostics` and a Diagnostics card in Settings (paths show `~` for the home folder).
- [ ] Left for later: pre-commit hooks, frontend coverage, branch protection (a GitHub setting).

**P1: structure (about 2 weeks).** Done.
- [x] Characterization test (`test_pipeline_golden.py`, 25 transactions frozen in
  `tests/golden/pipeline_scenario.json`), then `pipeline.py` split into `pipeline/` (identity,
  context, grouping, refunds, classify, rebuild).
- [x] `domain/` extracted (money, time, display, parsed types, text helpers, PDF layout data).
- [x] Bank-specific special cases behind a source hook: `AlertQuirks` on a source, answered by the registry.
  The one bank-specific table left in the core is the IFSC code list in `classify.py`.
- [x] The loose modules grouped: `platform/` (config, prefs, db, migrate, bootstrap, logging,
  backup, `models/`, `migrations/`, `security/`), `mcp/`, and a new `intake/` (everything that
  stores evidence and reads it, split out of `ledger/` so the ledger no longer imports readers).
  `reports.py`, `trail.py` and `statements.py` are now packages or split in two.
- [x] No bank is built in: the user adds their bank's alert address (`senders` in
  `preferences.json`, `/api/senders`, Sources page) and a general reader reads it; an old install
  adopts the senders of the mail it already holds.
- [x] `KNOWN_DEBT` is empty; the guard test checks rings and a 500-line cap.
- Not moved, on purpose: `cli.py` (737 lines) and `jobs.py` stay single modules. Make `cli/` one
  module per command group the next time a command is added.
- Not done: `ingest/csv_statement.py` is 819 lines (the guard test's size cap covers only the
  inner packages).
- Done when `KNOWN_DEBT` is empty and no file in `ledger/` is over 500 lines: met.

**P2: contract (about 1 week).** Started; the foundation is in, most routes are not converted.
- [x] OpenAPI snapshot test (`tests/golden/openapi.json`) that fails on any change to the API until
  regenerated on purpose, and a cap on untyped JSON endpoints (`MAX_UNTYPED`, now 58 of 83).
- [x] The phone app's two calls (`claim`, `sms`) are documented under `/api/v1/` and still served
  at the old paths, so installed apps keep working; both are tested.
- [x] Typed responses (`api/schemas.py`) for health, setup, data version, diagnostics,
  preferences and the device endpoints.
- [x] A test that every route that changes data rejects a missing CSRF token (it walks the router).
- [x] First query logic out of a route: recording an answer to a transaction moved from
  `routes_finance.update_transaction` to `ledger/answers.py`.
- [ ] `response_model` on the other 58 JSON endpoints; generated TypeScript types from the OpenAPI
  file (needs `openapi-typescript` added to the frontend).
- [ ] The remaining query sites in `api/` (about 65), moving them into `ledger/` functions.
- [ ] An error envelope with stable codes.
- Done when `api.ts` has no hand-written response types and no route imports `select`.

**P3: frontend (about 2 weeks).** The split is done; the rest is not.
- [x] `pages.tsx` (1,519 lines) is now `frontend/src/features/` (overview, transactions, txn-drawer,
  review, family, reports, sources, settings, common), none over 310 lines.
- [x] Every page opens in a test (`pages-smoke.test.tsx`); review, drawer, paging, diagnostics
  and amount hiding keep their own tests.
- [ ] Move the older feature files (`statements.tsx`, `networth.tsx`, `spending.tsx`, `trail.tsx`,
  `stories.tsx`, `flags.tsx`, `tips.tsx`, `budgets.tsx`, `assistant.tsx`) into `features/`;
  split `App.tsx` (438), `charts.tsx` (408) and `api.ts` (564, goes away with generated types).
- [ ] Playwright smoke test, and component tests that load real data shapes (the new ones only
  check that each page opens).
- Done when no file is over 400 lines and each feature has a test.

**P4: shipping (about 2 weeks).**
- [ ] A signed installer (MSIX or Inno Setup) that bundles Python and the built UI, so `uv` and
  Node are not needed on the user's machine; tagged releases built in CI with an SBOM; an update
  check that only reads a version number.

## 9. What I would revisit as it grows

- **Rebuild time and report speed** once a ledger passes 100,000 rows (measure first).
- **The global time zone and display currency.** Pass them explicitly if a second request context
  ever runs in the same process.
- **Declarative sources** if more than a handful of banks need escape hatches.
- **A second device or user.** Everything here assumes one. That changes storage, auth and sync,
  and deserves its own design, not a patch.
- **The assistant.** Keep it read-only. Any write path needs a confirmation step and an audit entry.
