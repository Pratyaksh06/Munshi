# Contributing

Thanks for looking. The most useful contribution is **making the general readers understand one
more kind of alert or statement**; the rest of this page is for everything else.

## Reading more banks

Munshi ships no reader for any particular bank, and pull requests shouldn't add one. If an alert or
statement is misread:

- add a made-up sample of its wording to `backend/tests/bank_samples.py` (or
  `statement_samples.py`) with a test that shows what should be read;
- **make up every name, account number, reference and amount**, and leave the bank unnamed. Do not
  paste a real alert, even with a few digits changed;
- fix `ingest/alert_email.py`, `ingest/sms.py` or the statement readers so it passes.

For a reader only you need, write a source file: see [docs/adding-a-source.md](docs/adding-a-source.md).
`munshi sources check` runs the tests embedded in it.

## Setting up

```
cd backend && uv sync --locked
cd ../frontend && npm ci
```

Before sending a change, these should pass:

```
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest

cd ../frontend
npm run lint
npm run typecheck
npm test
npm run build
```

CI runs the same on Linux and Windows, plus a coverage floor, a dependency audit and the
architecture test (`backend/tests/unit/test_architecture.py`: a new import between packages must be
listed there on purpose; see [docs/system-design.md](docs/system-design.md)).
Two more files are checked against the code and regenerated on purpose, never by hand:
`backend/tests/golden/openapi.json` (the API) and `backend/tests/golden/pipeline_scenario.json`
(what the pipeline produces on a fixed scenario). If a change to either is intended, run
`UPDATE_GOLDEN=1 uv run pytest tests/unit/test_api_contract.py tests/unit/test_pipeline_golden.py`
and review the diff in the pull request.

## Ground rules

- **Money is integer minor units plus a currency code.** No floats anywhere near an amount. Never add amounts of different currencies; the database session is scoped to one currency at a time (`db.scope_to_currency`).
- **Raw mail and statements are kept**, and the ledger can be rebuilt from them. Parsers must be
  repeatable; user decisions (categories, notes, people) belong to the transaction, not the parse.
- **No real data in the repository**: not in tests, fixtures, screenshots or comments. Use made-up
  names and numbers. `*.db`, `*.pdf`, `*.csv` and `*.eml` are git-ignored on purpose; test fixtures
  are the exception and must be synthetic.
- **Nothing phones home.** No analytics, no remote fonts, no third-party calls from the server.
- Keep the server bound to loopback by default.
- Match the surrounding style. Comments say why, not what.

## Reporting bugs

Say what you did, what you expected and what happened. If a parser failed, include a **redacted**
copy of the alert (replace names, numbers and references). For security issues see
[SECURITY.md](SECURITY.md) and don't open a public issue.

## Versions and releases

- **Semantic versions** (`MAJOR.MINOR.PATCH`). While the major version is 0, a MINOR bump may
  change behaviour; after 1.0, only a MAJOR one may break a user or the phone app.
- **The phone app's API is a promise.** The app is installed on a device and updates when its owner
  chooses, so its endpoints keep working across at least two releases. Add, never change.
- Every user-visible change goes in [CHANGELOG.md](CHANGELOG.md) under *Unreleased*. A release moves
  that section under a version and date, and the version is set in `backend/pyproject.toml` and
  `frontend/package.json` together.
- Branches are short and merge through a pull request with the checks green. Commit messages say
  why, in the imperative ("Scope reads to one currency").
- Dependency updates arrive weekly as grouped Dependabot pull requests. Security fixes are merged
  the same day; the rest only with the checks green.
