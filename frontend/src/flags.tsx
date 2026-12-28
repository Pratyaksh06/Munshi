// Flags: transactions worth a second look. They never change a total; they are questions.
import { useState } from "react";
import { Flag as FlagIcon } from "lucide-react";
import { api, type Flag, type PayeeHistory, type Txn } from "./api";
import { dateLabel, money, titleCase } from "./format";
import { Card, useLoad, useRefresh } from "./ui";

/** Small chips under a transaction's name: what looked unusual, and your own mark. */
export function FlagChips({ t }: { t: Pick<Txn, "flags" | "flagged" | "flag_note"> }) {
  if (!t.flags?.length && !t.flagged) return null;
  return (
    <span className="flag-chips">
      {t.flagged && <span className="flag-chip mine" title={t.flag_note || "You marked this"}><FlagIcon size={11} aria-hidden="true" /> Marked</span>}
      {t.flags?.map((f) => <span key={f.kind} className={`flag-chip ${f.kind}`} title={f.detail}>{f.label}</span>)}
    </span>
  );
}

/** In the transaction drawer: why it was flagged, and the two things you can say about it. */
export function FlagBlock({ txnKey, flags, flagged, note, onChange }: {
  txnKey: string; flags: Flag[]; flagged: boolean; note: string; onChange: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState(note);
  const [err, setErr] = useState<string | null>(null);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setErr(null);
    try { await work(); onChange(); } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  }
  return (
    <section className="drawer-block flag-block">
      <h3>Worth a second look</h3>
      {flags.length === 0 && !flagged && <p className="muted small">Nothing unusual about this one. You can still mark it to come back to.</p>}
      {flags.map((f) => (
        <div key={f.kind} className={`flag-line ${f.kind}`}><strong>{f.label}</strong><span className="small">{f.detail}</span></div>
      ))}
      {flags.length > 0 && <p className="muted small">These are questions, not findings. They don't change any total.</p>}
      <div className="row-actions">
        {flags.length > 0 && <button className="btn ghost sm" disabled={busy} onClick={() => void run(() => api.flagOk(txnKey, true))}>Looks fine</button>}
        {!flagged
          ? <button className="btn ghost sm" disabled={busy} onClick={() => void run(() => api.flagTxn(txnKey, true, text))}>Mark to check later</button>
          : <button className="btn ghost sm" disabled={busy} onClick={() => void run(() => api.flagTxn(txnKey, false))}>Remove my mark</button>}
      </div>
      {!flagged && (
        <input className="flag-note" value={text} maxLength={255} placeholder="Optional note, e.g. ask Dev about this"
          onChange={(e) => setText(e.target.value)} aria-label="Note for your mark" />
      )}
      {flagged && note && <p className="small">Your note: {note}</p>}
      {err && <p className="error small" role="alert">{err}</p>}
    </section>
  );
}

/** How this payee usually looks, so one payment can be read against the others. */
export function PayeeHistoryBlock({ h, name }: { h: PayeeHistory; name: string }) {
  return (
    <section className="drawer-block">
      <h3>{titleCase(name)} so far</h3>
      <dl className="facts">
        <div className="fact"><dt>Payments</dt><dd>{h.count} since {dateLabel(`${h.first}T12:00:00+05:30`)}</dd></div>
        <div className="fact"><dt>Total</dt><dd>{money(h.total, { whole: true })}</dd></div>
        <div className="fact"><dt>Usually</dt><dd>{money(h.median, { whole: true })}{h.usual_category ? ` · ${h.usual_category}` : ""}</dd></div>
        <div className="fact"><dt>Largest</dt><dd>{money(h.largest, { whole: true })}</dd></div>
        {h.times_usual !== null && <div className="fact"><dt>This one</dt><dd>{h.times_usual === 1 ? "about the usual" : `${h.times_usual}× the usual`}</dd></div>}
      </dl>
    </section>
  );
}

/** The recent flags, for the Review page: look, and say "fine" or keep a mark. */
export function FlaggedSection({ openTxn }: { openTxn: (key: string) => void }) {
  const { bump } = useRefresh();
  const list = useLoad(() => api.flags(), []);
  const [gone, setGone] = useState<Set<string>>(new Set());
  const items = (list.data?.items ?? []).filter((t) => !gone.has(t.key));
  if (!list.data || !items.length) return null;
  const fine = (t: Txn) => {
    setGone((s) => new Set(s).add(t.key));
    api.flagOk(t.key, true).then(bump, () => setGone((s) => { const n = new Set(s); n.delete(t.key); return n; }));
  };
  return (
    <Card title="Worth a second look" sub={`From the last ${list.data.days} days. Worked out from your own history; none of it changes a total.`}>
      <ul className="flag-list">
        {items.map((t) => (
          <li key={t.key} className="flag-item">
            <button className="flag-open" onClick={() => openTxn(t.key)}>
              <span className="flag-who">{titleCase(t.counterparty) || "Unknown"}</span>
              <span className="muted small">{dateLabel(t.date)}</span>
              <span className={`txn-amt ${t.direction}`}>{t.direction === "credit" ? "+" : "−"}{money(t.amount, { whole: true })}</span>
            </button>
            {t.flags?.map((f) => <p key={f.kind} className="small flag-why"><strong>{f.label}.</strong> {f.detail}</p>)}
            {t.flagged && <p className="small flag-why"><strong>Marked by you.</strong> {t.flag_note}</p>}
            {(t.flags?.length ?? 0) > 0 && <button className="link small" onClick={() => fine(t)}>Looks fine</button>}
          </li>
        ))}
      </ul>
    </Card>
  );
}
