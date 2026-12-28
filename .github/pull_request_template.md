## What and why

<!-- One or two sentences. Link the issue if there is one. -->

## Checklist

- [ ] Tests added or updated, and they fail without the change
- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest`
- [ ] `npm run lint && npm run typecheck && npm test && npm run build`
- [ ] No real names, account numbers, amounts or alerts anywhere (tests, docs, screenshots)
- [ ] Money stays integer minor units with a currency; nothing adds different currencies
- [ ] A new database column or table has a migration, tested on old data
- [ ] A new import between packages is deliberate: `tests/unit/test_architecture.py` updated and explained
- [ ] User-visible change noted in `CHANGELOG.md` under *Unreleased*
- [ ] An API change keeps the installed phone app working (or is versioned)
