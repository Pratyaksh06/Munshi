// The review inbox.
import { useState } from "react";
import { api, type Meta, type RefundChoice, type Txn, type TxnPatch } from "../api";
import { FlagChips, FlaggedSection } from "../flags";
import { dateLabel, money, titleCase } from "../format";
import { Empty, Skeleton, useLoad, useRefresh } from "../ui";

export interface Draft { txn_type: string; category: string | null; person_id: number | null; purpose: string | null }

export function Review({ meta, openTxn }: { meta: Meta; openTxn: (k: string) => void }) {
  const { bump } = useRefresh();
  const list = useLoad(() => api.review(), []);
  const [leaving, setLeaving] = useState<Set<string>>(new Set());
  const [failed, setFailed] = useState<Record<string, string>>({});
  // A family member chosen on a card, waiting for the purpose (one save with both).
  const [picked, setPicked] = useState<Record<string, number>>({});
  const family = meta.people.filter((p) => p.relationship !== "self" && p.relationship !== "friend");

  const [sort, setSort] = useState<"amount" | "oldest">("amount");
  const [only, setOnly] = useState<ReviewKind | "all">("all");
  // Cards whose answer should also be given to every other waiting payment to the same payee.
  const [many, setMany] = useState<Set<string>>(new Set());
  const all = list.data?.items ?? [];
  const sameAs = (t: Txn) => all.filter((x) => x.key !== t.key && x.counterparty && x.counterparty === t.counterparty
    && x.direction === t.direction && reviewKind(x) === "other");

  async function act(t: Txn, patch: TxnPatch) {
    setFailed(({ [t.key]: _, ...rest }) => rest);
    const targets = many.has(t.key) && reviewKind(t) === "other" ? [t, ...sameAs(t)] : [t];
    setLeaving((s) => { const next = new Set(s); targets.forEach((x) => next.add(x.key)); return next; });
    try {
      for (const x of targets) await api.updateTransaction(x.key, patch);
      setTimeout(bump, 380);
    } catch (e) {
      // The cards stay, with the reason: whatever was not saved is still waiting.
      setLeaving((s) => { const next = new Set(s); targets.forEach((x) => next.delete(x.key)); return next; });
      setFailed((f) => ({ ...f, [t.key]: e instanceof Error ? e.message : "Couldn't save. Try again." }));
      bump();
    }
  }

  const familyPurposes = (t: Txn) => Object.entries(meta.family_purposes)
    .filter(([k]) => k !== "unclassified" && (t.direction === "debit"
      ? ["savings_contribution", "loan_given", "loan_repaid", "household_contribution", "gift_given"].includes(k)
      : ["savings_withdrawal", "loan_repayment_received", "borrowed", "gift_received"].includes(k)));

  if (list.data && !list.data.items.length) return (
    <div className="content">
      <Empty title="All clear">Nothing needs your input right now.</Empty>
      <FlaggedSection openTxn={openTxn} />
    </div>
  );

  const kinds: Record<ReviewKind, number> = { family: 0, refund: 0, duplicate: 0, other: 0 };
  all.forEach((x) => { kinds[reviewKind(x)] += 1; });
  const rows = all
    .filter((x) => only === "all" || reviewKind(x) === only)
    .sort((x, y) => sort === "amount" ? y.amount - x.amount : x.date.localeCompare(y.date));

  return (
    <div className="content">
      <p className="muted reveal">These are kept out of your income and spending until you decide. Each answer is remembered, even when data is re-imported.</p>
      {all.length > 1 && (
        <div className="review-bar reveal">
          <div className="review-filters" role="group" aria-label="Show">
            <button className={only === "all" ? "chip-btn on" : "chip-btn"} onClick={() => setOnly("all")}>All {all.length}</button>
            {(Object.keys(REVIEW_KINDS) as ReviewKind[]).filter((k) => kinds[k] > 0).map((k) => (
              <button key={k} className={only === k ? "chip-btn on" : "chip-btn"} onClick={() => setOnly(k)}>{REVIEW_KINDS[k]} {kinds[k]}</button>
            ))}
          </div>
          <label className="small review-sort">Order
            <select value={sort} onChange={(e) => setSort(e.target.value as "amount" | "oldest")} aria-label="Order">
              <option value="amount">Largest first</option>
              <option value="oldest">Oldest first</option>
            </select>
          </label>
        </div>
      )}
      <div className="review-grid">
        {rows.map((t, i) => {
          const isFamily = t.txn_type === "family";
          const isLoan = t.txn_type === "loan";
          const isDup = (t.review_reason ?? "").includes("identical alerts");
          const refundChoices = t.txn_type === "refund" ? t.refund_choices ?? [] : [];
          const loanChoices = Object.entries(meta.loan_purposes).filter(([k]) =>
            t.direction === "debit" ? ["loan_given", "loan_repaid"].includes(k) : ["loan_repayment_received", "borrowed"].includes(k));
          return (
            <article key={t.key} className={`review-card reveal ${leaving.has(t.key) ? "leaving" : ""}`} style={{ animationDelay: `${i * 50}ms` }}>
              <header>
                <span className={`txn-amt ${t.direction}`}>{t.direction === "credit" ? "+" : "−"}{money(t.amount, { whole: true })}</span>
                <span className="muted small">{dateLabel(t.date)}</span>
              </header>
              <div className="review-who">{t.direction === "credit" ? "From " : "To "}<strong>{titleCase(t.counterparty) || "an unnamed sender"}</strong>{t.person && t.person.toLowerCase() !== (t.counterparty ?? "").toLowerCase() ? ` (${t.person})` : ""}</div>
              <p className="small">{t.review_reason}</p>
              <FlagChips t={t} />
              {reviewKind(t) === "other" && t.suggestion && (
                <div className="suggest">
                  <button className="btn primary sm" onClick={() => void act(t, { txn_type: t.suggestion!.txn_type, ...(t.suggestion!.category ? { category: t.suggestion!.category } : {}) })}>
                    As before: {t.suggestion.category ?? meta.txn_types[t.suggestion.txn_type]}
                  </button>
                  <span className="muted small">You chose this {t.suggestion.count} of {t.suggestion.of} times for {titleCase(t.counterparty)}.</span>
                </div>
              )}
              {sameAs(t).length > 0 && (
                <label className="check small many">
                  <input type="checkbox" checked={many.has(t.key)} onChange={(e) => setMany((s) => { const next = new Set(s); if (e.target.checked) next.add(t.key); else next.delete(t.key); return next; })} />
                  Give the same answer to the {sameAs(t).length} other waiting from {titleCase(t.counterparty)}
                </label>
              )}
              {failed[t.key] && <p className="error small" role="alert">Not saved: {failed[t.key]}</p>}
              <div className="quick">
                {picked[t.key] !== undefined ? (
                  <>
                    <span className="small">For {family.find((p) => p.id === picked[t.key])?.name}: what was it?</span>
                    {familyPurposes(t).map(([k, v]) => (
                      <button key={k} className="btn ghost sm" onClick={() => void act(t, { txn_type: "family", person_id: picked[t.key]!, purpose: k })}>{v}</button>
                    ))}
                    <button className="link small" onClick={() => setPicked(({ [t.key]: _, ...rest }) => rest)}>Back</button>
                  </>
                ) : refundChoices.length > 0 ? (
                  <RefundPick choices={refundChoices} onPick={(key) => void act(t, { refund_of: key })} />
                ) : isDup ? (
                  <>
                    <button className="btn primary sm" onClick={() => void act(t, { confirmed: true })}>One debit</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { not_duplicate: true })}>Separate debits</button>
                  </>
                ) : isLoan ? (
                  loanChoices.map(([k, v]) => <button key={k} className="btn ghost sm" onClick={() => void act(t, { purpose: k })}>{v}</button>)
                ) : isFamily ? (
                  familyPurposes(t).map(([k, v]) => <button key={k} className="btn ghost sm" onClick={() => void act(t, { purpose: k })}>{v}</button>)
                ) : t.direction === "credit" ? (
                  <>
                    <button className="btn ghost sm" onClick={() => void act(t, { txn_type: "income", category: "Other income" })}>Income</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { txn_type: "income", category: "Gifts received" })}>Gift</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { loan_with_counterparty: true, purpose: "loan_repayment_received" })}>They repaid my loan</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { loan_with_counterparty: true, purpose: "borrowed" })}>I borrowed this</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { txn_type: "income", category: "Received from people" })}>Splitting a bill</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { txn_type: "transfer_own" })}>My own money</button>
                    {family.length > 0 && <FamilyPick family={family} onPick={(pid) => setPicked((p) => ({ ...p, [t.key]: pid }))} />}
                  </>
                ) : (
                  <>
                    <button className="btn primary sm" onClick={() => void act(t, { loan_with_counterparty: true, purpose: "loan_given" })}>Temporary loan I gave</button>
                    <button className="btn ghost sm" onClick={() => void act(t, { loan_with_counterparty: true, purpose: "loan_repaid" })}>Repaying what I borrowed</button>
                    <CategoryPick meta={meta} onPick={(c) => void act(t, { txn_type: "expense", category: c })} />
                    <button className="btn ghost sm" onClick={() => void act(t, { txn_type: "transfer_own" })}>To my own account</button>
                    {family.length > 0 && <FamilyPick family={family} onPick={(pid) => setPicked((p) => ({ ...p, [t.key]: pid }))} />}
                  </>
                )}
                <button className="link small" onClick={() => openTxn(t.key)}>Details</button>
              </div>
            </article>
          );
        })}
        {!list.data && Array.from({ length: 4 }, (_, i) => <Skeleton key={i} h={180} />)}
      </div>
      <FlaggedSection openTxn={openTxn} />
    </div>
  );
}

type ReviewKind = "family" | "refund" | "duplicate" | "other";

const REVIEW_KINDS: Record<ReviewKind, string> = { family: "Family & loans", refund: "Refunds", duplicate: "Duplicates", other: "To classify" };

function reviewKind(t: Txn): ReviewKind {
  if ((t.review_reason ?? "").includes("identical alerts")) return "duplicate";
  if (t.txn_type === "refund") return "refund";
  if (t.txn_type === "family" || t.txn_type === "loan") return "family";
  return "other";
}

/** "Which purchase was this money back for?": one button per purchase it could be. */

/** "Which purchase was this money back for?": one button per purchase it could be. */
export function RefundPick({ choices, onPick }: { choices: RefundChoice[]; onPick: (key: string) => void }) {
  return (
    <>
      {choices.map((c) => (
        <button key={c.key} className="btn ghost sm" onClick={() => onPick(c.key)}>
          {titleCase(c.counterparty) || "Card payment"} · {money(c.amount, { whole: true })} · {dateLabel(c.date)}
        </button>
      ))}
      <button className="btn ghost sm" onClick={() => onPick("none")}>None of these</button>
    </>
  );
}

function CategoryPick({ meta, onPick }: { meta: Meta; onPick: (c: string) => void }) {
  return (
    <select className="sm-select" defaultValue="" onChange={(e) => e.target.value && onPick(e.target.value)} aria-label="Spending category">
      <option value="" disabled>Spending on…</option>
      <CategoryOptions meta={meta} />
    </select>
  );
}

// Spending categories under their broad group (E-commerce, Petrol & travel, ...).
export function CategoryOptions({ meta }: { meta: Meta }) {
  return (
    <>
      {meta.spend_groups.map((g) => (
        <optgroup key={g.group} label={g.group}>
          {g.categories.map((c) => <option key={c}>{c}</option>)}
        </optgroup>
      ))}
    </>
  );
}

function FamilyPick({ family, onPick }: { family: Meta["people"]; onPick: (id: number) => void }) {
  return (
    <select className="sm-select" defaultValue="" onChange={(e) => e.target.value && onPick(Number(e.target.value))} aria-label="Family member">
      <option value="" disabled>Family member…</option>
      {family.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  );
}
