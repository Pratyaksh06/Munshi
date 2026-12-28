// The panel that opens on one transaction.
import { useEffect, useState } from "react";
import { api, type Meta, type TxnDetail, type TxnPatch } from "../api";
import { FlagBlock, PayeeHistoryBlock } from "../flags";
import { dateLabel, money, titleCase } from "../format";
import { ManualForm, StoryBlock, WhatItWas } from "../stories";
import { TrailBlock } from "../trail";
import { Drawer, Skeleton, useRefresh } from "../ui";
import { TypeChip } from "./common";
import { CategoryOptions, Draft, RefundPick } from "./review";

export function TxnDrawer({ txnKey, meta, onClose, onOpen }: { txnKey: string | null; meta: Meta; onClose: () => void; onOpen?: (key: string) => void }) {
  const { bump } = useRefresh();
  const [d, setD] = useState<TxnDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [rule, setRule] = useState(false);
  const [showRaw, setShowRaw] = useState<number | null>(null);
  const [boughtFor, setBoughtFor] = useState(false);

  // The form edits a draft; nothing is sent until Save (selects change on arrow keys).
  const [draft, setDraft] = useState<Draft | null>(null);
  const loaded = (detail: TxnDetail) => {
    setD(detail);
    setDraft({ txn_type: detail.txn_type, category: detail.category, person_id: detail.person_id, purpose: detail.purpose });
  };

  useEffect(() => {
    setD(null); setDraft(null); setErr(null); setRule(false); setShowRaw(null); setBoughtFor(false);
    if (txnKey) api.transaction(txnKey).then(loaded, (e: unknown) => setErr(e instanceof Error ? e.message : "Failed"));
  }, [txnKey]);

  async function save(patch: TxnPatch) {
    if (!d) return;
    setBusy(true); setErr(null);
    try {
      loaded(await api.updateTransaction(d.key, { ...patch, create_rule: rule }));
      bump();
    } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  }

  async function removeManual() {
    if (!d || !window.confirm("Delete this transaction you added?")) return;
    setBusy(true); setErr(null);
    try {
      await api.deleteManual(d.key);
      bump();
      onClose();
    } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  }

  const changes: TxnPatch = {};
  if (d && draft) {
    if (draft.txn_type !== d.txn_type) changes.txn_type = draft.txn_type;
    if (draft.category !== d.category) changes.category = draft.category;
    if (draft.person_id !== d.person_id) changes.person_id = draft.person_id;
    if (draft.purpose !== d.purpose && draft.purpose) changes.purpose = draft.purpose;
  }
  const dirty = Object.keys(changes).length > 0;
  const kind = draft?.txn_type ?? d?.txn_type;
  const cats = kind === "income" ? meta.income_categories : kind === "investment" ? meta.investment_categories : meta.expense_categories;
  const isLoan = kind === "loan";
  const purposes = Object.entries(isLoan ? meta.loan_purposes : meta.family_purposes);
  const family = meta.people.filter((p) => p.relationship !== "self" && (isLoan || p.relationship !== "friend"));

  return (
    <Drawer open={!!txnKey} onClose={onClose} title="Transaction">
      {!d && !err && <Skeleton h={300} />}
      {err && <p className="error">{err}</p>}
      {d && (
        <div className="detail">
          <div className={`detail-amt ${d.direction}`}>{d.direction === "credit" ? "+" : d.direction === "debit" ? "−" : ""}{money(d.amount)}</div>
          <div className="detail-who">{titleCase(d.counterparty) || "Unknown"}</div>
          <div className="muted small">
            {d.manual
              ? `${dateLabel(d.date, d.time_known)} · Added by you · ${d.rail === "on_behalf" ? `Paid by ${d.person ?? "someone"}` : "Paid in cash"}`
              : `${dateLabel(d.date, d.time_known)} · ${d.account ?? "account unknown"} · ${d.rail.toUpperCase()}${d.reference ? ` · Ref ${d.reference}` : ""}`}
          </div>
          <div className="detail-tags"><TypeChip type={d.txn_type} meta={meta} />{d.knowledge === "user_confirmed" && <span className="chip">✓ confirmed by you</span>}{d.status !== "posted" && <span className="chip t-failed">{d.status}</span>}</div>

          {d.needs_review && <div className="callout">{d.review_reason}</div>}

          <h3>Why it's classified this way</h3>
          <ul className="why">{d.explanation.map((x, i) => <li key={i}>{x}</li>)}</ul>

          {d.status === "posted" && (
            <FlagBlock key={d.key} txnKey={d.key} flags={d.flags ?? []} flagged={!!d.flagged} note={d.flag_note ?? ""}
              onChange={() => { bump(); api.transaction(d.key).then(loaded, () => undefined); }} />
          )}
          {d.payee_history && d.counterparty && <PayeeHistoryBlock h={d.payee_history} name={d.counterparty} />}

          {d.status === "void" && (
            <div className="row-actions">
              <button className="btn ghost" disabled={busy} onClick={() => void save({ void: false })}>Undo: it's a real transaction</button>
            </div>
          )}

          {d.status === "posted" && draft && (
            <>
              {d.refund_choices && d.refund_choices.length > 0 && (
                <section className="drawer-block">
                  <h3>Which purchase was this money back for?</h3>
                  <div className="quick">
                    <RefundPick choices={d.refund_choices} onPick={(key) => void save({ refund_of: key })} />
                  </div>
                </section>
              )}
              <WhatItWas d={d} busy={busy} onSave={(patch) => void save(patch)} />
              <h3>Change it</h3>
              <form className="form-grid" onSubmit={(e) => { e.preventDefault(); if (dirty) void save(changes); }}>
                <label>What is it?
                  <select value={draft.txn_type} disabled={busy} onChange={(e) => setDraft({ ...draft, txn_type: e.target.value })}>
                    {Object.entries(meta.txn_types).filter(([k]) => k !== "failed").map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                </label>
                {["expense", "income", "refund", "investment"].includes(draft.txn_type) && (
                  <label>Category
                    <select value={draft.category ?? ""} disabled={busy} onChange={(e) => setDraft({ ...draft, category: e.target.value })}>
                      <option value="" disabled>Choose…</option>
                      {cats === meta.expense_categories ? <CategoryOptions meta={meta} /> : cats.map((c) => <option key={c}>{c}</option>)}
                    </select>
                  </label>
                )}
                {(draft.txn_type === "family" || isLoan) && (
                  <>
                    <label>{isLoan ? "Person" : "Family member"}
                      <select value={draft.person_id ?? ""} disabled={busy} onChange={(e) => setDraft({ ...draft, person_id: e.target.value ? Number(e.target.value) : null })}>
                        <option value="">Choose…</option>
                        {family.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.relationship})</option>)}
                      </select>
                    </label>
                    <label>Purpose
                      <select value={draft.purpose ?? "unclassified"} disabled={busy} onChange={(e) => setDraft({ ...draft, purpose: e.target.value })}>
                        {purposes.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                      </select>
                    </label>
                  </>
                )}
                {dirty && d.counterparty && (
                  <label className="check span-all"><input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} /> Also apply this change to every payment with “{titleCase(d.counterparty)}”</label>
                )}
                {dirty && (
                  <div className="row-actions span-all">
                    <button className="btn primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
                    <button type="button" className="btn ghost" disabled={busy} onClick={() => loaded(d)}>Discard</button>
                  </div>
                )}
              </form>
              <div className="row-actions more-actions">
                {d.needs_review && d.txn_type !== "unclassified" && !dirty && <button className="btn primary" disabled={busy} onClick={() => void save({ confirmed: true })}>Looks right</button>}
                {!isLoan && !d.manual && d.counterparty && d.txn_type !== "family" && (
                  <button className="btn ghost" disabled={busy} onClick={() => void save({ loan_with_counterparty: true })}>
                    {d.direction === "debit" ? "It's a loan I gave" : "It's a loan repayment to me"}
                  </button>
                )}
                {d.evidence.some((e) => e.role === "corroborating") && (
                  <button className="btn ghost" disabled={busy} onClick={() => void save({ not_duplicate: true })}>These were separate payments</button>
                )}
                {d.manual
                  ? <button className="btn ghost danger" disabled={busy} onClick={() => void removeManual()}>Delete this entry</button>
                  : <button className="btn ghost danger" disabled={busy} onClick={() => void save({ void: true })}>Not a real transaction</button>}
              </div>
              {!d.manual && d.direction === "debit" && d.counterparty && !d.story && d.purpose !== "loan_repaid" && (
                <section className="drawer-block">
                  {!boughtFor
                    ? <button className="btn ghost" disabled={busy} onClick={() => setBoughtFor(true)}>I paid them back for something they bought for me</button>
                    : (
                      <>
                        <h3>What did {titleCase(d.counterparty)} buy for you?</h3>
                        <ManualForm meta={meta} repays={d} onCancel={() => setBoughtFor(false)}
                          onDone={() => { setBoughtFor(false); bump(); void api.transaction(d.key).then(loaded); }} />
                      </>
                    )}
                </section>
              )}
            </>
          )}

          <TrailBlock d={d} onOpen={onOpen} />
          <StoryBlock d={d} meta={meta} busy={busy} onChanged={(fresh) => { loaded(fresh); bump(); }} onOpen={onOpen} />

          <h3>Evidence ({d.manual ? "added by you" : `${d.evidence.length} source${d.evidence.length === 1 ? "" : "s"}`})</h3>
          <ul className="evidence">
            {d.evidence.map((e, i) => (
              <li key={i}>
                <div className="ev-head"><span className="chip">{e.role === "primary" ? "Primary" : "Also reported"}</span><span className="small">{e.subject}</span></div>
                <div className="muted small">{e.sender} · {dateLabel(e.received_at, true)}</div>
                <button className="link small" onClick={() => setShowRaw(showRaw === i ? null : i)}>{showRaw === i ? "Hide" : "Show"} original text</button>
                {showRaw === i && <pre className="raw">{e.body}</pre>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Drawer>
  );
}
