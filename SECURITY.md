# Security

## What Munshi is built to protect

Munshi holds your bank transactions, so it is built for one user on one machine.

- The database is encrypted with SQLCipher. The key is kept in the operating system's credential
  store, not in a file next to the data.
- The server listens on `127.0.0.1` only. It refuses to start on another address unless
  `MUNSHI_ALLOW_NON_LOOPBACK=true` is set.
- Login uses Argon2 password hashes and expiring sessions. The first password can only be set with
  a one-time code printed on the machine by `munshi init`.
- Responses carry a strict content security policy (no inline scripts, same-origin only).
- Gmail access is read-only and the mail is stored only inside the encrypted database.
- SMS one-time passwords are dropped before storage.
- The MCP server is read-only.
- Every change is recorded in the audit log, which is kept. Only records of failed sign-ins are
  deleted, after a year, so a slow password-guessing campaign stays visible for that long.

## What it does not protect against

- Someone who is logged in to your computer as you, or who has your unlocked session.
- Malware on your computer.
- Plugins you install. A `.py` source file or a package with the `munshi.sources` entry point runs
  with your permissions, like any other code. Only install ones you trust. TOML sources are data
  and cannot run code.
- Your phone being reachable by anyone who has the device key you created for it.
- Losing the database key: without the recovery kit, a reinstalled system cannot open the data or
  its backups. Write one: `munshi recovery-kit --out <path on a removable drive>`.
- Exports (CSV, JSON, CA pack) and `.eml` files you save: they are plain text. Back up the database
  with `munshi backup`, which keeps the encryption.

## Reporting a vulnerability

Please don't open a public issue. Use the repository's private vulnerability reporting (the
Security tab on GitHub). Include steps to reproduce and what an attacker would gain. Expect an
acknowledgement within a week.
