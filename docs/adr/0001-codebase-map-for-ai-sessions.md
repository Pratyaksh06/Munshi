# ADR-0001: Give AI coding sessions a generated map of the code (Graphify, on trial)

**Status:** Proposed. Nothing is installed yet.
**Date:** 2026-12-22
**Deciders:** the maintainer

## Context

Munshi is about 230 tracked files: a FastAPI/SQLCipher backend (`ingest`, `sources`, `ledger`, `api`,
`models`, `security`, `assistant`), a React app, and a small Android SMS forwarder. See
[architecture.md](../architecture.md) for how the parts fit.

An AI coding session starts with no memory of this layout, so it spends tokens searching and
reading files just to find where something lives (for example, which modules touch the currency
scope, or what calls `pipeline.identity`). The same exploration is repeated every session.

[Graphify](https://github.com/Graphify-Labs/graphify) is a tool that parses a repository into a
queryable graph (modules, functions, imports, calls) and writes it to `graphify-out/`. It can be
registered as a skill for Claude Code, so a session asks the graph a question instead of reading
files. What I could confirm from its README (not by running it):

- Code is parsed locally with tree-sitter. No model is used for code, so a code-only build needs
  no API key and sends nothing out.
- Documents, PDFs and images are the exception: they go through a model (your assistant or a
  configured backend). `GRAPHIFY_BACKEND=none` is documented as turning that off.
- It has an optional hosted MCP service and a paid app. Both are extras, not needed.
- `graphify install` can add a PreToolUse hook (and, with a strict setting, block Read/Grep).
- The Python package is `graphifyy` (two y's); the README warns that other `graphify*` packages
  are not the same project.
- Its own README says token savings depend on size: large mixed corpora show big savings, a
  tiny library about none. The "71.5x" figure is for a 52-file mixed corpus and is the vendor's
  claim, not a measurement on this project.

Constraints that matter here: the repo is public-bound and holds no personal data (the user's data
lives outside it); generated files must never be pushed; and nothing that sends project text to a
third party should happen by default.

## Decision

Try Graphify on this repo, **code only, local only, project-scoped**, and keep it only if it
measurably cuts tokens on our own questions. The hand-written [architecture.md](../architecture.md)
stays the record of *why*; the graph is a generated index of *where*.

Guard rails:

1. Install from PyPI `graphifyy`, pinned to an exact version, after checking that the package page
   links to the Graphify-Labs repository.
2. Build with `GRAPHIFY_BACKEND=none` and no document extraction. No hosted MCP, no app account.
3. Install the skill for this project only (`graphify install --project`), without the strict
   hook. Review what it writes to `.claude/` before accepting it.
4. `graphify-out/` is git-ignored (done) and rebuilt on demand, never committed.
5. Exclude data folders, builds and caches with `.graphifyignore` (`.venv`, `node_modules`, `dist`).

## Options Considered

### Option A: Do nothing

| Dimension | Assessment |
|-----------|------------|
| Complexity | None |
| Cost | Repeated exploration tokens every session |
| Risk | None |
| Team familiarity | Full |

**Pros:** nothing new to trust or maintain.
**Cons:** every session re-discovers the layout.

### Option B: Hand-written map only (architecture.md plus a short `CLAUDE.md` index)

| Dimension | Assessment |
|-----------|------------|
| Complexity | Low |
| Cost | Some writing; goes stale unless updated |
| Risk | Low |
| Team familiarity | Full |

**Pros:** no dependency; explains intent, which a graph cannot.
**Cons:** shows modules, not call paths; drifts as code changes.

### Option C: Graphify, code only, local (chosen, on trial)

| Dimension | Assessment |
|-----------|------------|
| Complexity | Medium (one tool, one skill, one ignore file) |
| Cost | Free; a rebuild per big change |
| Risk | Low with the guard rails; a third-party tool that edits assistant config |
| Team familiarity | New |

**Pros:** answers "what calls X / how does A reach B" without reading files; always matches the
code; code parsing stays on this machine.
**Cons:** a new dependency; savings on a repo this size are unproven; the graph shows structure,
not intent; it needs a rebuild after large changes (a post-commit hook can do it).

### Option D: Graphify with documents, hosted MCP and strict hooks

**Pros:** the most automatic.
**Cons:** sends document text to a model or a hosted service, and can block normal file reads.
Rejected for a project that handles finance data and is meant to stay local-first.

## Trade-off Analysis

The real question is whether the savings are worth one more trusted tool. Option B captures most
of the benefit for a codebase this size at no risk, and we already have it. Option C adds what B
cannot: exact call and import paths. Its cost is small and reversible (`graphify uninstall
--purge`), so the sensible move is a short, measured trial rather than a commitment. Option D
gives up the local-first property for convenience and is not worth it.

## Consequences

- Sessions can ask structural questions cheaply; the graph is regenerated, not maintained by hand.
- One more tool to keep current, and one more thing that touches assistant configuration.
- `architecture.md` must still be updated by hand when a design decision changes.
- Revisit after the trial; drop it if the numbers don't hold.

## Trial and exit criteria

Pick five real questions (for example: "where is the currency filter applied?", "what writes a
transaction?", "which routes use `RequestCurrency`?", "what does the pipeline call to match a
statement row?", "where is the session password checked?"). Answer each in a fresh session with
and without the graph; record tokens used and whether the answer was right.

Keep it if the graph cuts tokens by about a third or more with no loss of accuracy. Otherwise
uninstall it and keep Option B.

## Action Items

1. [x] Add `graphify-out/` to `.gitignore`.
2. [ ] Confirm the install guard rails above with the maintainer, then install.
3. [ ] Add `.graphifyignore`, build the graph, review `GRAPH_REPORT.md` for anything surprising.
4. [ ] Run the five-question trial and record the result at the bottom of this file.
5. [ ] Decide: Accepted (keep), or Superseded (removed).
