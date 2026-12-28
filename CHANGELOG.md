# Changelog

All notable changes to Munshi. The format follows [Keep a Changelog](https://keepachangelog.com/),
and versions follow [Semantic Versioning](https://semver.org/) (see [CONTRIBUTING.md](CONTRIBUTING.md#versions-and-releases)).

## [Unreleased]

### Changed
- Dark mode is charcoal grey with a hint of purple instead of black.
- No bank's name is built in any more. Add your bank by name on **Sources & sync** so its texts,
  emails and statements are matched; an unknown bank is listed under its own short code.

### Security
- **Changed:** changing or resetting the password now unlinks every phone and SMS key, so link
  them again afterwards. Untick the box in Settings, or use `reset-password --keep-phones`, to
  keep them.
- A PDF that unpacks to a huge size can't take the computer's memory: its reader is capped.
- A forged Gmail header can't pass the sender check in mail that another server received first,
  whether you import it or Gmail collects it from another mailbox.
- A Gmail client file with a second, `web`, section is refused: Google's library would use that
  one instead of the one that was checked.
- The database is no longer locked while a password is checked, and too many sign-ins at once
  are turned away.
- A very long web address can no longer stall the app while it is written to the log.
- Only a few passwords are checked at once, so a flood of sign-ins can't use up the memory.
- The sign-in delay no longer reveals which username exists.
- Search words and file names in web addresses are left out of the log file.
- The Gmail client file is accepted only if it signs you in through Google's own addresses.
- More shared mail hosts can't be added as a whole domain.
- The assistant's privacy setting now says which names it hides.
- A web address naming a network share (`\\host\share`) is no longer looked up on disk. On
  Windows that connected to the other computer and offered it your login, without signing in.
- The sender check can't be fooled by an address that carries its own `dmarc=pass`: quoted text
  and comments are set aside, and there must be exactly one DMARC result.
- **Changed:** `import-emails` counts only mail that a trusted server marked as genuine. Other
  files are stored but not counted until you run it again with `--trust-unverified`.
- The assistant's API key is sent only to the provider and address it was entered for, and a
  redirect from that address is not followed.
- Request bodies have a size limit, and sign-in attempts that arrive together can no longer all
  get in before the slow-down starts.
- Gmail sync asks for nothing when no bank is switched on. An empty sender list made the search
  `from:()`, which does not limit it, so the whole mailbox would have been downloaded. Mail whose
  sender address is not one of a switched-on bank's is now dropped even if Gmail returns it.
- PDF statements are read with `pdfminer.six` directly. `pdfplumber` is gone, and with it `pillow`
  (`CVE-2026-137940`, which had no fixed release) and `pypdfium2`. The words and positions read
  from a page are the same as before.
- The frontend's test tool `jsdom` was upgraded, which fixes a denial-of-service in `parse5`.

### Added
- Any currency, or several at once, with no conversion between them. A currency switch in the
  header, per-currency amounts in Settings, and a time zone setting.
- A frosted-glass look on the minimalistic theme: a blurred top bar, glass for the section you
  point at or select, a blurred background behind the transaction panel, and slower, smoother
  motion. All of it switches off with the system's reduced-motion and reduced-transparency
  settings.
- Transactions open 15 at a time, with "Show 15 more" and "Show all".
- "When you spend" fills its row, with larger squares and a list of the busiest times.
- `Munshi.bat` and `munshi start`: one step to set up, start in the background and open the app.
- `/api/system/diagnostics` and a Diagnostics card in Settings.
- Architecture guard test (`test_architecture.py`), `docs/system-design.md` and the first ADR.
- Dependabot, dependency audits, ESLint and a coverage report in CI.

### Changed (banks)
- No bank is built in. Add your bank's alert address under Sources & sync → Your bank's alert
  emails, and a general reader reads its alerts (rupees); Gmail is asked only for the addresses you
  added. Source files of your own still work and take precedence.
- Upgrading keeps everything already read: the senders of stored mail are saved automatically, and
  rows read by a reader that is no longer shipped are left as they are. Take a backup first
  (`munshi backup`). New mail is read by the general reader, which takes less detail from some
  alerts than the old bank-specific one.

### Fixed
- The Overview no longer lists the bank of a relative's uploaded statement among your sources.
- A refund with no sender named in the Review inbox says so instead of showing a blank.
- "1 transfer needs a purpose" on the Family page, instead of "1 transfers need".

### Fixed (layout)
- On wide screens the Overview and Spending no longer squeeze into four columns, which pushed the
  money table out of its card and left a column empty.
- Side-by-side cards on Money trail, Net worth and Settings end on the same line; Top merchants
  has the full width; the newest month in the category grid is no longer cut off; and nothing
  scrolls sideways on a phone.
- Stepping from month to month on Spending no longer moves the ring or the arrows.

### Added (analysis)
- The pipeline learns what a payee is from your own answers: after two that agree, the next
  payment to that payee is filed the same way, and says why. Your rules and people still win.
- Regular payments: a card on the Spending page (and an assistant tool) showing what repeats,
  when the next is due, the monthly cost, and what is late, stopped or changed price.

### Fixed
- Category keywords matched pieces of words ("Digital" as insurance, "Metropolitan" as transport).

### Changed
- The phone app's calls are also available under `/api/v1/` (the old paths keep working). The API
  is now checked against a committed OpenAPI snapshot.
- The big `pages.tsx` is split into one file per page under `frontend/src/features/`.
- Code layout (no change in behaviour): the pipeline is a package, the loose modules are grouped
  into `domain/`, `platform/`, `intake/` and `mcp/`, and bank-specific alert quirks live with their
  source. Source plugins can now describe how a bank's alerts repeat each other (`AlertQuirks`).
- The default port is now 8787 (it was 8765).
- Settings and every page use clearly separated, bordered sections.

### Removed
- The Madhubani and Khadi themes. Minimalistic is the only look.

## [0.1.0]

First version: reads bank alerts and statements into a local, encrypted ledger, with review,
reports, net worth, loans, a phone SMS forwarder and an optional assistant.
