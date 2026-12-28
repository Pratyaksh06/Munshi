# Adding a source

A *source* is whatever turns something your bank sends you into transactions: an alert email, an
alert SMS, or a statement. Munshi ships no reader for any particular bank. Add your bank's alert
address under **Sources & sync → Your bank's alert emails** and a general reader takes the amount,
date, payee, reference and balance from common wording (rupees only); there is also a general SMS
reader that copes with most Indian banks, and a general PDF/CSV statement reader that finds columns
by their header names. If those miss something or read it badly, you add a source. You don't have to
touch Munshi's code to do it.

There are three ways, from least to most work:

1. **A TOML file.** Enough for most banks. No programming; one regular expression per kind of alert.
2. **A Python file.** For a bank whose alerts a regex can't handle.
3. **A Python package** that other people can `pip install`.

All three end up in the same registry, and all three show up under **Sources & sync** in the app.

## The quick path

```
munshi sources new mybank
```

That writes `mybank.toml` into your sources folder (`munshi sources list` prints where it is:
`<data dir>/sources`, or whatever `MUNSHI_SOURCES_DIR` says). Open it, and:

1. Paste a real alert from your bank into `[[email.test]]` (change the names and numbers first,
   see [Sample data](#sample-data)).
2. Rewrite `match` until the test passes: `munshi sources check`.
3. Put the sender address in `senders`.
4. Restart `munshi serve`, or press **Reload sources** on the Sources page.

Reloading re-reads every message you already stored, so alerts that were sitting in "Emails not
understood" turn into transactions straight away. You don't have to fetch anything again.

To try a pattern on a message without writing a test first:

```
munshi sources test mybank.toml --email alert.txt --subject "Debit alert"
munshi sources test mybank.toml --sms "Rs.250 spent on card XX1234 at ZOMATO"
```

It prints what it understood, or why it didn't.

## A TOML source

```toml
[source]
id = "mybank"              # lowercase letters, digits, - and _
name = "My Bank"           # shown in the app
institution = "mybank"     # accounts are grouped by this; usually the same as id
version = 1                # raise it when you change a pattern, so stored mail is read again
timezone = "Asia/Kolkata"  # for dates and times in the alerts (default)

[email]
senders = ["alerts@mybank.example"]    # or "@mybank.example" for every address on a domain
ignore_subjects = ["otp", "statement"] # known non-transactions; regular expressions

[[email.template]]
name = "debit"
subject = "^Debit alert"   # optional: only try this template when the subject matches
match = '''Rs\.? ?(?P<amount>[\d,]+(?:\.\d\d)?) debited from account XX(?P<account>\d{4}) on (?P<date>\d\d-\d\d-\d{4}) to (?P<counterparty>.+?)\. Ref (?P<reference>\w+)'''
direction = "debit"
rail = "upi"
date_format = "%d-%m-%Y"

[[email.test]]
subject = "Debit alert"
body = "Rs. 250.00 debited from account XX1234 on 15-01-2026 to ZOMATO. Ref 123456789012"
expect = { direction = "debit", amount = "250.00", counterparty = "ZOMATO", reference = "123456789012" }
```

### Write patterns in single-quoted strings

TOML has two kinds of string. In `"..."` and `"""..."""` a backslash starts an escape, so `\d`
is an error. In `'...'` and `'''...'''` nothing is escaped. Always use the single-quoted kind for
patterns. This is the most common way to get "not valid TOML".

### What the pattern sees

Before matching, Munshi flattens the message: line breaks and runs of spaces become one space,
smart quotes become plain ones, and `*` becomes a space (so `A/c XX*1234` and `A/c XX 1234`
look the same to you). Matching ignores case. A pattern only needs to match *somewhere* in the
message, so you can skip the greeting and the footer.

### Named groups

The names in `(?P<name>...)` tell Munshi what each piece is. Only `amount` is required.

| Group | What it is |
|---|---|
| `amount` | The transaction amount. Commas are fine (`1,23,456.50`). |
| `date` | The date, parsed with `date_format`. Without it, the time the mail arrived is used. |
| `time` | Time of day, parsed with `time_format` (default tries `%H:%M:%S` then `%H:%M`). |
| `account` | The account number or its last digits. Only the last four digits are kept. |
| `card` | Card number or last digits (last four kept). |
| `reference` | UPI reference, UTR, RRN or similar. **Fill this in if the alert has one**: it is how an alert is matched to the same payment in a statement, and how duplicates are caught. |
| `counterparty` | The shop or person on the other side. |
| `vpa` | Their UPI ID, if given. |
| `ifsc` | Their IFSC, if given. |
| `balance` | Balance after the transaction. For a balance-only mail (see `kind`), the balance itself. |
| `dir` | Words that say debit or credit, used when `direction = "auto"`. |

### Template fields

| Field | Meaning |
|---|---|
| `name` | Lowercase name. Stored as `<source id>.<name>`, e.g. `mybank.debit`. |
| `subject` | Optional regular expression the subject must match. |
| `match` | The pattern. Required. |
| `direction` | `debit`, `credit`, or `auto` (then the pattern needs a `dir` group; words like *debited*, *sent*, *paid* mean debit, *credited*, *received*, *refund* mean credit). |
| `rail` | `upi`, `imps`, `neft`, `rtgs`, `card`, `atm`, `nach`, `cheque`, `deposit`, `billpay`, `ft`, `internal` or `unknown`. Used for matching and for the Spending page. |
| `date_format` | A `strptime` format, or a list of them. Default `%d-%m-%Y`. |
| `time_format` | Same, for `time`. |
| `status` | `success` (default) or `failed`. A failed template is stored but not counted. |
| `kind` | `transaction` (default), `balance` (a balance-only mail; needs `balance` and `account` groups), or `ignored` (matches mail you want to skip silently). |
| `counterparty` | A fixed name to use instead of a group, e.g. `"Mobile recharge"`. |
| `currency` | The ISO 4217 code of the amounts in this message, e.g. `"USD"`. Default `INR`. |

Templates are tried in order and the first one that matches wins, so put the specific ones first.

If no template matches, mail whose subject fits `ignore_subjects` is marked *ignored*, and
anything else is *unparsed*. Unparsed mail is kept and shown on the Sources page, never dropped.

### SMS

```toml
[sms]
headers = ["MYBANK"]      # the sender code, without the operator prefix: VM-MYBANK-S → MYBANK

[[sms.template]]
name = "card"
match = '''Spent INR (?P<amount>[\d,.]+) at (?P<counterparty>.+?) card (?P<card>\d{4}) Ref (?P<reference>\w+)'''
direction = "debit"
rail = "card"
```

Listing the header already helps: Munshi's generic SMS reader then recognises the bank. Add
templates only for messages the generic reader gets wrong. If no SMS template matches, the
generic reader still gets a go. One-time passwords are dropped before anything is stored, whatever
the templates say.

### CSV and PDF statements

The generic statement reader finds columns by their header words (date, narration, withdrawal,
deposit, amount, balance, and so on) and the account details from the lines around the table. If
your bank's export confuses it, teach it:

```toml
[csv]
bank_names = ["my bank ltd"]    # words that appear in the file and identify the bank
ifsc_prefixes = ["MYBK"]        # first four letters of its IFSC codes
date_formats = ["%m/%d/%Y"]     # tried first, but only for this bank's files

[csv.columns]                   # extra header names, per column role
date = ["posted on"]
desc = ["memo"]
debit = ["money out"]
credit = ["money in"]
# roles: date, desc, ref, debit, credit, amount, balance, drcr
```

For a bank whose statements need real code (a PDF layout the generic reader can't follow), write a
Python `StatementSource`, below.

### Sample data

Tests are written into the file, so keep them free of anything real. Change names, account
numbers, references and amounts before you paste an alert in. A spec that is sent in for the
repository is checked for this by hand.

`expect` can check: `kind`, `direction`, `amount` (as `"250.00"`), `rail`, `status`, `reference`,
`counterparty`, `vpa`, `account`, `card`, `date` (`"2026-01-15"`), `balance`, `template`.

## A Python source

For when one regex per alert isn't enough. Put a `.py` file in your sources folder:

```python
from munshi.domain.parsed import ParsedTxn, ParseResult
from munshi.sources import EmailSource, register


@register
class MyBank(EmailSource):
    id = "mybank"
    name = "My Bank"
    institution = "mybank"
    senders = ("alerts@mybank.example",)   # "@mybank.example" takes the whole domain
    parser_version = 1                      # raise it after changing the parser

    def parse(self, msg):                   # msg: sender, subject, body (plain text), received_at
        if "debited" not in msg.body:
            return ParseResult("ignored", detail="not a debit")
        ...
        return ParseResult(
            "transaction",
            template="mybank.debit",
            txn=ParsedTxn(
                template="mybank.debit",
                institution=self.institution,
                direction="debit",
                amount_minor=25000,         # minor units (paise, cents), never a float
                currency="INR",             # the ISO code; defaults to INR
                occurred_at=msg.received_at,
                time_known=False,
                status="success",
                rail="upi",
                reference="123456789012",
                counterparty_name="ZOMATO",
            ),
        )
```

`ParseResult.kind` is `transaction`, `balance`, `ignored` or `unparsed`. Return `unparsed`, with a
`detail`, when a message looks like yours but you can't read it: it is kept and shown to the
user. Don't raise for odd input; if you do, the message is recorded as an error and the rest
carry on.

The other base classes are `SmsSource` (`headers`, and `parse(sender, body, received_at)`,
returning `None` to hand over to the generic reader) and `StatementSource` (`detects_pdf`,
`parse_pdf`, `detects_csv`, `parse_csv`). Plugins that import `munshi.ingest.parsed` keep working;
the types now live in `munshi.domain.parsed`.

### When a bank's alerts repeat each other

Some banks send a second mail for the same payment (a generic "transaction successful" on top of
the real alert) or send an auto-debit advice twice. Say so on the source with `quirks`, so the
ledger counts the payment once and asks when it can't tell:

```python
from munshi.sources import AlertQuirks, Confirmation

class MyBank(EmailSource):
    quirks = AlertQuirks(
        # identical alerts of this template: one debit announced twice, or two real debits?
        ambiguous_repeats=frozenset({"mybank.autodebit"}),
        # this template only repeats another alert, if the amounts match within 5 minutes
        confirmations={"mybank.generic_ok": Confirmation(
            window_minutes=5, note="A second 'successful' mail for the same payment; counted once.")},
        # templates whose payee field may hold your own nickname for a relative ("Asha Mother")
        nickname_templates=frozenset({"mybank.upi_failed"}),
    )
```

Templates are the `template=` names your parser gives each alert. Without `quirks`, alerts are
matched by reference, amount and time like any other bank's.

Python files in your sources folder are run when Munshi starts. They are your code on your
machine, the same as anything else you install, so only put files there that you trust.

## A package

Publish a package with an entry point and `pip install` it next to Munshi:

```toml
[project.entry-points."munshi.sources"]
mybank = "munshi_mybank"      # a module that uses @register, or a source class
```

## How a source gets used

* **Email.** The Gmail connection asks Gmail only for mail from the `senders` of the sources that are on, and asks for nothing when there are none.
  `munshi import-emails` takes `.eml` files or JSON lines and keeps mail from those senders (add
  `--trust-unverified` for test or saved files with no sender check from Gmail). Each
  stored email is handed to the source that lists its sender; if two do, the one loaded later wins,
  so a file in your folder overrides a built-in.
* **SMS.** The Android app (or the iPhone Shortcut) sends bank SMS to your server; the header decides
  which source reads it.
* **Statements.** Uploaded PDFs go to the first source whose `detects_pdf` says yes, then to the
  generic reader. CSVs go to a source's `detects_csv`, then the generic reader.
* **After a change.** Raise `version` (TOML) or `parser_version` (Python). On the next start, or
  on **Reload sources**, stored messages are read again. Your own answers (categories, notes,
  people) are kept: they belong to the transaction, not to the parse.

## When it doesn't work

* **Sources page says "no parser for this sender yet".** The sender in `senders` doesn't match the
  address on the mail. Look at the real `From:` header; some banks send from several addresses.
* **"subject matched but body did not".** The `match` pattern doesn't fit. Run
  `munshi sources test` on the exact text; remember `*` turned into a space.
* **Amounts off by a hundred.** The `amount` group must hold the whole figure, including the
  decimals; `Rs.250` is 250 rupees (or 250 dollars, euros… in whatever the template
  `currency` is).
* **Wrong day.** The alert's date is in another format or zone than you set. Check `date_format` and
  `timezone`.
* **Not valid TOML.** Check you used `'''...'''` for patterns.
