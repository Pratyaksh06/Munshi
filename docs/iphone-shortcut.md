# iPhone: send bank SMS to Munshi with Shortcuts

iOS doesn't let any app read SMS. A Shortcuts automation can act on a message as it arrives, so
it forwards each bank SMS to Munshi on your PC. Needs iOS 17 or later.

**Why there's no file to import:** since iOS 15, iPhone only imports shortcut files that Apple
has signed, and signing needs a Mac. Automations (the "when a message arrives" part) can't be
imported at all. So it's built by hand once: one shortcut (about 3 minutes) plus a few small
automations.

## Before you start

1. Tailscale on the PC and the iPhone, same account, connected.
2. On the PC: Munshi → Settings → Phone app shows the server address (`https://….ts.net`).
3. On the PC: Settings → Phone app → **Create iPhone key**. Copy it; it's shown once. Send it to
   yourself in a way only you can read (e.g. AirDrop to your own iPhone or a note on your phone).
   Anyone with this key can send messages into your Munshi, but it can't read anything.

## 1. The shortcut "Send to Munshi"

Shortcuts → **+** → name it `Send to Munshi`. Add these actions in order:

(The automations pass it a Dictionary; it arrives as **Shortcut Input**.)

1. **Get Dictionary Value** → *Value* for key `body` in **Shortcut Input**.
2. **If** (Dictionary Value) **contains** `OTP` → add **Stop This Shortcut** inside → **End If**.
   (The server refuses OTPs too; this keeps them on the phone.)
3. **Get Dictionary Value** → *Value* for key `sender` in **Shortcut Input**.
4. **Current Date** → **Format Date**: Date Format **ISO 8601**, *Include ISO 8601 Time* on.
5. **Get Contents of URL**
   - URL: `https://<your-pc>.ts.net/api/sms`
   - Method: **POST**
   - Headers: `Authorization` = `Bearer <your iPhone key>`
   - Request Body: **JSON** → add field `messages`, type **Array** → add one item, type
     **Dictionary** with three Text fields:
     - `sender` = *Dictionary Value* from step 3
     - `body` = *Dictionary Value* from step 1
     - `received_at` = *Formatted Date* from step 4

Test it: run it from the editor with no input; it should stop quietly or return
`{"stored":0,...}`. A `401` means the key is wrong.

## 2. The automations (one per keyword)

Shortcuts → Automation → **+** → **Message**:

- **Sender:** leave as **Any Sender**.
- **Message Contains:** the keyword (see below).
- **Run Immediately** (iOS always shows a small notification when it runs).
- Actions:
  1. **Dictionary** with two Text fields: `sender` = *Shortcut Input → Sender*,
     `body` = *Shortcut Input → Content*.
  2. **Run Shortcut** → `Send to Munshi`, Input = *Dictionary*.

Make one automation for each keyword (Shortcuts matches plain text, one phrase per automation):

| Keyword | Catches |
|---|---|
| `debited` | most banks' debit alerts |
| `credited` | credit alerts, refunds, salary |
| `spent` | card purchases |
| `Sent Rs` | UPI payments |
| `Received Rs` | UPI money received |

## What happens to a message

Only messages with those words run the automation. Munshi then accepts a message only from a
bank's sender (letters, never a phone number), refuses OTPs, reads the amount, account and
reference, and merges it with the email or statement row of the same payment, so nothing counts
twice. Settings → Phone app lists "iPhone (Shortcuts)" with how many messages it sent; **Unlink**
revokes the key at once.

If the PC is off or Tailscale is disconnected, that message isn't delivered (Shortcuts doesn't
retry). Your bank's email alerts and the monthly statement still cover it.
