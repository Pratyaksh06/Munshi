// Family, loans and who owes whom.
import { useState } from "react";
import { api, type FamilyPerson, type LoanPerson, type Meta } from "../api";
import { dateLabel, money, titleCase } from "../format";
import { Card, Empty, Skeleton, useLoad, useRefresh } from "../ui";
import { Nav } from "./common";

export function Family({ meta, nav, openTxn }: { meta: Meta; nav: Nav; openTxn: (k: string) => void }) {
  const fam = useLoad(() => api.family(), []);
  const { bump } = useRefresh();
  const [err, setErr] = useState<string | null>(null);
  const suggested = meta.people.filter((p) => p.suggested);
  const run = (fn: () => Promise<unknown>) => { setErr(null); fn().then(bump, (e: unknown) => setErr(e instanceof Error ? e.message : "Failed")); };
  return (
    <div className="content">
      {err && <p className="error" role="alert">{err}</p>}
      <div className="banner reveal">
        <span className="banner-dot" aria-hidden="true" />
        <span>Want to know what happened to the money you sent? <span className="muted small">Followed through their statements: saved, spent, passed on or sent back.</span></span>
        <span className="row-actions"><button className="btn primary sm" onClick={() => nav("trail")}>Open the money trail</button></span>
      </div>
      <WhoOwesWhom nav={nav} openTxn={openTxn} />
      {suggested.map((p) => (
        <div key={p.id} className="banner reveal">
          <span className="banner-dot" aria-hidden="true" />
          <span>Is <strong>{p.name}</strong> your {p.relationship}? <span className="muted small">{p.evidence}</span></span>
          <span className="row-actions">
            <button className="btn primary sm" onClick={() => run(() => api.updatePerson(p.id, { confirm: true }))}>Yes</button>
            <button className="btn ghost sm" onClick={() => {
              if (window.confirm(`Remove the suggested person ${p.name}? Transfers matched to them become unclassified again.`)) run(() => api.deletePerson(p.id));
            }}>No</button>
          </span>
        </div>
      ))}
      {fam.data && !fam.data.people.length && (
        <Empty title="No family members yet">Add your mother, wife or others in Settings so transfers to them are tracked as family money, not spending.
          <br /><button className="btn primary" style={{ marginTop: 12 }} onClick={() => nav("settings")}>Add family member</button></Empty>
      )}
      <div className="family-grid">
        {fam.data?.people.map((p) => <FamilyCard key={p.person_id} p={p} nav={nav} />)}
      </div>
      <LoanDetails nav={nav} openTxn={openTxn} />
    </div>
  );
}

/** Who owes whom: one net figure per person (loans both ways are netted), in two columns. */

/** Who owes whom: one net figure per person (loans both ways are netted), in two columns. */
function WhoOwesWhom({ nav, openTxn }: { nav: Nav; openTxn: (k: string) => void }) {
  const loans = useLoad(() => api.loans(), []);
  if (!loans.data) return <Skeleton h={180} />;
  const d = loans.data;
  const owesYou = d.people.filter((p) => p.status === "owes_you");
  const youOwe = d.people.filter((p) => p.status === "you_owe");
  const unclassified = d.people.reduce((n, p) => n + p.unclassified_count, 0);
  const column = (kind: "in" | "out", title: string, total: number, people: typeof d.people, empty: string) => (
    <div className={`owe-col ${kind}`}>
      <div className="owe-head"><span className="muted">{title}</span><span className="owe-total">{money(total, { whole: true })}</span></div>
      {people.length === 0 ? <p className="owe-empty">{empty}</p> : (
        <ul className="owe-list">
          {people.map((p) => (
            <li key={p.person_id} className="owe-item">
              <span className="entry-avatar" style={{ ["--tone" as string]: kind === "in" ? "var(--s-aqua)" : "var(--s-red)" }} aria-hidden="true">{initials(p.name)}</span>
              <span className="entry-main">
                <span className="entry-name">{p.name}</span>
                <span className="muted small">{loanBasis(p)}</span>
              </span>
              <button className="link owe-amt" onClick={() => { const last = p.timeline[p.timeline.length - 1]; if (last) openTxn(last.key); }} title="Open the latest transaction">
                {money(kind === "in" ? p.owed_to_you : p.you_owe, { whole: true })}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
  return (
    <Card title="Who owes whom" sub="Loans with anyone, family or friends. Kept out of spending and income.">
      <div className="owe-board">
        {column("out", "You owe", d.total_you_owe, youOwe, "You don't owe anyone.")}
        {column("in", "People owe you", d.total_owed_to_you, owesYou, "Nobody owes you.")}
      </div>
      {d.repaid_before_data > 0 && (
        <p className="owe-note">{money(d.repaid_before_data, { whole: true })} of repayments settle loans from before your data starts, so they aren't counted as debts. See “Loan details” below.</p>
      )}
      {unclassified > 0 && <p className="owe-note"><button className="link" onClick={() => nav("review")}>{unclassified} loan payment{unclassified === 1 ? "" : "s"} still need a purpose</button>; the totals may change once answered.</p>}
    </Card>
  );
}

const initials = (name: string) => name.split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase() ?? "").join("");

function loanBasis(p: LoanPerson): string {
  const parts: string[] = [];
  if (p.lent) parts.push(`lent ${money(p.lent, { whole: true })}`);
  if (p.repaid_to_you) parts.push(`got back ${money(p.repaid_to_you, { whole: true })}`);
  if (p.borrowed) parts.push(`borrowed ${money(p.borrowed, { whole: true })}`);
  if (p.you_repaid) parts.push(`you repaid ${money(p.you_repaid, { whole: true })}`);
  return parts.join(" · ") || "nothing yet";
}

function LoanDetails({ nav, openTxn }: { nav: Nav; openTxn: (k: string) => void }) {
  const loans = useLoad(() => api.loans(), []);
  if (!loans.data || !loans.data.people.length) return null;
  return (
    <Card title="Loan details" sub="Every person, with each payment">
      <ul className="loan-list">
        {loans.data.people.map((p) => {
          const repaidShare = p.lent ? Math.min(1, p.repaid_to_you / p.lent) : 0;
          const status = p.status === "owes_you" ? <span className="loan-status pos">owes you {money(p.owed_to_you, { whole: true })}</span>
            : p.status === "you_owe" ? <span className="loan-status neg">you owe {money(p.you_owe, { whole: true })}</span>
            : p.lent + p.borrowed + p.repaid_to_you + p.you_repaid === 0 ? <span className="loan-status muted">waiting for your answer</span>
            : <span className="loan-status muted">settled</span>;
          return (
            <li key={p.person_id}>
              <div className="loan-head">
                <strong>{p.name}</strong>
                <span className="muted small">{p.relationship === "friend" ? "contact" : titleCase(p.relationship)}</span>
                {p.unclassified_count > 0 && <button className="link small" onClick={() => nav("review")}>{p.unclassified_count} to classify</button>}
                {status}
              </div>
              {p.lent > 0 && (
                <div className="loan-row">
                  <div className="loan-track" title={`${Math.round(repaidShare * 100)}% repaid`}><i style={{ width: `${repaidShare * 100}%` }} /></div>
                  <span className="small muted">Lent {money(p.lent, { whole: true })} · got back {money(p.repaid_to_you, { whole: true })}</span>
                </div>
              )}
              {p.borrowed > 0 && (
                <div className="loan-row">
                  <div className="loan-track owe"><i style={{ width: `${Math.min(1, p.you_repaid / p.borrowed) * 100}%` }} /></div>
                  <span className="small muted">Borrowed {money(p.borrowed, { whole: true })} · you repaid {money(Math.min(p.you_repaid, p.borrowed), { whole: true })}</span>
                </div>
              )}
              {(p.you_repaid_before_data > 0 || p.repaid_to_you_before_data > 0) && (
                <span className="small muted">
                  {p.you_repaid_before_data > 0 && `You repaid ${money(p.you_repaid_before_data, { whole: true })} of money borrowed before your data starts; not counted as a debt. `}
                  {p.repaid_to_you_before_data > 0 && `${money(p.repaid_to_you_before_data, { whole: true })} came back for a loan from before your data; not counted.`}
                </span>
              )}
              <details className="loan-history">
                <summary>History ({p.timeline.length})</summary>
                <ol className="timeline">
                  {p.timeline.slice().reverse().map((e) => (
                    <li key={e.key} className={e.direction}>
                      <span className="tl-dot" aria-hidden="true" />
                      <span className="small">{dateLabel(e.date)}</span>
                      <button className="link small" onClick={() => openTxn(e.key)}>{e.direction === "debit" ? "Sent" : "Received"} {money(e.amount, { whole: true })} · {e.purpose_label}</button>
                    </li>
                  ))}
                </ol>
              </details>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

function FamilyCard({ p, nav }: { p: FamilyPerson; nav: Nav }) {
  const max = Math.max(1, p.sent, p.received);
  return (
    <section className="card family-card reveal">
      <header className="card-head">
        <div><h2>{p.name}</h2><p className="muted small">{titleCase(p.relationship)}{p.suggested ? " · not confirmed" : ""}</p></div>
        <button className="link small" onClick={() => nav("transactions", { q: p.name.split(" ")[0] ?? p.name })}>Transactions</button>
      </header>
      <div className="duo">
        <div><span className="muted small">You sent</span><div className="duo-bar"><i className="out" style={{ width: `${(p.sent / max) * 100}%` }} /></div><strong>{money(p.sent, { whole: true })}</strong></div>
        <div><span className="muted small">You received</span><div className="duo-bar"><i className="in" style={{ width: `${(p.received / max) * 100}%` }} /></div><strong>{money(p.received, { whole: true })}</strong></div>
      </div>
      <dl className="facts">
        <div className="fact"><dt>Savings they hold for you</dt><dd>{money(p.savings_held, { whole: true })}{p.savings_held < 0 && <span className="chip t-unclassified">more taken back than saved</span>}</dd></div>
        {p.loan_given_outstanding !== 0 && <div className="fact"><dt>Owed to you</dt><dd>{money(p.loan_given_outstanding, { whole: true })}</dd></div>}
        {p.borrowed_outstanding !== 0 && <div className="fact"><dt>You owe them</dt><dd>{money(p.borrowed_outstanding, { whole: true })}</dd></div>}
        {p.household !== 0 && <div className="fact"><dt>Household support</dt><dd>{money(p.household, { whole: true })}</dd></div>}
      </dl>
      {p.unclassified_count > 0 && <button className="banner slim" onClick={() => nav("review")}><span className="banner-dot" />{p.unclassified_count === 1 ? "1 transfer needs" : `${p.unclassified_count} transfers need`} a purpose →</button>}
      <ol className="timeline">
        {p.timeline.slice().reverse().map((e) => (
          <li key={e.key} className={e.direction}>
            <span className="tl-dot" aria-hidden="true" />
            <span className="small">{dateLabel(`${e.date}T12:00:00+05:30`)}</span>
            <span className="small">{e.direction === "debit" ? "Sent" : "Received"} {money(e.amount, { whole: true })}</span>
            <span className="muted small">{e.purpose_label}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

// ================================================================ reports

/** A tax-year pack for a CA (Apr-Mar): income by head, investments, loan repayments, family
 *  flows and statement checks as CSV files in one zip. */
