// Making sense of transactions: say what a payment really was, connect the 2-4 transactions
// that tell one story (e.g. a friend bought it on his card, you paid him back), and add what no
// bank shows (cash spent, purchases someone else paid for you).
import { useEffect, useState, type FormEvent } from "react";
import { api, type ManualInput, type Meta, type Txn, type TxnDetail } from "./api";
import { dateLabel, getCurrency, money, titleCase, toTyped, toUnits } from "./format";

const today = () => new Date(Date.now() + 5.5 * 3600_000).toISOString().slice(0, 10);

function CategorySelect({ meta, kind, value, onChange }: { meta: Meta; kind: "expense" | "income"; value: string; onChange: (v: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} required>
      <option value="" disabled>Choose…</option>
      {kind === "income"
        ? meta.income_categories.map((c) => <option key={c}>{c}</option>)
        : meta.spend_groups.map((g) => (
          <optgroup key={g.group} label={g.group}>{g.categories.map((c) => <option key={c}>{c}</option>)}</optgroup>
        ))}
    </select>
  );
}

/** What the payment really was: a better name (shown everywhere, e.g. "Amazon") and a note. */
export function WhatItWas({ d, busy, onSave }: { d: TxnDetail; busy: boolean; onSave: (patch: { counterparty?: string; note?: string }) => void }) {
  const [name, setName] = useState(d.counterparty ?? "");
  const [note, setNote] = useState(d.note ?? "");
  useEffect(() => { setName(d.counterparty ?? ""); setNote(d.note ?? ""); }, [d.key, d.counterparty, d.note]);
  const patch: { counterparty?: string; note?: string } = {};
  if (name.trim() && name.trim() !== (d.counterparty ?? "")) patch.counterparty = name.trim();
  if (note.trim() !== (d.note ?? "").trim()) patch.note = note.trim();
  const dirty = Object.keys(patch).length > 0;
  return (
    <form className="drawer-block" onSubmit={(e) => { e.preventDefault(); if (dirty) onSave(patch); }}>
      <h3>What it really was</h3>
      {d.bank_counterparty && <p className="muted small">The bank shows: {titleCase(d.bank_counterparty)}</p>}
      <div className="form-grid">
        <label className="span-all">Paid to / for
          <input value={name} maxLength={80} placeholder={d.counterparty ? undefined : "e.g. Amazon"} disabled={busy} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="span-all">Note
          <textarea rows={2} value={note} maxLength={1000} placeholder="e.g. Standing desk, ordered on Ishan's credit card" disabled={busy} onChange={(e) => setNote(e.target.value)} />
        </label>
      </div>
      {dirty && <div className="row-actions"><button className="btn" disabled={busy}>Save</button></div>}
    </form>
  );
}

/** The transactions this one is connected with, and finding more to connect. */
export function StoryBlock({ d, meta, busy, onChanged, onOpen }: { d: TxnDetail; meta: Meta; busy: boolean; onChanged: (fresh: TxnDetail) => void; onOpen?: (key: string) => void }) {
  const kindOf = (t: Txn) => t.category ?? meta.txn_types[t.txn_type] ?? t.txn_type;
  const story = d.story;
  const [adding, setAdding] = useState(false);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<Txn[]>([]);
  const [title, setTitle] = useState(story?.title ?? "");
  const [note, setNote] = useState(story?.note ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  useEffect(() => { setTitle(story?.title ?? ""); setNote(story?.note ?? ""); setAdding(false); setQ(""); setFound([]); }, [d.key, story?.id, story?.title, story?.note]);

  // Search by payee, reference or amount; default to the same amount around the same dates.
  useEffect(() => {
    if (!adding) return;
    const term = q.trim() || toUnits(d.amount);
    const id = setTimeout(() => {
      api.transactions({ q: term, limit: 12 }).then(
        (r) => setFound(r.items.filter((t) => t.key !== d.key && !story?.members.some((m) => m.key === t.key))),
        () => setFound([]),
      );
    }, 250);
    return () => clearTimeout(id);
  }, [adding, q, d.key, d.amount, story]);

  const full = (story?.members.length ?? 1) >= 4;
  async function run(fn: () => Promise<TxnDetail | unknown>) {
    setWorking(true); setErr(null);
    try {
      await fn();
      onChanged(await api.transaction(d.key));
    } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setWorking(false); }
  }
  const off = busy || working;

  return (
    <section className="drawer-block story">
      <h3>Connected transactions <span className="muted small">2–4 that tell one story</span></h3>
      {story ? (
        <>
          <form className="form-grid" onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void run(() => api.updateStory(story.id, { title: title.trim() || story.title, note: note.trim() || null }));
          }}>
            <label className="span-all">Story<input value={title} maxLength={120} disabled={off} onChange={(e) => setTitle(e.target.value)} /></label>
            <label className="span-all">What happened<textarea rows={2} value={note} maxLength={1000} disabled={off} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Dev ordered it on his card; I paid him back by UPI" /></label>
            {(title !== story.title || note !== (story.note ?? "")) && <div className="row-actions span-all"><button className="btn" disabled={off}>Save story</button></div>}
          </form>
          <ul className="story-list">
            {story.members.map((m) => (
              <li key={m.key} className={m.key === d.key ? "on" : ""}>
                <button className="link" disabled={m.key === d.key || !onOpen} onClick={() => onOpen?.(m.key)}>
                  {dateLabel(m.date)} · {titleCase(m.counterparty) || "Unknown"}
                </button>
                <span className="muted small">{kindOf(m)}{m.person ? ` · ${m.person}` : ""}</span>
                <strong className={m.direction}>{m.direction === "credit" ? "+" : "−"}{money(m.amount)}</strong>
              </li>
            ))}
          </ul>
          {story.missing > 0 && <p className="muted small">{story.missing} connected transaction(s) are no longer in the data.</p>}
        </>
      ) : <p className="muted small">E.g. a purchase on a friend's card and your payment to him, or money that went through family to someone else.</p>}

      <div className="row-actions">
        {!full && <button className="btn ghost" disabled={off} onClick={() => setAdding(!adding)}>{adding ? "Cancel" : "Connect a transaction"}</button>}
        {story && <button className="btn ghost" disabled={off} onClick={() => void run(() => api.disconnect(d.key))}>Remove this one from the story</button>}
      </div>
      {adding && (
        <div className="story-search">
          <input className="search" autoFocus value={q} placeholder="Search payee, reference or amount" onChange={(e) => setQ(e.target.value)} aria-label="Find a transaction to connect" />
          <ul className="story-list">
            {found.map((t) => (
              <li key={t.key}>
                <button className="link" disabled={off} onClick={() => void run(() => api.connect(d.key, { keys: [t.key], ...(story ? {} : { title: titleCase(d.counterparty) || "Connected transactions" }) }))}>
                  {dateLabel(t.date)} · {titleCase(t.counterparty) || "Unknown"}
                </button>
                <span className="muted small">{t.story ? `in “${t.story.title}”` : kindOf(t)}</span>
                <strong className={t.direction}>{t.direction === "credit" ? "+" : "−"}{money(t.amount)}</strong>
              </li>
            ))}
            {!found.length && <li className="muted small">Nothing found. Try a name or an amount.</li>}
          </ul>
        </div>
      )}
      {err && <p className="error small" role="alert">{err}</p>}
    </section>
  );
}

/** Add what no bank shows. With ``repays``: the bank payment ``repays`` paid back the person
 * who bought this for you; it becomes a loan repayment and the two are connected. */
export function ManualForm({ meta, repays, onDone, onCancel }: {
  meta: Meta; repays?: TxnDetail; onDone: (d: TxnDetail) => void; onCancel?: () => void;
}) {
  const people = meta.people.filter((p) => p.relationship !== "self");
  const [f, setF] = useState<ManualInput & { category: string }>(() => ({
    date: repays ? repays.date.slice(0, 10) : today(),
    direction: "debit",
    amount: repays ? toTyped(repays.amount) : "",
    description: "",
    txn_type: "expense",
    category: "",
    paid_from: repays ? "person" : "cash",
    person_id: null,
    person_name: repays ? titleCase(repays.counterparty) : "",
    note: "",
  }));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const kind = f.direction === "credit" ? "income" : "expense";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const body: ManualInput = {
        ...f, txn_type: kind, category: f.category || null,
        person_id: f.paid_from === "person" ? f.person_id : null,
        person_name: f.paid_from === "person" && !f.person_id ? f.person_name : null,
        note: f.note || null,
        ...(repays ? { repays: repays.key } : {}),
      };
      onDone(await api.addManual(body));
    } catch (e2) { setErr(e2 instanceof Error ? e2.message : "Failed"); } finally { setBusy(false); }
  }

  return (
    <form className="form-grid manual-form" onSubmit={(e) => void submit(e)}>
      {repays && (
        <p className="span-all muted small">
          Your payment of {money(repays.amount)} to {titleCase(repays.counterparty)} on {dateLabel(repays.date)} paid them back.
          Say what they bought for you: it counts as your spending once, and the payment becomes a repayment.
        </p>
      )}
      {!repays && (
        <label>Money
          <select value={f.direction} onChange={(e) => setF({ ...f, direction: e.target.value as "debit" | "credit", category: "" })}>
            <option value="debit">Spent</option>
            <option value="credit">Received</option>
          </select>
        </label>
      )}
      <label>Date<input type="date" required max={today()} value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></label>
      <label>Amount ({getCurrency()})<input required inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} placeholder="e.g. 6480" /></label>
      <label>{kind === "income" ? "From" : "What / where"}<input required maxLength={80} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} placeholder={kind === "income" ? "e.g. Cash gift" : "e.g. Amazon"} /></label>
      <label>Category<CategorySelect meta={meta} kind={kind} value={f.category} onChange={(v) => setF({ ...f, category: v })} /></label>
      {!repays && (
        <label>Paid with
          <select value={f.paid_from} onChange={(e) => setF({ ...f, paid_from: e.target.value as "cash" | "person" })}>
            <option value="cash">Cash</option>
            {kind === "expense" && <option value="person">Someone else paid for me</option>}
          </select>
        </label>
      )}
      {f.paid_from === "person" && (
        <label>Who paid
          <select value={f.person_id ?? ""} onChange={(e) => setF({ ...f, person_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">{f.person_name ? `${f.person_name} (new contact)` : "New person…"}</option>
            {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
      )}
      {f.paid_from === "person" && !f.person_id && (
        <label>Their name<input required maxLength={80} value={f.person_name ?? ""} onChange={(e) => setF({ ...f, person_name: e.target.value })} /></label>
      )}
      <label className="span-all">Note<textarea rows={2} maxLength={1000} value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="e.g. Standing desk, ordered on Ishan's credit card" /></label>
      {err && <p className="error span-all" role="alert">{err}</p>}
      <div className="row-actions span-all">
        <button className="btn primary" disabled={busy}>{busy ? "Saving…" : repays ? "Save and connect" : "Add transaction"}</button>
        {onCancel && <button type="button" className="btn ghost" disabled={busy} onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
}
