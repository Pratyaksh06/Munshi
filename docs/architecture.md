# How Munshi fits together

```
 sources            ingest                    ledger                 out
 ───────            ──────                    ──────                 ───
 Gmail ─┐
 .eml ──┼─► artifacts ─► parse (sources) ─► observations ─► pipeline ─► transactions ─► API ─► web UI
 SMS ───┤   (raw, kept)   one source per       (what the     match,      (what you      MCP
 PDF/CSV┘                 sender / header       bank said)    classify    see)
```

## System at a glance

```mermaid
flowchart LR
  subgraph inputs[Where money news comes from]
    GM[Gmail alerts]
    EML[.eml files]
    PH[Android app<br/>bank SMS only]
    ST[PDF / CSV statements]
  end
  subgraph pc[Your computer - one process, 127.0.0.1:8787]
    API[FastAPI routes + auth]
    ING[ingest + sources<br/>parse to observations]
    LED[ledger<br/>pipeline, rules, reports]
    JOB[background jobs<br/>sync, backups]
    DB[(SQLCipher database<br/>in the data folder)]
    KEY[OS credential store<br/>database key, tokens]
    MCP[MCP server<br/>stdio, read-only]
  end
  UI[Web app<br/>React, served from frontend/dist]
  AI[AI assistant<br/>optional, names masked]
  GM --> ING
  EML --> ING
  PH -->|one-time-code link, token| API
  ST --> API
  API --> ING --> DB
  JOB --> ING
  DB --> LED --> API --> UI
  KEY -.-> DB
  DB --> MCP
  MCP -.-> AI
```

| Concern | How it is handled |
|---|---|
| Where it runs | One Python process (`python -m munshi serve`), started at logon by a Task Scheduler task. Binds to loopback only; it refuses another address unless told to. |
| Storage | One encrypted SQLite file (SQLCipher) in the per-user data folder. The key lives in the OS credential store. Encrypted backups are written daily. |
| Source of truth | The stored artifacts (alerts, SMS, statements) and your decisions. Transactions are derived and can be rebuilt at any time. |
| Money | Integer minor units plus a currency code. No conversion, no sums across currencies. |
| Trust boundaries | The phone sends only bank SMS, with a revocable token. The AI assistant and MCP tools see masked names and numbers, and MCP is read-only. |
| Data leaves the machine | Only if you turn on Gmail sync or the assistant. Nothing else makes outbound calls. |

## Pieces

**Artifacts.** Every email, SMS and statement is stored as received. Nothing downstream is
allowed to be the only copy of a fact, so the ledger can always be thrown away and rebuilt.

**Sources** (`backend/src/munshi/sources/`). A source knows how to read one bank's mail, SMS or
statements. None ships with the app. The registry collects them from installed packages (entry
point group `munshi.sources`) and your own folder (later wins). It also holds the alert addresses
the user added (Sources page, `senders` in `preferences.json`): Gmail is asked for those alone, and
mail from them that no source claims goes to the general reader (`ingest/alert_email.py`). An
install from before this keeps the senders of the mail it already holds, and rows read by a reader
that is no longer installed are kept as they are. Generic SMS
and PDF/CSV statement readers work without any source. TOML sources are compiled into the same classes you would write by hand
(`declarative.py`). See [adding-a-source.md](adding-a-source.md).

**Observations.** A parsed message becomes an observation: amount in minor units, its currency, direction, time,
rail, reference, counterparty. An observation records what a bank said and is never edited.

**Pipeline** (`ledger/pipeline/`). Turns observations into transactions. An alert and a
statement row describing the same payment are matched, by reference when there is one and by
amount and time when there isn't, and become one transaction. Rules classify it; whatever the
rules can't decide goes to the review queue.

The order is fixed, and the first that applies wins: your own answer for that transaction, your
rules, your own accounts and the people you track, then **what your answers say about that payee**
(`pipeline/learning.py`: two or more of your answers that agree, at least 80% of them, and the
explanation says so), then the built-in keywords, then a guess from the shape of the name. Only
your answers teach it; its own guesses never do, so a wrong guess can't reinforce itself.

**Regular payments** (`ledger/recurring.py`, `/api/recurring`, the `munshi_regular_payments` tool)
are read from the ledger, not stored: a payee paid three or more times at a weekly, fortnightly,
monthly, quarterly or yearly rhythm, with the next due date, the monthly cost, and whether it is
late, has stopped or changed price. They change no total.

**Decisions.** What you choose (category, person, note, "not a real transaction") is stored
against the transaction, not against the parse, so reparsing never loses it.

**Reparse.** The registry has a fingerprint (ids, versions, senders). When it changes, the next
start (or **Reload sources**) re-reads every stored artifact and rebuilds. A snapshot is taken
first.

## Where things are

| Path | What |
|---|---|
| `backend/src/munshi/domain/` | plain values and rules with no I/O: money, time, parsed alerts, PDF layout |
| `backend/src/munshi/platform/` | settings, encrypted database, `models/`, `migrations/`, `security/` (credential store, passwords, sessions), backups, logging |
| `backend/src/munshi/sources/` | source base classes, registry, TOML loader, CLI |
| `backend/src/munshi/ingest/` | readers for Gmail, `.eml`, SMS, PDF and CSV statements |
| `backend/src/munshi/ledger/` | `pipeline/` (alerts to transactions), `reports/`, `trail/`, rules, journal |
| `backend/src/munshi/intake/` | storing evidence, reading it with `ingest`, uploads, removing history, compact backups |
| `backend/src/munshi/mcp/`, `assistant/`, `jobs.py` | the MCP tools, the built-in assistant, the scheduler |
| `backend/src/munshi/api/`, `cli.py` | delivery: FastAPI routes and the command line |
| `frontend/src/` | React app; `features/` holds one module per page, `skins.css` the look |
| `android/` | SMS forwarder |

## Look

`<html data-skin="minimalistic" data-theme="light|dark">`. The look is a frosted bar on top, black
and white, hairlines, and square bordered sections that turn to glass when you point at or select
them. Its palette, type, corner shapes, layout, chart palette and motion are in
`frontend/src/skins.css`, on top of the base styles in `styles.css`. `glass.ts` adds the few
behaviours CSS can't (the selected section, the pointer light, the scrolled-bar flag). Charts that show a share of a
total are drawn in `shares.tsx` (a hairline ring beside a table).

The light/dark choice is stored in the browser and set before first paint by
`public/skin-init.js`, a separate file because the content security policy forbids inline scripts.

## The assistant

`backend/src/munshi/assistant/` is the optional in-app AI assistant (see `docs/assistant.md`).
`service.ask` sends the chat to a provider (`providers.py`) with the MCP server's tool list, runs
the tool calls it asks for through `mcp.server` against a separate, read-only connection pool, and
passes everything through `redact.Redactor` on the way out and back. Choices are in
`<data dir>/assistant.json`; the key is in the credential store.

## The API contract

`api/schemas.py` holds the typed responses. The OpenAPI document is committed as
`backend/tests/golden/openapi.json`, and a test fails when the API changes without it, so a change
is always a decision. The phone app's calls are under `/api/v1/` (the old `/api/devices/claim` and
`/api/sms` still work for apps already installed). Run `UPDATE_GOLDEN=1 uv run pytest
tests/unit/test_api_contract.py` after an intended change and review the diff.

## Known limits

- A bank whose alerts repeat each other (a generic "successful" mail on top of the real one, an
  auto-debit advice sent twice) is handled for the general reader by template kind, and a source can
  say so in its `AlertQuirks`; the pipeline names no bank. Quirks can be written in a Python source
  today, not yet in a TOML file.
- Single user, single machine. There is no multi-user model.

## Review and flags

Two separate things, so a doubt never silently changes your numbers:

- **The review inbox** holds transactions the ledger could not classify with confidence. They stay out of income and spending until you answer. Each card can offer *As before* (what you chose for that payee at least twice, when that choice was steady), and a card can pass its answer to the other waiting payments to the same payee.
- **Flags** (`ledger/flags.py`) are questions worked out from your own history: a payment far above the usual for its category, a large first payment to a payee, the same amount to the same payee within a day, a monthly charge that changed price, and bank charges or penalties. They are computed when asked for and change no total. *Looks fine* hides the automatic flags on one transaction; *Mark to check later* is your own flag, with an optional note. Both are stored as decisions (`flag_ok`, `flagged`), so they survive a re-import. The thresholds are constants at the top of the module.

The read-only `munshi_flags` tool exposes the same list to the assistant and to MCP clients.

## Currencies and time zone

Every stored amount is integer minor units next to a three-letter currency code (observations,
transactions, accounts, statements, holdings, loans and budgets all carry one). `money.py` knows how
many minor-unit digits each currency has (two for most, none for yen, three for the dinar).

Munshi never converts between currencies and never adds them. One request reads one currency: the
web app sends it as an `X-Currency` header (or `?currency=`), and `db.scope_to_currency` makes every
query on those tables filter by it, so the reports, rules and charts need no currency parameter of
their own. Writes are not filtered, so an edit always finds its row; a row created from the web app
takes the currency being viewed. Ingest and rebuild work across all currencies, and the pipeline
only ever pairs, nets or de-duplicates rows of the same currency. The sentences the server writes
("₹1,200 vs ₹980") are formatted in the request's currency through `display.py`.

The user's choices live in `preferences.json` in the data folder (`prefs.py`, `/api/preferences`):
the main currency, the currencies kept, the time zone, and the "worth a look" amounts for each
currency other than the rupee (the rupee's come from `MUNSHI_*_RUPEES`). The time zone is applied
through `timeutil.LOCAL`, a tzinfo that always follows the current choice. Indian-bank formats keep
their own `IST`, because those banks' alerts are in it whatever the user's zone.
