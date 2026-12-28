// Money trail: where the money you send to family goes next, through their accounts (rules in
// backend ledger/trail.py: exact amounts passed on within 3 days are "direct"; otherwise the
// oldest money is used first; money sent back to you comes from your money first).
import { useState } from "react";
import { api, type MoneySplit, type TrailBucket, type TxnDetail } from "./api";
import { dateLabel, money, titleCase } from "./format";
import { Card, Empty, Skeleton, useLoad } from "./ui";

const KIND_COLOR: Record<string, string> = {
  in_account: "var(--s-green)",
  in_deposit: "var(--s-aqua)",
  back_to_you: "var(--s-blue)",
  spent: "var(--s-orange)",
  to_people: "var(--s-magenta)",
  cash: "var(--s-yellow)",
  standing: "var(--s-violet)",
  other_account: "var(--seq-5)",
  unknown: "var(--ink-muted)",
};
const SAVED = new Set(["in_account", "in_deposit"]);
const RULE_LABEL: Record<string, string> = {
  direct: "direct",
  pooled: "oldest money first",
  yours_first: "your money first",
  end: "",
};

const sum = (xs: TrailBucket[], pick: (k: string) => boolean) => xs.filter((b) => pick(b.kind)).reduce((a, b) => a + b.amount, 0);

export function SplitBar({ buckets, legend = true }: { buckets: TrailBucket[]; legend?: boolean }) {
  const shown = buckets.filter((b) => b.amount > 0);
  const total = shown.reduce((a, b) => a + b.amount, 0);
  if (!total) return <p className="muted small">Nothing yet.</p>;
  return (
    <div className="split">
      <div className="split-bar" role="img" aria-label={shown.map((b) => `${b.label} ${money(b.amount, { whole: true })}`).join(", ")}>
        {shown.map((b) => <span key={b.kind} title={`${b.label}: ${money(b.amount, { whole: true })}`} style={{ flexGrow: b.amount, background: KIND_COLOR[b.kind] ?? "var(--ink-muted)" }} />)}
      </div>
      {legend && (
        <ul className="split-legend">
          {shown.map((b) => (
            <li key={b.kind}>
              <i style={{ background: KIND_COLOR[b.kind] ?? "var(--ink-muted)" }} aria-hidden="true" />
              <span>{b.label}</span>
              <strong>{money(b.amount, { whole: true })}</strong>
              <span className="muted small">{Math.round((b.amount / total) * 100)}%</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Breakdown({ split }: { split: MoneySplit }) {
  return (
    <div className="grid-2 trail-breakdown">
      <div>
        <h3>Spent by them</h3>
        {split.spent_by_category.length ? (
          <ul className="trail-list">{split.spent_by_category.map((c) => <li key={c.category}><span>{c.category}</span><strong>{money(c.amount, { whole: true })}</strong></li>)}</ul>
        ) : <p className="muted small">None of your money.</p>}
      </div>
      <div>
        <h3>Paid on to others</h3>
        {split.paid_to.length ? (
          <ul className="trail-list">{split.paid_to.map((c) => <li key={c.name}><span>{titleCase(c.name)}</span><strong>{money(c.amount, { whole: true })}</strong></li>)}</ul>
        ) : <p className="muted small">None of your money.</p>}
      </div>
    </div>
  );
}

export function MoneyTrailPage({ openTxn }: { openTxn: (key: string) => void }) {
  const d = useLoad(() => api.trail(), []);
  const [open, setOpen] = useState<number | null>(null);
  if (d.error) return <div className="content"><Card><p className="error">{d.error}</p></Card></div>;
  if (!d.data) return <div className="content"><Skeleton h={420} /></div>;
  const t = d.data;
  if (!t.holders.length) {
    return <div className="content"><Empty title="No family statements yet">Upload your mother's or wife's statement on the Statements page to follow your money through their accounts.</Empty></div>;
  }
  const y = t.your_money;
  const saved = sum(y.by_kind, (k) => SAVED.has(k));
  const back = sum(y.by_kind, (k) => k === "back_to_you");
  const out = y.sent - saved - back;

  return (
    <div className="content">
      <section className="kpis" aria-label="Your money with family">
        <Kpi label="Sent to family" value={y.sent} hint={`${t.transfers.length} transfer${t.transfers.length === 1 ? "" : "s"}`} />
        <Kpi label="Still saved" value={saved} hint="In their accounts and FD/RD" />
        <Kpi label="Back to you" value={back} hint="Taken back for your expenses" />
        <Kpi label="Spent or paid on" value={out} hint="By them, from your money" />
      </section>

      <Card title="Where your money is now" sub="Every bit of money you sent, followed through their accounts to where it ended up">
        <SplitBar buckets={y.by_kind} />
        <Breakdown split={y} />
      </Card>

      {t.holders.map((h) => (
        <Card key={h.person_id} title={`${h.name}`} sub={holderSub(h)}
          action={<button className="btn ghost sm" onClick={() => setOpen(open === h.person_id ? null : h.person_id)}>{open === h.person_id ? "Hide" : "Show"} their transactions</button>}>
          <SplitBar buckets={h.your_money.by_kind} />
          <Breakdown split={h.your_money} />
          {open === h.person_id && (
            <div className="table-wrap">
              <table className="table trail-table">
                <thead><tr><th>Date</th><th>Description</th><th>Category</th><th>Amount</th><th>Your money</th></tr></thead>
                <tbody>
                  {[...h.rows].reverse().map((r, i) => (
                    <tr key={`${r.row}-${i}`} className={r.linked_key ? "clickable" : ""} onClick={r.linked_key ? () => openTxn(r.linked_key!) : undefined}>
                      <td>{dateLabel(r.date)}</td>
                      <td className="stmt-desc"><div><span>{r.description}</span>{r.family_link && <span className="chip t-family">↔ {r.family_link}</span>}{r.linked_key && <span className="chip t-family">↔ you</span>}</div></td>
                      <td className="muted small">{r.category}</td>
                      <td className={r.direction === "credit" ? "pos" : ""}>{r.direction === "credit" ? "+" : "−"}{money(r.amount)}</td>
                      <td>{r.your_share ? money(r.your_share) : <span className="muted">—</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      ))}

      <div className="grid-2 even">
        <Card title="Between family members" sub="Transfers matched across their statements">
          {t.family_links.length ? (
            <ul className="story-list">
              {t.family_links.map((l, i) => (
                <li key={i}>
                  <span>{dateLabel(l.date)} · {l.from} → {l.to}</span>
                  <span className="muted small">{l.how}{l.your_money ? ` · ${money(l.your_money, { whole: true })} of it was your money` : ""}</span>
                  <strong>{money(l.amount, { whole: true })}</strong>
                </li>
              ))}
            </ul>
          ) : <p className="muted small">No transfers between them found.</p>}
        </Card>
        <Card title="How it's worked out" sub="Money in an account is interchangeable">
          <p className="small">{t.method}</p>
          <p className="muted small">Each piece of your money carries the transfer it came from, so you can open any transfer below and see where its money went.</p>
        </Card>
      </div>

      <Card title="Your transfers" sub="Newest first · open one to see its trail">
        <ul className="story-list">
          {[...t.transfers].reverse().map((tr) => (
            <li key={tr.key}>
              <button className="link" onClick={() => openTxn(tr.key)}>{dateLabel(tr.date)} · to {tr.to}</button>
              <SplitBar buckets={tr.summary} legend={false} />
              <strong>{money(tr.amount, { whole: true })}</strong>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

function holderSub(h: { relationship: string; received_from_you: number; your_money: MoneySplit }): string {
  const reached = h.your_money.by_kind.reduce((a, b) => a + b.amount, 0);
  const via = reached - h.received_from_you;
  return `${titleCase(h.relationship)} · received ${money(h.received_from_you, { whole: true })} from you`
    + (via > 0 ? ` · plus ${money(via, { whole: true })} of your money via family` : "");
}

function Kpi({ label, value, hint }: { label: string; value: number; hint: string }) {
  return (
    <div className="card kpi reveal">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{money(value, { whole: true })}</span>
      <span className="kpi-hint muted small">{hint}</span>
    </div>
  );
}

/** In the transaction drawer: where this transfer's money went, or what came back. */
export function TrailBlock({ d, onOpen }: { d: TxnDetail; onOpen?: (key: string) => void }) {
  const sent = d.trail?.sent;
  const returned = d.trail?.returned;
  const [all, setAll] = useState(false);
  if (sent) {
    const steps = all ? sent.final : sent.final.slice(0, 8);
    return (
      <section className="drawer-block">
        <h3>Where this money went</h3>
        <SplitBar buckets={sent.summary} />
        {sent.journey.length > 0 && (
          <p className="muted small">On the way: {sent.journey.map((j) => `${j.label} (${dateLabel(j.date ?? "")}, ${money(j.amount, { whole: true })})`).join(" · ")}</p>
        )}
        <ul className="story-list">
          {steps.map((s, i) => (
            <li key={i}>
              <span>{s.date ? `${dateLabel(s.date)} · ` : ""}{s.label}</span>
              <span className="muted small">{s.via}{RULE_LABEL[s.rule] ? ` · ${RULE_LABEL[s.rule]}` : ""}</span>
              <strong>{money(s.amount)}</strong>
            </li>
          ))}
        </ul>
        {sent.final.length > 8 && <button className="link small" onClick={() => setAll(!all)}>{all ? "Show less" : `Show all ${sent.final.length}`}</button>}
      </section>
    );
  }
  if (returned) {
    return (
      <section className="drawer-block">
        <h3>Whose money came back</h3>
        <p className="small">
          {money(returned.yours)} was your own money coming back
          {returned.theirs > 0 ? <>, and {money(returned.theirs)} was theirs: more than you had with them at the time.</> : "."}
        </p>
        {returned.from_transfers.length > 0 && onOpen && (
          <p className="small">From your transfers: {returned.from_transfers.slice(0, 6).map((k, i) => <button key={k} className="link small" onClick={() => onOpen(k)}>{i ? ", " : ""}#{i + 1}</button>)}</p>
        )}
      </section>
    );
  }
  return null;
}
