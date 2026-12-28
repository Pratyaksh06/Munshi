<div align="center">

# Munshi

**A personal finance ledger that lives on your own computer.**

It reads the alerts and statements your bank already sends you, turns them into one clean list of
transactions, and shows you where the money went. Nothing leaves your machine. There is no account
to sign up for.

![Local first](https://img.shields.io/badge/local--first-no%20cloud-1a1a1a)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![React 19](https://img.shields.io/badge/react-19-61dafb)
![Encrypted with SQLCipher](https://img.shields.io/badge/database-SQLCipher-2e7d32)
![MIT licence](https://img.shields.io/badge/licence-MIT-blue)

<img src="docs/screenshots/overview.png" alt="Munshi overview page" width="820">

<sub>All screenshots in this README use invented people, merchants and amounts.</sub>

</div>

*Munshi* is the Hindi word for the clerk who keeps the books.

It works in **any currency**, or several at once: you pick your main currency and the others you keep
money in, and look at one at a time. Amounts in different currencies are never added together, and
no exchange rates are involved. Your time zone is yours to set too. It began with Indian banking in
mind (rupees, UPI, IMPS/NEFT, NACH, salary cycles, the way Indian banks word their alerts), so that is
where it is most polished. No bank is built in: you add the address your bank sends alerts from,
general readers handle those emails, SMS and PDF/CSV statements from most banks, and **teaching it
your bank's exact wording is a small text file, not a code change** (see
[Adding a bank](#adding-a-bank)); a bank anywhere in the world works the same way, with a
`currency` line in the file.

---

## Contents

- [Why Munshi](#why-munshi)
- [Feature overview](#feature-overview)
- [A tour of the app](#a-tour-of-the-app)
- [Installation](#installation)
- [Getting your transactions in](#getting-your-transactions-in)
- [Adding a bank](#adding-a-bank)
- [Backups, recovery and your data](#backups-recovery-and-your-data)
- [Security and privacy](#security-and-privacy)
- [Optional: AI assistant and MCP server](#optional-ai-assistant-and-mcp-server)
- [Phone apps (Android and iPhone)](#phone-apps-android-and-iphone)
- [Command-line reference](#command-line-reference)
- [Configuration](#configuration)
- [How it works](#how-it-works)
- [Project layout and tech stack](#project-layout-and-tech-stack)
- [Development](#development)
- [Known limits](#known-limits)
- [Contributing, security reports, licence](#contributing-security-reports-licence)

---

## Why Munshi

- **Your data stays yours.** The database is encrypted on disk, the server only listens on
  `127.0.0.1`, and nothing phones home: no analytics, no remote fonts, no third-party calls.
- **It uses what you already get.** No bank logins, no screen scraping, no aggregator. Munshi reads
  alert emails, bank SMS and the statements you download.
- **It is honest about doubt.** Anything it can't classify with confidence goes to a review inbox and
  stays out of your income and spending totals until you answer. It never silently guesses a number.
- **It remembers your answers.** Raw emails and statements are kept, and the ledger can always be
  rebuilt from them. Re-reading old mail with a better parser never throws away a category or note
  you set.
- **It describes; it does not advise.** Every figure is arithmetic over your own transactions.

---

## Feature overview

### Getting data in

- **Gmail (read-only).** Connect once; Munshi fetches only mail from the senders of the sources you
  have installed, every few hours, and cannot send, change or delete anything.
- **Saved emails.** Import `.eml` files or JSON lines from any mail client or provider.
- **PDF and CSV statements.** Drag them onto the Statements page. A generic reader finds columns
  by their header names, for most banks; a bank with a dedicated reader in the list on the Sources
  page uses that once you switch it on. Password-protected PDFs
  are supported.
- **Bank SMS.** An Android app forwards bank SMS to your own server; iPhone does the same through a
  Shortcuts automation. A generic reader handles most Indian banks. OTPs are dropped before anything
  is stored.
- **By hand.** Add a cash entry, or a purchase someone else paid for you on their card.
- **Pluggable banks.** A TOML file (no programming), a Python file, or an installable package.

### Turning it into a ledger

- **One transaction per payment.** An alert and a statement row describing the same payment are matched
  (by reference number, else by amount and time) and merged.
- **Failed and duplicate alerts handled.** Failed UPI payments, refunds, reversals, NACH alerts sent
  twice, and card verification charges are recognised rather than double-counted.
- **Double-entry journal underneath.** Every report is a sum over balanced journal lines, so transfers,
  family savings and loans can never leak into income or spending.
- **Readable rules.** Built-in merchant keywords classify most payments. Add your own rules from any
  transaction ("always treat this payee as Groceries").
- **Review inbox.** Transfers to people above a threshold, unclear payments and refunds wait for you.
  Cards can offer *As before* when you've answered the same way for that payee, and can pass an answer
  on to other waiting payments to the same payee.
- **Rebuild and reparse.** Add a bank or improve a parser and every stored message is read again.
  A snapshot is taken first.

### Understanding your money

- **Overview** with salary-cycle spending, pace per day, income vs spending vs invested vs family,
  net cash flow, and insights drawn only from your own numbers.
- **Spending** by group, category, merchant and individual payment, per salary cycle, month, calendar
  year or tax year, with comparisons to the previous period and a 12-cycle trend.
- **Monthly budgets** per category or for everything, with a straight-line projection to month end.
- **Flags** ("worth a second look"): a payment far above your usual for its category, a large first
  payment to a payee, the same amount to the same payee within a day, a subscription that changed
  price, and bank charges or penalties. Flags never change a total. Dismiss with *Looks fine*, or
  add your own *Mark to check later*.
- **Family and loans.** People you share money with, who owes whom, and the reason behind each
  transfer (savings kept with them, loan given, household expenses, gift...).
- **Money trail.** Upload a family member's statement and follow the money you sent them to where it
  ended up: still in their account, spent by them, paid on to others, or back to you.
- **Net worth.** Bank balances, investment holdings, money lent, loans owed, bank loans with an
  estimated payoff, and a cash cushion (how many months of recent spending your visible money covers).
  Positions the data can't support are listed separately, not forced into the total.
- **Connected transactions.** Tie 2-4 transactions into one story (a purchase on a friend's card and
  your UPI repayment) without double-counting.
- **Reports and exports.** Category-by-month spending matrix, monthly summary, all-transactions CSV,
  a full JSON export, and a **CA pack**: a zip of CSVs organised for your accountant (income by head,
  investments, loan repayments, family flows, statement checks). It says plainly what it cannot know,
  such as TDS and capital gains.
- **Statements checked.** Each statement's printed balance column is verified row by row, matched to
  your alerts, and analysed by category.

### Using it

- Light and dark themes, with a one-click **hide amounts** switch for when someone is looking.
- Live data: pages refresh on their own when a sync, import or edit changes something.
- Keyboard-friendly, with skip links and labelled controls.
- Optional tips and a daily pop-up, which you can switch off.

### Keeping it safe

- Encrypted database (SQLCipher), key in the operating system's credential store.
- Argon2 password hashes, idle and absolute session timeouts, growing delay on failed sign-ins.
- Strict content security policy, loopback-only binding, CSRF protection.
- Audit log of every change.
- Daily encrypted backups, compact backups with a test restore, recovery kit, and a verified
  delete-before tool.

### Extras

- **Optional AI assistant** inside the app: read-only, pseudonymises names before anything is sent, and
  can run on a model on your own computer.
- **Optional read-only MCP server** for assistants such as Claude Desktop.
- **Android SMS forwarder** with no third-party libraries.
- **Windows background service** installer (scheduled task with a watchdog).

---

## A tour of the app

The app is one page with a thin top bar. Pages are grouped as *Money*, *People* and *Data*.

### Sign in

First run asks for the one-time setup code that `munshi init` prints on your computer, then a
username and a password of at least 12 characters.

<img src="docs/screenshots/login.png" alt="Sign-in screen" width="640">

### Overview

Where your money came from and where it went. The headline is spending so far in the current salary
cycle, with the daily pace needed to match last cycle. Below are income, actual spending, amounts
invested, money sent to family, net cash flow, and the share of income invested. A card points at
payments waiting for your answer, a ring-and-table shows how income was used, and **Insights** state
facts from your data (never advice).

Switch between *Salary cycle*, *This month*, *Last month*, *3 months* and the financial year.

<img src="docs/screenshots/overview.png" alt="Overview" width="820">

<details>
<summary>Dark theme</summary>

<img src="docs/screenshots/overview-dark.png" alt="Overview in the dark theme" width="820">

</details>

### Spending

Spending by group, then category, then merchant, then each payment. Compare with the previous period,
see what is **not** counted as spending (income, investments, family transfers, items awaiting your
answer), set **monthly budgets**, and read a 12-cycle history by group.

<img src="docs/screenshots/spending.png" alt="Spending" width="820">

### Transactions

Every payment, searchable by payee, reference or category, and filterable by type, category and date.
Open any row for a drawer that explains **why it was classified that way**, shows the evidence (the
alert, the statement row), lets you change type, category, person and note, create a rule from it,
connect it with related transactions, or mark it to check later. Export the current filter as CSV, or
add a transaction by hand.

<img src="docs/screenshots/transactions.png" alt="Transactions" width="820">

### Review inbox

What Munshi couldn't decide on its own. Large transfers to or from people ask what the money was for
(savings, loan, household, gift...). Refunds ask which purchase they were for. Until you answer,
these count as neither income nor spending, and the overview says so. The section below the cards,
*Worth a second look*, lists automatic flags such as a possible duplicate payment.

<img src="docs/screenshots/review.png" alt="Review inbox" width="820">

### Family and loans

A page per person you share money with: totals each way, the purpose of each transfer, **who owes
whom**, and a history. Friends can be tracked for loans only (lent, got back, still owed), and a banner
links straight to the Money trail.

<img src="docs/screenshots/family.png" alt="Family and loans" width="820">

### Money trail

Upload a family member's statement, and Munshi follows the money you sent them. It uses two simple,
stated rules: an exact amount that leaves within three days of arriving is the same money, otherwise
the oldest money is used first. Open any transfer to see where it went.

<img src="docs/screenshots/money-trail.png" alt="Money trail" width="820">

### Net worth

What you own and what you owe, grouped into buckets a person thinks in: bank accounts, investments you
enter (with SIPs added at cost until you refresh the value), money still with family, money people
owe you, money you owe, and **bank loans** (enter the balance your lender shows; repayments seen
since are deducted, interest and the payoff date are estimated). A **cash cushion** says how many
months of recent spending your visible money would cover. Anything that can't be verified from the
data is listed under *Not counted* with the reason, and duplicate spellings of a name can be merged.

<img src="docs/screenshots/net-worth.png" alt="Net worth" width="820">

### Reports

A category-by-month matrix (darker means more) and a monthly summary of income, spending, invested,
sent to and received from family, and cash withdrawn. Export everything as CSV or JSON, or build the
**CA pack** for a given tax year.

<img src="docs/screenshots/reports.png" alt="Reports" width="820">

### Statements

Upload a PDF or CSV and it is checked by fixed rules (no AI): the bank's own running balance must
follow from the rows, rows are matched to your alert emails, and spending is analysed by category.
Your own statements feed the ledger: rows confirm alerts, and rows no alert reported become
transactions. A family member's statement is analysed on its own and never counts as your income or
spending. Only the extracted text is stored, inside the encrypted database, not the file.

<img src="docs/screenshots/statements.png" alt="Statements" width="820">

### Sources and sync

Add the addresses your bank sends alerts from, connect Gmail, see recent sync runs, emails that were not
understood, and your backups. **Reload sources** re-reads every stored message after you add or
change a source file.

<img src="docs/screenshots/sources.png" alt="Sources and sync" width="820">

### Settings

People and their bank-name spellings, your accounts, your own rules, change password, remove history
before a date, tips, the phone app (link an Android phone, create an iPhone key, download the APK), and
the optional AI assistant.

<img src="docs/screenshots/settings.png" alt="Settings" width="820">

---

## Installation

### Requirements

| Needed | Version | Notes |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | any recent | Installs Python 3.12 for you. |
| Node.js | 20 or newer (CI uses 22) | Only to build the web app once. |
| An operating system with a credential store | Windows, macOS or Linux | Windows Credential Manager, macOS Keychain, or Secret Service (GNOME Keyring, KWallet) on Linux. The database key is kept there. |

JDK 17 and the Android SDK are needed only if you want to build the Android app yourself.

### Quick start on Windows: double-click

Install [uv](https://docs.astral.sh/uv/) and Node.js once (`winget install --id astral-sh.uv -e` and
`winget install --id OpenJS.NodeJS.LTS -e`), then double-click **`Munshi.bat`**. That is all.

- **First time:** it sets everything up (a few minutes), starts Munshi in the background, opens
  your browser, and shows a one-time **setup code** for the sign-in page. It also offers to write
  a recovery kit; do that, it is the only way back in after a Windows reinstall.
- **Every time after:** it opens the app, starting it first if it is not running. There is no
  console to keep open and no log scrolling past.

Munshi also starts by itself when you sign in to Windows, so most days you only need your browser
bookmark. Pin `Munshi.bat` to the Start menu or send a shortcut to the desktop if you like.

### Quick start (any platform)

`uv run munshi start` does the last step for you on any system: it starts the server in the
background if it is not running, prints the setup code on a first run, and opens the browser.

```bash
git clone <this repository>
cd munshi

# 1. Backend: install, create the encrypted database, print a one-time setup code
cd backend
uv sync
uv run munshi init

# 2. Frontend: build the web app once
cd ../frontend
npm ci
npm run build

# 3. Run (in the background, then open the browser)
cd ../backend
uv run munshi start
```

To watch the log in this console instead, use `uv run munshi serve` (Ctrl+C stops it).

Open <http://127.0.0.1:8787>, enter the setup code `munshi init` or `munshi start` printed, and choose a username and
a password of at least 12 characters. You are signed in straight away.

Then write a **recovery kit** and keep it offline (see [Backups](#backups-recovery-and-your-data)):

```bash
uv run munshi recovery-kit --out /path/on/a/usb/drive/munshi-recovery.txt
```

> The server listens on your own machine only. To reach it from a phone you need a private network
> such as Tailscale; see [Phone apps](#phone-apps-android-and-iphone).

### Windows: run it in the background

`scripts\windows\install.ps1` does the whole setup for the current user, without administrator
rights, and is safe to re-run (it never touches your data):

1. installs backend dependencies and applies database migrations (and shows the setup code),
2. offers to write a recovery kit to a USB drive,
3. builds the web app,
4. registers a per-user Task Scheduler task that starts Munshi hidden at logon and relaunches it
   within five minutes if it ever stops,
5. starts it and waits for it to answer at <http://127.0.0.1:8787>.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1
```

| Script | What it does |
|---|---|
| `Munshi.bat` | The everyday entry point: set up if needed, start in the background, open the browser. |
| `scripts\windows\install.ps1` | Install or update, as above. |
| `scripts\windows\start.ps1` | Run the server in a console and show its log, without the background task. |
| `scripts\windows\status.ps1` | Show the task state, whether the server is up, and why it last failed to start. |
| `scripts\windows\uninstall.ps1` | Remove the background task. Your data and database key are not touched. |
| `scripts\windows\check.ps1` | Run every quality gate (lint, types, tests, build). |
| `scripts\windows\build-android.ps1` | Build the signed Android app and place it where Settings offers it. |

### Linux and macOS: run it in the background

There is no installer yet. Run `uv run munshi serve` from `backend/` under a `systemd --user` service
(Linux) or a `launchd` agent (macOS). `munshi serve` already retries with backoff if it fails to
start, for example when the port is busy right after logon.

A minimal `systemd` user unit (`~/.config/systemd/user/munshi.service`):

```ini
[Unit]
Description=Munshi

[Service]
WorkingDirectory=%h/munshi/backend
ExecStart=%h/.local/bin/uv run munshi serve
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
systemctl --user enable --now munshi
```

### Updating

Pull the new code, then repeat the backend and frontend steps (`uv sync`, `npm ci`, `npm run build`)
and restart. On Windows just re-run `install.ps1`. Database migrations are applied on start, and an
encrypted snapshot is taken first whenever a migration or a re-read is about to change the database.

### Where your data goes

By default in your per-user data folder: `%LOCALAPPDATA%\munshi` on Windows, `~/.local/share/munshi` on
Linux, `~/Library/Application Support/munshi` on macOS. Change it with `MUNSHI_DATA_DIR`.

| In the data folder | What |
|---|---|
| `munshi.db` | The encrypted database. |
| `backups/` | Daily encrypted copies (kept 14 days) and pre-change snapshots. |
| `sources/` | Your own bank source files. |
| `imports/` | A convenient place to drop saved emails. |
| `logs/` | Server logs. |
| `last-start-error.txt` | Why the server last failed to start, if it did. |

The database key is **not** in this folder. It is in your operating system's credential store.

---

## Getting your transactions in

| Way in | What to do |
|---|---|
| **Gmail** | Sources & sync page → add your bank's alert address, then connect Gmail read-only. Setup takes about ten minutes and is done once: [docs/gmail-setup.md](docs/gmail-setup.md). Munshi only asks Gmail for mail from the addresses you added (and of your own source files), and asks for nothing when there are none. It checks every three hours by default. |
| **Saved emails** | `munshi import-emails <file or folder>` accepts `.eml` files or JSON lines `{id, sender, subject, date, body}` from any mail client. A mail is counted only if a trusted server (Gmail) recorded that its sender is genuine; others are stored but not counted. For files you saved from your own mailbox elsewhere, add `--trust-unverified`. Importing the same message twice is harmless. Add `--delete-source` to remove the plaintext files afterwards. |
| **Statements** | Drop a PDF or CSV onto the Statements page. Scanned statements (pictures of pages) can't be read. |
| **Android SMS** | The app in [`android/`](android/) forwards bank SMS to your own server. |
| **iPhone SMS** | A Shortcuts automation does the same: [docs/iphone-shortcut.md](docs/iphone-shortcut.md). |
| **By hand** | *Add transaction* on the Transactions page: cash spent, or something someone else paid for you. |

Mail from a sender you haven't added is skipped, never guessed at. Mail from a
known sender that can't be parsed is kept and listed under **Emails not understood**, so nothing is
dropped silently.

---

## Adding a bank

No bank is built in. Under **Sources & sync → Your bank's alert emails**, enter the bank's name and
the address its alerts come from (or `@yourbank.com` for every address there). A general reader takes
the amount, date, payee, reference and balance from common alert wording, in rupees. Munshi also
reads bank SMS in common wording and PDF or CSV statements with a header row.

Add your bank here even if you only use texts or statements. The name you give is how Munshi knows
that its texts, emails and statements are the same bank, so a payment isn't counted twice. A text is
taken for a bank's if its sender code has `BK` or `BANK` in it, or the message says "bank" or shows a
masked account number.

If the general reader misses something, or your bank writes in another currency, describe its alerts
in a source file:

```bash
munshi sources new mybank      # writes a template into your sources folder
# paste a sample alert in (with invented names and numbers), adjust the pattern, then:
munshi sources check           # runs the tests embedded in your file
munshi sources list            # shows everything installed and where files live
```

A source is a TOML file: which senders to read, and one regular expression per kind of alert, with
named groups saying what each piece means.

```toml
[source]
id = "mybank"
name = "My Bank"
institution = "mybank"
version = 1

[email]
senders = ["alerts@mybank.example"]

[[email.template]]
name = "debit"
match = '''Rs\.? ?(?P<amount>[\d,]+(?:\.\d\d)?) debited from account XX(?P<account>\d{4}) on (?P<date>\d\d-\d\d-\d{4}) to (?P<counterparty>.+?)\. Ref (?P<reference>\w+)'''
direction = "debit"
rail = "upi"
date_format = "%d-%m-%Y"

[[email.test]]
subject = "Debit alert"
body = "Rs. 250.00 debited from account XX1234 on 15-01-2026 to ZOMATO. Ref 123456789012"
expect = { direction = "debit", amount = "250.00", counterparty = "ZOMATO", reference = "123456789012" }
```

Restart the server, or press **Reload sources**, and every message you already stored is read again
with the new rules. [docs/adding-a-source.md](docs/adding-a-source.md) covers the full format, the
Python route for awkward banks, CSV column hints, installable packages, and how to contribute a source
back.

---

## Backups, recovery and your data

The encryption key lives in your operating system's credential store, so **a reinstalled system
cannot open your data or your backups without it.** Write a recovery kit once.

| Task | Command |
|---|---|
| Write the key to a file for safekeeping (USB drive, password manager or paper) | `munshi recovery-kit --out <path>` |
| Put a key from a kit back into the credential store (it is checked against the database first) | `munshi restore-key` |
| Encrypted full copy of the database to another drive | `munshi backup --out <folder>` |
| Compact encrypted backup, then a test restore to prove it works | `munshi backup-lean --out <folder>` |
| Test-restore a compact backup into a throwaway database | `munshi verify-backup <file>` |
| Restore a compact backup into a new, empty data folder | `munshi restore-backup <file> --into <folder>` |
| Permanently remove everything before a date (dry run unless `--yes`; verified backup first) | `munshi delete-before YYYY-MM-DD [--yes]` |
| Forgotten password | `munshi reset-password` (signs every session out and unlinks phones) |

- A **daily** encrypted copy is kept for 14 days (`MUNSHI_BACKUP_RETENTION_DAYS`).
- Before a migration or a statement re-read changes the database, a snapshot is taken automatically.
- Compact backups keep only what can't be rebuilt (your answers, rules, people, accounts, holdings,
  linked phones, change history, and each stored message once), and are restore-tested.
- Exports (CSV, JSON, CA pack) and saved `.eml` files are plain text. Keep them somewhere you trust,
  and delete them when you are done.

---

## Security and privacy

- **Encrypted at rest.** SQLCipher database; key held by the OS credential store, never in a file next
  to the data.
- **Local only.** The web app binds to `127.0.0.1` and refuses anything else unless you explicitly set
  `MUNSHI_ALLOW_NON_LOOPBACK=true`. Requests are checked against an allow-list of host names and origins.
- **Sign-in.** Argon2 password hashes, a one-time setup code that is only visible on the machine, idle
  (30 min) and absolute (12 h) session expiry, and a growing delay on repeated failures instead of a
  lockout that could lock you out.
- **Hardened responses.** Strict content security policy (no inline scripts, same-origin only), CSRF
  tokens on every change.
- **Read-only Gmail.** OAuth `gmail.readonly`; mail is stored only inside the encrypted database. Mail
  whose sender fails DMARC is stored but not counted.
- **SMS one-time passwords** are dropped on the phone and again on the server before storage.
- **Audit log** of every change.
- **No telemetry.**

[SECURITY.md](SECURITY.md) lists exactly what this does and does **not** protect against (malware, someone
using your unlocked session, plugins you install, losing the key) and how to report a problem privately.

---

## Optional: AI assistant and MCP server

Both are **off** unless you set them up. Both are read-only.

### In-app assistant

Settings → AI assistant. Ask things like "what changed compared with last month?" or "who owes me
money?". The model decides which read-only lookups it needs; you see which ones were used under every
answer and how many characters were sent.

- Providers: Anthropic, OpenAI, or any OpenAI-compatible server (Ollama, LM Studio, OpenRouter, a company
  gateway). Point it at `http://localhost:11434/v1` to keep everything on your computer.
- Names from your People list, UPI ids and long account/reference numbers are replaced before sending
  ("Person 1", "[upi id]") and translated back in the reply.
- The API key lives in the credential store, never in a settings file.
- The assistant's database connection is read-only, enforced by SQLite.
- Every question is recorded in the audit log (provider, model, lookups, size), but not its text.
- Remove it entirely with `MUNSHI_ASSISTANT_ALLOWED=false`.

Details: [docs/assistant.md](docs/assistant.md).

### MCP server

`munshi mcp` speaks the Model Context Protocol over stdio. Tools (all read-only): `munshi_reference`,
`munshi_overview`, `munshi_spending`, `munshi_salary_cycle`, `munshi_monthly`,
`munshi_search_transactions`, `munshi_transaction_detail`, `munshi_family`, `munshi_loans`,
`munshi_assets`, `munshi_review_queue`, `munshi_flags` and `munshi_statements`.

```json
{
  "mcpServers": {
    "munshi": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/munshi/backend", "munshi", "mcp"]
    }
  }
}
```

Whatever a tool returns becomes part of your conversation with that assistant, which usually means it
leaves your computer. If that matters to you, don't turn it on.

---

## Phone apps (Android and iPhone)

SMS is the fastest way to get an alert, and works for any bank. Both apps send messages to **your own**
Munshi over a private connection such as [Tailscale](https://tailscale.com) (HTTPS only).

1. Install Tailscale on the computer running Munshi and on your phone, signed in to the same account.
2. Expose Munshi on your private network (for example with `tailscale serve`), and tell Munshi the host
   name it will be reached by: `MUNSHI_REMOTE_HOSTS=my-pc.tailXXXX.ts.net`. The server still binds to
   loopback.
3. Settings → Phone app shows the server address.

**Android.** A small app with no third-party libraries that reads bank SMS (including those already on
the phone), and forwards them. Link it by typing a one-time code from Settings → Phone app. It keeps the
link token and any waiting messages encrypted with a key held in the Android Keystore, filters out OTPs
on the phone, catches up hourly, and resumes after a reboot. Build it with:

```bash
cd android
gradle assembleDebug
```

You need JDK 17 and the Android SDK (minSdk 26). For a signed release build, see
`scripts/windows/build-android.ps1`. The Android app has seen less testing than the rest of the
project.

**iPhone.** iOS doesn't let any app read SMS, so a Shortcuts automation forwards each bank message
instead. It takes about ten minutes to build once: [docs/iphone-shortcut.md](docs/iphone-shortcut.md).
The key you create in Settings can only send messages in; it can't read anything.

---

## Command-line reference

All commands run as `uv run munshi <command>` from `backend/`.

| Command | Purpose |
|---|---|
| `init` | Create the encrypted database, migrate it, print a one-time setup code. |
| `start` | Start the app in the background if it is not running, then open the browser. Prints the setup code on a first run. `--no-browser` skips the browser. |
| `serve` | Run the web app and background jobs in this console (retries with backoff on a failed start). |
| `migrate` | Apply pending database migrations. |
| `import-emails <path>` | Import `.eml` / `.jsonl` files or a folder of them. `--trust-unverified` counts mail whose sender can't be checked (only for files you saved yourself). `--delete-source` removes the plaintext afterwards. |
| `import-status` | Print where the next incremental email import should start (JSON, for scheduled tasks). |
| `sources new/list/check/test` | Scaffold, list, run the embedded tests of, and try out bank sources. |
| `recovery-kit --out <path>` | Write the database key to a file. |
| `restore-key` | Put a recovery-kit key back into the credential store. |
| `backup --out <folder>` | Encrypted copy of the database. |
| `backup-lean --out <folder>` | Compact encrypted backup, then a restore drill. |
| `verify-backup <file>` | Restore drill for a compact backup. |
| `restore-backup <file> --into <folder>` | Restore a compact backup into a new data folder. |
| `delete-before <YYYY-MM-DD> [--yes]` | Permanently remove history before a date. |
| `reset-password` | Set a new login password from the console. |
| `mcp` | Run the read-only MCP server over stdio. |
| `--version` | Print the version. |

---

## Configuration

Environment variables, or a `settings.env` file in the data folder (or in the per-user config folder).
The environment wins.

| Variable | Default | Meaning |
|---|---|---|
| `MUNSHI_DATA_DIR` | per-user data folder | Where everything is stored. |
| `MUNSHI_PORT` | `8787` | Port (1024–65535). |
| `MUNSHI_HOST` | `127.0.0.1` | Anything other than loopback also needs `MUNSHI_ALLOW_NON_LOOPBACK=true`. |
| `MUNSHI_ALLOW_NON_LOOPBACK` | `false` | Allow binding to a non-loopback address. Exposes your financial data to the network. |
| `MUNSHI_REMOTE_HOSTS` | empty | Extra host names that reach you through a private HTTPS proxy on this computer (for phone access). |
| `MUNSHI_SOURCES_DIR` | `<data dir>/sources` | Your own source files. |
| `MUNSHI_SYNC_INTERVAL_HOURS` | `3` | How often Gmail is checked. |
| `MUNSHI_SESSION_IDLE_MINUTES` | `30` | Idle timeout. |
| `MUNSHI_SESSION_ABSOLUTE_HOURS` | `12` | Maximum session length. |
| `MUNSHI_REVIEW_THRESHOLD_RUPEES` | `5000` | Rupee transfers to or from people at or above this are asked about. For other currencies set the amount in Settings → Currencies. |
| `MUNSHI_SALARY_MIN_RUPEES` | `10000` | A rupee company credit at or above this counts as salary. Other currencies: Settings → Currencies. |
| `MUNSHI_BACKUP_RETENTION_DAYS` | `14` | How long daily backups are kept. |
| `MUNSHI_CREDENTIAL_SERVICE` | `Munshi` | Name used in the OS credential store. |
| `MUNSHI_ASSISTANT_ALLOWED` | `true` | `false` removes the optional AI assistant entirely. |
| `MUNSHI_GOOGLE_CLIENT_SECRET` | `<config dir>/google_client_secret.json` | The Gmail OAuth client file. |
| `MUNSHI_FRONTEND_DIST` | `frontend/dist` | Built web app to serve. |

---

## How it works

```
 sources            ingest                    ledger                 out
 ───────            ──────                    ──────                 ───
 Gmail ─┐
 .eml ──┼─► artifacts ─► parse (sources) ─► observations ─► pipeline ─► transactions ─► API ─► web UI
 SMS ───┤   (raw, kept)   one source per       (what the     match,      (what you      MCP
 PDF/CSV┘                 sender / header       bank said)    classify    see)
```

- **Artifacts** are every email, SMS and statement, stored as received. The ledger can always be thrown
  away and rebuilt.
- **Sources** know how to read one bank's mail, SMS or statements. None ships with the app. They are
  collected from installed packages (entry-point group `munshi.sources`) and your own folder (later
  wins); mail from an address you added that no source claims goes to the general alert reader.
- **Observations** record what a bank said (amount in minor units, a currency, direction, time, rail, reference,
  counterparty) and are never edited.
- **The pipeline** matches observations that describe the same payment, then classifies them with rules.
  Whatever the rules can't decide goes to the review inbox.
- **Decisions** are what you choose (category, person, note, "not a real transaction"). They are stored
  against the transaction, not the parse, so reparsing never loses them.
- **Reparse.** The registry has a fingerprint. When it changes, the next start (or **Reload sources**)
  re-reads every stored artifact and rebuilds, after taking a snapshot.

Money is stored as **integer minor units** (paise, cents, yen…) with a currency code, never floats. More in [docs/architecture.md](docs/architecture.md).

---

## Project layout and tech stack

```
backend/    Python: API, parsers, ledger, sources, CLI, MCP server (src/munshi)
frontend/   React + Vite web app
android/    SMS forwarder
docs/       setup guides, format notes, screenshots
scripts/    Windows install/start/status helpers
```

| Part | Built with |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, Alembic, SQLCipher (`sqlcipher3-wheels`), pydantic, Argon2, `keyring`, `pdfminer.six`, the Google API client (read-only Gmail), the MCP SDK |
| Web app | React 19, TypeScript, Vite, `lucide-react`, bundled fonts (no remote fonts) |
| Android | Plain Java, Gradle, no third-party libraries |
| Quality | `ruff`, `mypy --strict`, `pytest` + `hypothesis`, `vitest`, Android lint and unit tests, GitHub Actions on Linux and Windows |

| Doc | What |
|---|---|
| [docs/architecture.md](docs/architecture.md) | How the pieces fit, review vs flags, the look. |
| [docs/adding-a-source.md](docs/adding-a-source.md) | The bank source format in full. |
| [docs/gmail-setup.md](docs/gmail-setup.md) | Connecting Gmail, step by step. |
| [docs/iphone-shortcut.md](docs/iphone-shortcut.md) | Building the iPhone SMS shortcut. |
| [docs/assistant.md](docs/assistant.md) | What the AI assistant sends and where. |

---

## Development

```bash
cd backend
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy

cd ../frontend
npm ci
npm run typecheck && npm test
npm run build
```

On Windows, `scripts\windows\check.ps1` runs all of the above. For frontend work, `npm run dev` starts
Vite; run `munshi serve` alongside it.

Ground rules (details in [CONTRIBUTING.md](CONTRIBUTING.md)):

- **Money is integer minor units plus a currency code.** No floats anywhere near an amount.
- **Raw mail and statements are kept**, and parsers must be repeatable. Your decisions belong to the
  transaction, not the parse.
- **No real data in the repository**, including tests, fixtures and screenshots. Use invented names and
  numbers.
- **Nothing phones home.** Keep the server bound to loopback by default.

---

## Known limits

- **Single user, single machine.** There is no multi-user model and no cloud sync.
- A bank whose alerts repeat each other can say so in a Python source (`AlertQuirks`); a TOML
  source can't yet. Without it, a new bank still gets matching by reference, amount and time.
- Scanned (image-only) statements can't be read.
- No installer yet for Linux and macOS background running; see [Installation](#installation).
- The Android app has seen less testing than the rest of the project.
- Munshi covers bank accounts in the currencies you add, and the holdings you type in. It never converts between currencies and does not fetch live prices or exchange rates, so there is no combined total across currencies.
- Some built-in wording and the bank readers are India-specific (UPI, IMPS, IFSC, IST).

---

## Contributing, security reports, licence

Contributions are welcome, and **a new bank is the easiest first one**: [CONTRIBUTING.md](CONTRIBUTING.md).

Found a vulnerability? Please don't open a public issue. Use the repository's private vulnerability
reporting. See [SECURITY.md](SECURITY.md).

**Not financial advice.** Munshi describes your own transactions. It does not give investment or tax
advice, and the numbers are only as good as the alerts and statements behind them. The CA pack is a
working file, not a tax computation. Check anything important against your bank.

Licensed under the MIT licence. See [LICENSE](LICENSE).
