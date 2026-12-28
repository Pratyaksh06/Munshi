// Settings: people, rules, password, the phone app and diagnostics.
import { useEffect, useState, type FormEvent } from "react";
import { api, type AuditEntry, type Meta, type Preferences, type Rule } from "../api";
import { AssistantCard } from "../assistant";
import { CurrencyCard } from "../currencies";
import { DiagnosticsCard } from "../diagnostics";
import { dateLabel, titleCase } from "../format";
import { setTipsEnabled, tipsEnabled } from "../tips";
import { Card, Skeleton, useLoad, useRefresh } from "../ui";

export function SettingsPage({ meta, openTxn, prefs, onPrefs }: { meta: Meta; openTxn: (key: string) => void; prefs: Preferences; onPrefs: (p: Preferences) => void }) {
  const { bump } = useRefresh();
  const rules = useLoad(() => api.rules(), []);
  const [form, setForm] = useState({ name: "", relationship: "mother", bank_names: "", account_number: "", ifsc: "", vpa: "" });
  const [err, setErr] = useState<string | null>(null);
  const [peopleErr, setPeopleErr] = useState<string | null>(null);
  const [rulesMsg, setRulesMsg] = useState<{ text: string; undo?: Rule } | null>(null);

  const act = (fn: () => Promise<unknown>, onError: (m: string) => void) => {
    fn().then(bump, (e: unknown) => onError(e instanceof Error ? e.message : "Failed"));
  };
  function removePerson(p: Meta["people"][number]) {
    const theirRules = rules.data?.items.filter((r) => r.person_id === p.id).length ?? 0;
    const also = theirRules ? ` and ${theirRules} ${theirRules === 1 ? "rule" : "rules"} that name them` : "";
    if (!window.confirm(`Remove ${p.name}${also}? Their transfers become unclassified again.`)) return;
    setPeopleErr(null);
    act(() => api.deletePerson(p.id), setPeopleErr);
  }
  // No confirm dialog for rules (clicked through when frequent): delete at once, offer undo.
  function deleteRule(r: Rule) {
    setRulesMsg(null);
    api.deleteRule(r.id).then(
      () => { setRulesMsg({ text: `Deleted the rule “${r.pattern}”.`, undo: r }); bump(); },
      (e: unknown) => setRulesMsg({ text: e instanceof Error ? e.message : "Failed" }),
    );
  }
  function undoDelete(r: Rule) {
    const { id: _, ...body } = r;
    setRulesMsg(null);
    api.addRule(body).then(bump, (e: unknown) => setRulesMsg({ text: e instanceof Error ? e.message : "Failed" }));
  }

  async function addPerson(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    try {
      await api.addPerson({
        name: form.name, relationship: form.relationship,
        bank_names: form.bank_names.split(",").map((s) => s.trim()).filter(Boolean),
        ...(form.account_number && { account_number: form.account_number }),
        ...(form.ifsc && { ifsc: form.ifsc }), ...(form.vpa && { vpa: form.vpa }),
      });
      setForm({ name: "", relationship: "mother", bank_names: "", account_number: "", ifsc: "", vpa: "" });
      bump();
    } catch (ex) { setErr(ex instanceof Error ? ex.message : "Failed"); }
  }

  const me = meta.people.find((p) => p.relationship === "self");
  return (
    <div className="content">
      <CurrencyCard key={JSON.stringify([prefs.currency, prefs.currencies, prefs.timezone])} prefs={prefs} onSaved={onPrefs} />
      <div className="grid-2 even">
        <div className="stack">
        <Card title="People" sub="Transfers to these people count as family money, not spending">
          <ul className="people">
            {meta.people.map((p) => (
              <li key={p.id}>
                <span className="txn-avatar t-family">{p.name.charAt(0)}</span>
                <div><strong>{p.name}</strong> <span className="muted small">{p.relationship === "self" ? "You" : titleCase(p.relationship)}{p.suggested ? " · suggested" : ""}</span>
                  <p className="muted small">Bank names: {p.bank_names.join(", ") || "—"}</p></div>
                {p.relationship !== "self" && (
                  <span className="row-actions">
                    {p.suggested && <button className="btn primary sm" onClick={() => act(() => api.updatePerson(p.id, { confirm: true }), setPeopleErr)}>Confirm</button>}
                    <button className="link small" onClick={() => removePerson(p)}>Remove</button>
                  </span>
                )}
              </li>
            ))}
          </ul>
          {peopleErr && <p className="error small" role="alert">{peopleErr}</p>}
          <form className="form-grid" onSubmit={(e) => void addPerson(e)}>
            <h3 className="span-all">Add a family member</h3>
            <label>Name<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
            <label>Relationship
              <select value={form.relationship} onChange={(e) => setForm({ ...form, relationship: e.target.value })}>
                {["mother", "father", "spouse", "sibling", "child", "other"].map((r) => <option key={r} value={r}>{titleCase(r)}</option>)}
                <option value="friend">Friend / loan contact</option>
              </select>
            </label>
            <label className="span-all">Names as banks show them (comma-separated)<input placeholder="e.g. ASHA VERMA, ASHAVERMA" value={form.bank_names} onChange={(e) => setForm({ ...form, bank_names: e.target.value })} /></label>
            <label>Account number (optional)<input inputMode="numeric" value={form.account_number} onChange={(e) => setForm({ ...form, account_number: e.target.value.replace(/\D/g, "") })} /></label>
            <label>Bank code, e.g. IFSC (optional)<input value={form.ifsc} onChange={(e) => setForm({ ...form, ifsc: e.target.value.toUpperCase() })} /></label>
            <label className="span-all">Payment ID, e.g. UPI (optional)<input value={form.vpa} onChange={(e) => setForm({ ...form, vpa: e.target.value })} /></label>
            {err && <p className="error span-all">{err}</p>}
            <button className="btn primary">Add</button>
          </form>
        </Card>
          <PasswordCard />
          <PhoneAppCard />
        </div>
        <div className="stack">
          <Card title="Your accounts">
            <ul className="people">
              {meta.accounts.filter((a) => a.person_id === me?.id).map((a) => (
                <li key={a.id}>
                  <span className="txn-avatar t-own">{a.institution.charAt(0).toUpperCase()}</span>
                  <div><strong>{a.label}</strong><p className="muted small">{a.tracked ? "Alerts received" : "No alerts (balance not visible)"}{a.card_last4s.length ? ` · cards ••${a.card_last4s.join(", ••")}` : ""}</p></div>
                  <LoanToggle account={a} />
                </li>
              ))}
            </ul>
          </Card>
          <Card title="Your rules" sub="Created from transactions with “apply to every payment”">
            <ul className="runs">
              {rules.data?.items.map((r) => (
                <li key={r.id}><span className="small">“{r.pattern}” → {r.category ?? meta.txn_types[r.txn_type ?? ""] ?? r.txn_type}</span>
                  <button className="link small" onClick={() => deleteRule(r)}>Delete</button></li>
              ))}
              {rules.data && !rules.data.items.length && <p className="muted small">No rules yet.</p>}
            </ul>
            {rulesMsg && (
              <p className="small" role="status">{rulesMsg.text}{" "}
                {rulesMsg.undo && <button className="link small" onClick={() => undoDelete(rulesMsg.undo!)}>Undo</button>}</p>
            )}
          </Card>
          <AssistantCard />
          <DiagnosticsCard />
        </div>
      </div>
      <TipsSettingCard />
      <HistoryCard openTxn={openTxn} />
    </div>
  );
}

/** Marks one of your accounts as a loan account: payments into it become loan repayments (they
 *  reduce what you owe) instead of "moved to your own accounts". */

function LoanToggle({ account }: { account: { id: number; kind: string } }) {
  const { bump } = useRefresh();
  const [busy, setBusy] = useState(false);
  const isLoan = account.kind === "loan";
  async function toggle() {
    setBusy(true);
    try { await api.updateAccount(account.id, { kind: isLoan ? "savings" : "loan" }); bump(); } finally { setBusy(false); }
  }
  return (
    <label className="small" title="Payments into a loan account count as repayments, not savings">
      <input type="checkbox" checked={isLoan} disabled={busy} onChange={() => void toggle()} /> Loan account
    </label>
  );
}

function PasswordCard() {
  const [unlinkPhones, setUnlinkPhones] = useState(true);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const mismatch = again.length > 0 && again !== next;
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next.length < 12 || mismatch) return;
    setBusy(true); setMsg(null);
    try {
      await api.changePassword(current, next, unlinkPhones);
      setCurrent(""); setNext(""); setAgain("");
      setMsg({ ok: true, text: unlinkPhones
        ? "Password changed. Other windows were signed out, and phones and SMS keys unlinked."
        : "Password changed. Other signed-in windows were signed out." });
    } catch (ex) { setMsg({ ok: false, text: ex instanceof Error ? ex.message : "Failed" }); } finally { setBusy(false); }
  }
  return (
    <Card title="Change password" sub="Forgot it? Run munshi reset-password in a console on this PC.">
      <form className="form" onSubmit={(e) => void submit(e)}>
        <label>Current password<input type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} /></label>
        <label>New password<input type="password" autoComplete="new-password" required minLength={12} value={next} onChange={(e) => setNext(e.target.value)} />
          <span className="hint">At least 12 characters.</span></label>
        <label>New password again<input type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} aria-invalid={mismatch} />
          {mismatch && <span className="hint warn">Passwords don't match.</span>}</label>
        <label className="check">
          <input type="checkbox" checked={unlinkPhones} onChange={(e) => setUnlinkPhones(e.target.checked)} />
          <span>Also unlink my phones and SMS keys<span className="hint">Leave this on if someone else may have known your password.</span></span>
        </label>
        {msg && <p className={msg.ok ? "muted small" : "error small"} role="status">{msg.text}</p>}
        <button className="btn primary" disabled={busy || next.length < 12 || mismatch || !again}>{busy ? "Saving…" : "Change password"}</button>
      </form>
    </Card>
  );
}

function HistoryCard({ openTxn }: { openTxn: (key: string) => void }) {
  const log = useLoad(() => api.audit(200), []);
  return (
    <Card title="History" sub="What changed, newest first (the latest 200 changes)">
      {!log.data ? <Skeleton h={160} /> : !log.data.items.length ? <p className="muted small">Nothing yet.</p> : (
        <ul className="runs history">
          {log.data.items.map((a: AuditEntry) => (
            <li key={a.id}>
              <span className="small">{ACTION_LABEL[a.action] ?? a.action}
                {a.object_type === "txn" && a.object_id && <> · <button className="link small" onClick={() => openTxn(a.object_id!)}>open</button></>}
              </span>
              <span className="muted small">{dateLabel(a.at, true)}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

const ACTION_LABEL: Record<string, string> = {
  "txn.update": "Classified a transaction", "person.add": "Added a person", "person.update": "Changed a person",
  "person.merge": "Merged two people", "person.delete": "Removed a person", "account.update": "Changed an account",
  "rule.add": "Added a rule", "rule.delete": "Deleted a rule", "statement.upload": "Uploaded a statement",
  "statement.delete": "Removed a statement", "sources.reprocess": "Re-read stored emails", "auth.login": "Signed in",
  "auth.login_failed": "Failed sign-in", "auth.password_changed": "Changed the password", "auth.password_reset": "Reset the password (console)",
  "user.setup": "Created the login", "gmail.connect_started": "Started connecting Gmail", "gmail.disconnect": "Disconnected Gmail",
  "gmail.client_file_imported": "Saved the Google login file",
};

function TipsSettingCard() {
  const [on, setOn] = useState(tipsEnabled);
  return (
    <Card title="Tips & tricks" sub="A short tip on the Overview, and now and then a pop-up (at most about once a day)" className="card-flat"
      action={<label className="check"><input type="checkbox" checked={on} onChange={(e) => { setTipsEnabled(e.target.checked); setOn(e.target.checked); }} /> Show tips</label>}>
      {null}
    </Card>
  );
}

/** Linking the Android app: a one-time code, the phones linked so far, and the app download. */

/** Linking the Android app: a one-time code, the phones linked so far, and the app download. */
function PhoneAppCard() {
  const devices = useLoad(() => api.devices(), []);
  const [code, setCode] = useState<{ code: string; until: number } | null>(null);
  const [now, setNow] = useState(Date.now());
  const [error, setError] = useState<string | null>(null);
  const [iphoneKey, setIphoneKey] = useState<string | null>(null);
  const makeKey = async () => {
    setError(null);
    try { setIphoneKey((await api.iphoneKey("iPhone (Shortcuts)")).token); devices.reload(); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  useEffect(() => {
    if (!code) return;
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [code]);
  const left = code ? Math.max(0, Math.round((code.until - now) / 1000)) : 0;
  const open = async () => {
    setError(null);
    try {
      const r = await api.pairPhone();
      setCode({ code: r.code, until: Date.now() + r.expires_in * 1000 });
      setNow(Date.now());
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  const unlink = async (id: number, name: string) => {
    if (!window.confirm(`Unlink ${name}? It will stop sending SMS at once.`)) return;
    try { await api.unlinkPhone(id); devices.reload(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  const d = devices.data;
  const server = d?.server_names[0];
  return (
    <Card title="Phone app" sub="The Android app reads bank SMS (any bank) and sends them here. OTPs never leave the phone.">
      {d && !server && (
        <p className="small muted">Not reachable from a phone yet: this computer needs a private address (Tailscale). See README → Phone app.</p>
      )}
      {d && server && (
        <p className="small">Server address for the app: <code>https://{server}</code></p>
      )}
      {code && left > 0 ? (
        <div className="pair-code" role="status">
          <span className="eyebrow">Type this in the app</span>
          <strong>{code.code}</strong>
          <span className="muted small">Works once · {Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")} left</span>
        </div>
      ) : (
        <button className="btn" onClick={() => void open()}>Link a phone</button>
      )}
      {iphoneKey ? (
        <div className="pair-code" role="status">
          <span className="eyebrow">iPhone key: paste into the “Send to Munshi” shortcut. Shown once.</span>
          <code className="key-text">{iphoneKey}</code>
          <div className="row-actions">
            <button className="btn ghost sm" onClick={() => void navigator.clipboard.writeText(iphoneKey)}>Copy key</button>
            <button className="link small" onClick={() => setIphoneKey(null)}>Done, hide it</button>
          </div>
        </div>
      ) : (
        <button className="btn ghost" onClick={() => void makeKey()}>Create iPhone key</button>
      )}
      {d?.apk_available && (
        <p className="small"><a className="link" href={api.apkUrl} download>Download the Android app</a> (open this page on the phone to install it)</p>
      )}
      {d && d.items.length > 0 && (
        <ul className="device-list">
          {d.items.map((p) => (
            <li key={p.id} className="device-row">
              <span><strong>{p.name}</strong><span className="muted small"> · linked {dateLabel(p.linked_at.slice(0, 10))} · {p.messages} SMS{p.last_seen_at ? ` · last sent ${dateLabel(p.last_seen_at.slice(0, 10))}` : ""}</span></span>
              <button className="link small" onClick={() => void unlink(p.id, p.name)}>Unlink</button>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="small error" role="alert">{error}</p>}
    </Card>
  );
}

/** Anchoring on your own last cycle: a daily figure is easier to feel than a monthly total. */
