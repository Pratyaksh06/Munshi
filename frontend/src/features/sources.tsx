// The Sources page: your bank's alert addresses, Gmail and any source files you added.
import { useEffect, useState } from "react";
import { api } from "../api";
import { dateLabel, titleCase } from "../format";
import { Card, Skeleton, useLoad, useRefresh } from "../ui";

/** The addresses the user's bank sends alerts from: the only mail Gmail is ever asked for. */
export function SendersCard() {
  const { bump } = useRefresh();
  const list = useLoad(() => api.senders(), []);
  const [bank, setBank] = useState("");
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function change(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      list.reload();
      bump();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (await change(() => api.addSender({ bank: bank.trim(), address: address.trim() }))) {
      setBank("");
      setAddress("");
    }
  }
  const items = list.data?.items ?? [];
  return (
    <Card title="Your bank's alert emails" sub="Add the addresses your bank sends payment alerts from. Munshi fetches Gmail only from these.">
      {!list.data ? <Skeleton h={60} /> : (
        <>
          <ul className="people">
            {items.map((s) => (
              <li key={s.address}>
                <span className="txn-avatar t-own">{s.bank.charAt(0)}</span>
                <div>
                  <strong>{s.bank}</strong>
                  <p className="muted small">{s.address}</p>
                </div>
                <span className="row-actions">
                  <button className="btn ghost sm" disabled={busy} aria-label={`Remove ${s.address}`} onClick={() => void change(() => api.removeSender(s.address))}>Remove</button>
                </span>
              </li>
            ))}
          </ul>
          {!items.length && (
            <p className="muted small">No address added yet, so no alert email is fetched. SMS and PDF or CSV statements still work without one.</p>
          )}
          <form className="inline-form sender-form" onSubmit={(e) => void add(e)}>
            <input aria-label="Bank name" placeholder="Bank name" required maxLength={60} value={bank} onChange={(e) => setBank(e.target.value)} />
            <input aria-label="Alert email address" placeholder="alerts@yourbank.com" required minLength={3} maxLength={120} value={address} onChange={(e) => setAddress(e.target.value)} />
            <button className="btn primary sm" type="submit" disabled={busy}>{busy ? "Working…" : "Add"}</button>
          </form>
          {error && <p className="error small" role="alert">{error}</p>}
          <p className="muted small">Open an alert email from your bank and copy the address in its From line, or enter <code>@yourbank.com</code> for every address there. After adding one, press Sync now to fetch its older mail. Amounts are read in rupees. Removing an address stops fetching it; what was already read stays.</p>
        </>
      )}
    </Card>
  );
}

/** Extra readers the user put in the sources folder. */
function InstalledSources() {
  const { bump } = useRefresh();
  const list = useLoad(() => api.sourcePlugins(), []);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  async function reload() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.reloadSourcePlugins();
      setMsg(`Loaded ${r.sources} sources and re-read your stored messages (${r.transactions} transactions).`);
      list.reload();
      bump();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Failed");
    } finally {
      setBusy(false);
    }
  }
  const d = list.data;
  return (
    <Card title="Source files (optional)" sub="A file in your sources folder reads one bank's mail or statements more precisely than the general reader." action={
      <button className="btn ghost sm" disabled={busy} onClick={() => void reload()}>{busy ? "Reloading…" : "Reload sources"}</button>
    }>
      {!d ? <Skeleton h={80} /> : (
        <>
          {!d.sources.length ? <p className="muted small">None added. Most people need none.</p> : (
          <div className="table-wrap">
          <table className="table plain-cells">
            <thead><tr><th>Source</th><th>Reads</th><th>From</th><th>Where it came from</th></tr></thead>
            <tbody>
              {d.sources.map((s) => (
                <tr key={s.id}>
                  <th scope="row">{s.name}</th>
                  <td>{s.kinds.join(", ")}</td>
                  <td className="muted small">{[...s.senders, ...s.headers].join(", ") || "—"}</td>
                  <td className="muted small">{s.origin}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          )}
          {d.problems.map((p) => (
            <p key={p.where} className="error small" role="alert"><strong>{p.where}</strong>: {p.message}</p>
          ))}
          <p className="muted small">Your sources folder: <code>{d.folder}</code>. See <code>docs/adding-a-source.md</code>.</p>
          {msg && <p className="muted small">{msg}</p>}
        </>
      )}
    </Card>
  );
}

export function SourcesPage() {
  const { bump } = useRefresh();
  const s = useLoad(() => api.sources(), []);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    if (s.data?.gmail.connect_status === "waiting" || s.data?.gmail.syncing) {
      const id = setTimeout(s.reload, 3000);
      return () => clearTimeout(id);
    }
  }, [s.data, s]);
  if (!s.data) return <div className="content"><Skeleton h={300} /></div>;
  const g = s.data.gmail;
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null);
    try { await fn(); setMsg(ok); s.reload(); bump(); } catch (e) { setMsg(e instanceof Error ? e.message : "Failed"); }
  };
  return (
    <div className="content">
      <SendersCard />
      <InstalledSources />
      <Card title="Gmail (read-only)" sub={`Checks mail from your bank addresses above, every ${g.interval_hours} hours`}>
        <ol className="steps">
          <li className={g.client_secret_present ? "done" : "todo"}>
            <strong>Google login file</strong>
            {g.client_secret_present ? <p className="muted small">Found.</p> : (
              <>
                <p className="muted small">A file Google gives you that identifies this app. Create it once (about 10 minutes). The <a href={GMAIL_GUIDE} target="_blank" rel="noreferrer">step-by-step guide</a> shows what each screen should look like and fixes for the two common errors.</p>
                <ol className="howto small">
                  <li>Open <a href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noreferrer">Google Cloud → New project</a>, name it <code>Munshi</code>, Create.</li>
                  <li>Open <a href="https://console.cloud.google.com/apis/library/gmail.googleapis.com" target="_blank" rel="noreferrer">Gmail API</a> → <strong>Enable</strong>.</li>
                  <li>Open <a href="https://console.cloud.google.com/auth/overview" target="_blank" rel="noreferrer">Google Auth Platform</a> → <strong>Get started</strong>: app name Munshi, your email, Audience <strong>External</strong>.</li>
                  <li>In <strong>Data access</strong> add the scope <code>https://www.googleapis.com/auth/gmail.readonly</code> and save.</li>
                  <li>In <strong>Audience</strong> click <strong>Publish app</strong> (must say “In production”, or the login expires every 7 days).</li>
                  <li>In <strong>Clients → Create client</strong> choose <strong>Desktop app</strong> → Create → <strong>Download JSON</strong> (it lands in Downloads).</li>
                </ol>
                <button className="btn primary sm" onClick={() => void run(api.gmailClientFile, "Google login file saved.")}>I've downloaded it — pick it up</button>
                <p className="muted small">Or save it yourself as <code>{g.client_secret_path}</code>.</p>
              </>
            )}
          </li>
          <li className={g.connected ? "done" : "todo"}>
            <strong>Connect your Gmail</strong>
            <p className="muted small">{g.connected ? "Connected." : g.connect_status === "waiting" ? "A Google sign-in page opened in your browser. Finish it there…" : "Opens Google's consent page. The app can only read mail."}</p>
            {!g.connected && <button className="btn primary sm" disabled={!g.client_secret_present || g.connect_status === "waiting"} onClick={() => void run(api.gmailConnect, "Waiting for Google sign-in…")}>Connect Gmail</button>}
            {g.connect_error && <p className="error small">{g.connect_error}</p>}
          </li>
          <li className={g.last_success_at ? "done" : "todo"}>
            <strong>Sync</strong>
            <p className="muted small">{g.syncing ? "Syncing now…" : g.last_success_at ? `Last synced ${dateLabel(g.last_success_at, true)}. Next around ${g.next_due_at ? dateLabel(g.next_due_at, true) : "—"}.` : "Not synced yet."}</p>
            {g.connected && <button className="btn ghost sm" disabled={g.syncing} onClick={() => void run(api.gmailSync, "Sync started")}>Sync now</button>}
            {g.last_error && <p className="error small">{g.last_error}</p>}
          </li>
        </ol>
        {g.connected && <button className="link small" onClick={() => void run(api.gmailDisconnect, "Disconnected")}>Disconnect Gmail</button>}
        {msg && <p className="muted small">{msg}</p>}
      </Card>
      <div className="grid-2">
        <Card title="Emails processed">
          <dl className="facts">
            {Object.entries(s.data.artifacts).map(([k, v]) => <div className="fact" key={k}><dt>{titleCase(k)}</dt><dd>{v}</dd></div>)}
            <div className="fact"><dt>Coverage</dt><dd>{s.data.coverage.first_alert ? `${dateLabel(s.data.coverage.first_alert)} → ${dateLabel(s.data.coverage.last_alert!)}` : "—"}</dd></div>
          </dl>
          <button className="btn ghost sm" onClick={() => void run(api.reprocess, "Re-read all stored emails")}>Re-read stored emails</button>
        </Card>
        <Card title="Recent runs">
          <ul className="runs">
            {s.data.runs.map((r, i) => (
              <li key={i}><span className={`chip ${r.status === "ok" ? "t-income" : r.status === "error" ? "t-failed" : ""}`}>{r.status}</span>
                <span className="small">{r.job.replace("_", " ")} · {r.trigger}</span>
                <span className="muted small">{dateLabel(r.started_at, true)}</span>
                <span className="muted small">{Object.entries(r.stats).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(", ")}</span></li>
            ))}
            {!s.data.runs.length && <p className="muted">No runs yet.</p>}
          </ul>
        </Card>
      </div>
      {s.data.unparsed.length > 0 && (
        <Card title="Emails not understood" sub="Kept and listed here, never dropped">
          <ul className="runs">{s.data.unparsed.map((u, i) => <li key={i}><span className="small">{u.subject}</span><span className="muted small">{u.sender} · {u.detail}</span></li>)}</ul>
        </Card>
      )}
      {s.data.orphaned_decisions.length > 0 && (
        <Card title={`${s.data.orphaned_decisions.length} saved ${s.data.orphaned_decisions.length === 1 ? "answer no longer matches" : "answers no longer match"} a transaction`}
          sub="Your classification was kept, but the transaction it was for changed (e.g. its evidence was re-read or removed). Find the transaction and classify it again.">
          <ul className="runs">
            {s.data.orphaned_decisions.map((o) => (
              <li key={o.txn_key}>
                <span className="small">{Object.entries(o.answers).map(([k, v]) => `${k.replace("_", " ")}: ${v ?? "—"}`).join(" · ")}</span>
                <span className="muted small">saved {dateLabel(o.saved_at, true)}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Card title="Backups" sub="An encrypted copy of the database is made every day and kept for 14 days">
        <dl className="facts">
          <div className="fact"><dt>Latest copy</dt><dd>{s.data.backups.latest ?? "None yet (made within a minute of the app starting)"}</dd></div>
          <div className="fact"><dt>Folder</dt><dd><code>{s.data.backups.folder}</code></dd></div>
        </dl>
        <p className="muted small">The copies open only with your database key. Keep the recovery kit (<code>munshi recovery-kit</code>) somewhere else, and copy a backup off this disk now and then with <code>munshi backup --out E:\</code>.</p>
      </Card>
    </div>
  );
}

// docs/gmail-setup.md, served as plain text by the backend.
const GMAIL_GUIDE = "/api/help/gmail-setup";
