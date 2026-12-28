# Connecting Gmail (read-only)

Munshi can fetch bank alert emails from Gmail itself, every few hours, with a
**read-only** permission: it can read mail from the bank senders it asks for, and nothing else.
It cannot send, change or delete mail. The emails stay on this computer, inside the encrypted
database.

Google requires each app to have its own "OAuth client". You create one once (about 10 minutes),
download it as a file, and the app uses it to ask Google for permission. You need only the
Google account that receives your bank alerts.

## 1. Create a Google Cloud project

Open <https://console.cloud.google.com/projectcreate>, name it `Munshi`, click **Create**.

You should see: a notification "Create Project: Munshi" and the project name in the top
bar. If the top bar shows another project, pick Munshi from the list there.

## 2. Turn on the Gmail API

Open <https://console.cloud.google.com/apis/library/gmail.googleapis.com> and click **Enable**.

You should see: a page titled "Gmail API" with a **Manage** button (the Enable button is gone).

## 3. Set up the consent screen

Open <https://console.cloud.google.com/auth/overview> and click **Get started**:

- App name: `Munshi`; support email: your own address.
- Audience: **External**.
- Contact email: your own address. Accept the policy and click **Create**.

You should see: the "Google Auth Platform" overview with Branding, Audience, Clients and Data
access on the left.

## 4. Allow reading mail

In **Data access**, click **Add or remove scopes**, filter for
`https://www.googleapis.com/auth/gmail.readonly`, tick it, click **Update**, then **Save**.

You should see: the scope listed under "Your restricted scopes".

## 5. Publish the app

In **Audience**, click **Publish app** and confirm.

You should see: "Publishing status: **In production**". While it says "Testing", Google signs the
app out every 7 days and syncing stops.

Google may say the app needs verification. You don't need it: you are the only user. On the
sign-in page you will see "Google hasn't verified this app"; click **Advanced** →
**Go to Munshi (unsafe)**. "Unsafe" only means Google hasn't reviewed it.

## 6. Create the client and download it

In **Clients**, click **Create client**:

- Application type: **Desktop app**; name: `Munshi`. Click **Create**.
- In the dialog, click **Download JSON**. The file (`client_secret_….json`) lands in Downloads.

Back in Munshi → **Sources & sync**, click **I've downloaded it — pick it up**. The app
moves the file into its own folder and deletes it from Downloads (it is a secret of sorts).
Then click **Connect Gmail**, sign in with the account that receives the alerts, and allow
read-only access. The first sync starts right away.

## Common errors

**"That file isn't a Desktop-app OAuth client"** — the client was created with another
application type (usually "Web application"). Delete it in **Clients**, create a new one with
type **Desktop app**, and download that JSON.

**"Access blocked: Munshi has not completed the Google verification process"** or
**"Error 403: access_denied"** — the app is still in *Testing* and your account is not a test
user. Do step 5 (Publish app). If you prefer to keep it in Testing, add your address under
**Audience → Test users**, and reconnect every 7 days.

**"Google sign-in timed out; try again."** — the consent page was closed or left for 5 minutes.
Click **Connect Gmail** again.

## Not using Gmail

Any mail client can save a message as an `.eml` file. Put the alert emails in a folder and run
`munshi import-emails <folder>`. It reads `.eml` files (and `.jsonl`), skips anything it has
already seen, and rebuilds the ledger. This is the way in for Outlook, Yahoo, Fastmail or a
self-hosted mailbox.

Anyone can write any From address, so only mail that Gmail marked as passing its sender check
(DMARC) is counted. Mail from another provider carries no such mark that Munshi can rely on: it is
stored but not counted until you run the import with `--trust-unverified`. Use that only for files
you saved from your own mailbox. Even then, mail whose header does not show the check passing is not counted.
