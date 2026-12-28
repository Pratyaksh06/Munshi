// Net worth: what you own vs owe, where the wealth sits, and the people
// involved. Figures come only from evidence the app has; each entry says how it was derived.
import { useState, type FormEvent } from "react";
import { api, type Assets, type Cushion, type WorthBucket, type WorthEntry } from "./api";
import { dateLabel, getCurrency, money, toMinor, toUnits } from "./format";
import type { Nav } from "./features/common";
import { PlainShare } from "./shares";
import { GroupShare } from "./spending";
import { Card, Odometer, Skeleton, useLoad, useRefresh } from "./ui";

const TONE: Record<WorthBucket["id"], { color: string; glyph: string }> = {
  bank: { color: "var(--s-blue)", glyph: "◎" },
  investments: { color: "var(--s-green)", glyph: "↗" },
  family: { color: "var(--s-violet)", glyph: "⌂" },
  lent: { color: "var(--s-aqua)", glyph: "→" },
  borrowed: { color: "var(--s-red)", glyph: "←" },
  loans: { color: "var(--s-red)", glyph: "▼" },
};

const NOT_TRACKED = [
  "EPF / PPF", "Fixed deposits elsewhere", "Gold",
  "Property", "Vehicle", "Credit cards",
];

export function NetWorthPage({ nav }: { nav: Nav }) {
  const a = useLoad(() => api.assets(), []);
  if (!a.data) return <div className="content">{a.error ? <Card><p className="error">{a.error}</p></Card> : <Skeleton h={420} />}</div>;
  const d = a.data;
  const assets = d.buckets.filter((b) => b.side === "asset");
  const liabilities = d.buckets.filter((b) => b.side === "liability");
  return (
    <div className="content">
      <section className="card worth-hero reveal">
        <div className="worth-figure">
          <span className="eyebrow">Net worth, from what the app can see</span>
          <Odometer value={money(d.net_worth, { whole: true })} className="hero-value" />
          <div className="worth-sum">
            <span><i style={{ background: "var(--s-blue)" }} />You own <strong>{money(d.total_assets, { whole: true })}</strong></span>
            <span><i style={{ background: "var(--s-red)" }} />You owe <strong>{money(d.total_liabilities, { whole: true })}</strong></span>
          </div>
          {d.data_from && <p className="muted small">Based on your transactions since {dateLabel(d.data_from)}, and the portfolio values you entered.</p>}
        </div>
        <BalanceScale own={d.total_assets} owe={d.total_liabilities} />
      </section>

      <Composition assets={assets} owe={d.total_liabilities} />
      <MergeHints pairs={d.similar_people} reload={a.reload} />
      {d.cushion && <CushionCard c={d.cushion} />}

      <div className="worth-grid">
        {/* Empty asset buckets are noise; what you owe always shows, even at zero. */}
        {[...assets.filter((b) => b.entries.length > 0 || b.id === "bank"), ...liabilities.filter((b) => b.entries.length > 0 || b.id === "borrowed")].map((b, i) => <BucketCard key={b.id} b={b} index={i} nav={nav} />)}
      </div>

      <Loans entries={d.buckets.find((b) => b.id === "loans")?.entries ?? []} today={d.today ?? ""} reload={a.reload} />
      <Holdings entries={d.buckets.find((b) => b.id === "investments")?.entries.filter((e) => e.holding) ?? []} today={d.today ?? ""} reload={a.reload} />

      {(d.unverified ?? []).length > 0 && (
        <Card title="Not counted: can't be confirmed" sub={`${money(d.unverified_total, { whole: true })} that left your account but isn't verifiably still yours. It is kept out of net worth until a statement or a loan account says what it is.`}>
          <ul className="worth-checks">
            {(d.unverified ?? []).map((u, i) => (
              <li key={i}>
                <span className="check-mark" aria-hidden="true">?</span>
                <div><strong>{u.label} · {money(u.amount, { whole: true })}</strong><p className="muted small">{u.note}</p></div>
                {u.person_id !== undefined && <button className="link small" onClick={() => nav("statements")}>Upload statement</button>}
              </li>
            ))}
          </ul>
        </Card>
      )}

      <div className="grid-2">
        {d.checks.length > 0 && (
          <Card title="Started before your data" sub="Not counted. Each one needs a look or an earlier statement.">
            <ul className="worth-checks">
              {d.checks.map((c, i) => (
                <li key={i} style={{ animationDelay: `${i * 60}ms` }}>
                  <span className="check-mark" aria-hidden="true">?</span>
                  <div><strong>{c.label} · {money(c.amount, { whole: true })}</strong><p className="muted small">{c.note}</p></div>
                  {c.person_id !== undefined && <button className="link small" onClick={() => nav("family")}>Review</button>}
                </li>
              ))}
            </ul>
          </Card>
        )}
        <Card title="Not tracked yet" sub="Share these details later and they'll be added here">
          <div className="todo-chips">
            {NOT_TRACKED.map((t, i) => <span key={t} className="todo-chip" style={{ animationDelay: `${i * 40}ms` }}>{t}</span>)}
          </div>
        </Card>
      </div>
    </div>
  );
}

/** What you own against what you owe, as a ring and a table. */
function BalanceScale({ own, owe }: { own: number; owe: number }) {
  return (
    <PlainShare total={own + owe} centerLabel="Net worth" centerValue={own - owe}
      items={[
        { id: "own", label: "You own", amount: own, color: "var(--s-blue)" },
        { id: "owe", label: "You owe", amount: owe, color: "var(--s-red)" },
      ]} />
  );
}

/** Where wealth sits: the same ring as Spending, split by share, with what you own at the centre.
 *  What you owe is a line in the list, not part of the ring: it isn't a share of what you own. */
function Composition({ assets, owe }: { assets: WorthBucket[]; owe: number }) {
  const shown = assets.filter((x) => x.total > 0).sort((p, q) => q.total - p.total);
  const own = shown.reduce((sum, x) => sum + x.total, 0);
  if (!own) return null;
  const groups = shown.map((x) => ({ group: x.label, amount: x.total, previous: 0, count: 0, categories: [] }));
  const colorOf = (label: string) => TONE[shown.find((x) => x.label === label)?.id ?? "bank"].color;
  return (
    <GroupShare groups={groups} total={own} color={colorOf} centerLabel="You own"
      title={<><strong>Where it sits</strong><span className="muted small">Each arc is a share of what you own.</span></>}
      extra={owe > 0 ? { label: "You owe", text: `−${money(owe, { whole: true })}`, pct: `${Math.max(1, Math.round((owe / own) * 100))}%`, color: "var(--s-red)" } : undefined} />
  );
}

function BucketCard({ b, index, nav }: { b: WorthBucket; index: number; nav: Nav }) {
  const [all, setAll] = useState(false);
  const tone = TONE[b.id];
  const shown = all ? b.entries : b.entries.slice(0, 5);
  const max = Math.max(1, ...b.entries.map((e) => e.amount ?? 0));
  return (
    <section className={`card bucket reveal ${b.side}`} style={{ animationDelay: `${index * 70}ms`, ["--tone" as string]: tone.color }}>
      <header className="bucket-head">
        <span className="bucket-icon" aria-hidden="true">{tone.glyph}</span>
        <div><h2>{b.label}</h2><p className="muted small">{b.meaning}</p></div>
        <strong className="bucket-total">{b.side === "liability" && b.total ? "−" : ""}{money(b.total, { whole: true })}</strong>
      </header>
      {b.entries.length === 0 ? <p className="muted small">Nothing here yet.</p> : (
        <ul className="bucket-list">
          {shown.map((e, i) => <EntryRow key={`${e.label}-${i}`} e={e} max={max} delay={i * 50} onPerson={e.person_id !== undefined ? () => nav("family") : undefined} />)}
        </ul>
      )}
      {b.entries.length > 5 && <button className="link small" onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${b.entries.length}`}</button>}
    </section>
  );
}

function EntryRow({ e, max, delay, onPerson }: { e: WorthEntry; max: number; delay: number; onPerson?: () => void }) {
  const initials = e.label.split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase() ?? "").join("");
  const body = (
    <>
      <span className="entry-avatar" aria-hidden="true">{initials}</span>
      <span className="entry-main">
        <span className="entry-name">{e.label}</span>
        <span className="muted small">{e.basis}</span>
        {e.amount !== null && <span className="entry-track"><i style={{ width: `${(e.amount / max) * 100}%`, animationDelay: `${delay + 150}ms` }} /></span>}
      </span>
      <strong className="entry-amt">{e.amount === null ? "—" : money(e.amount, { whole: true })}</strong>
    </>
  );
  return (
    <li style={{ animationDelay: `${delay}ms` }}>
      {onPerson ? <button className="entry" onClick={onPerson} title="Open Family & loans">{body}</button> : <div className="entry">{body}</div>}
    </li>
  );
}

function MergeHints({ pairs, reload }: { pairs: Assets["similar_people"]; reload: () => void }) {
  const { bump } = useRefresh();
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (!pairs.length) return null;
  const merge = async (from: number, into: number) => {
    setBusy(`${from}-${into}`);
    setErr(null);
    try { await api.mergePerson(from, into); reload(); bump(); }
    catch (e) { setErr(e instanceof Error ? e.message : "Merge failed"); }
    finally { setBusy(null); }
  };
  return (
    <Card title="Same person twice?" sub="Banks spell names differently. Merging adds up their loans and remembers both spellings.">
      <ul className="merge-list">
        {pairs.map(({ a, b }) => (
          <li key={`${a.id}-${b.id}`}>
            <span><strong>{a.name}</strong> <span className="muted">and</span> <strong>{b.name}</strong></span>
            <span className="merge-actions">
              <button className="btn primary sm" disabled={!!busy} onClick={() => void merge(b.id, a.id)}>Merge as “{a.name}”</button>
              <button className="btn ghost sm" disabled={!!busy} onClick={() => void merge(a.id, b.id)}>as “{b.name}”</button>
            </span>
          </li>
        ))}
      </ul>
      {err && <p className="error small">{err}</p>}
    </Card>
  );
}

// ---------------------------------------------------------------- investment holdings


/** Portfolios copied in from the provider's app (e.g. Example Wealth): value, invested, monthly SIP,
 *  and whether this month's SIP debits have all arrived. */
function Holdings({ entries, today, reload }: { entries: WorthEntry[]; today: string; reload: () => void }) {
  const { bump } = useRefresh();
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const done = () => { setEditing(null); reload(); bump(); };
  return (
    <Card title="Investment holdings" sub="Values you copy in from your investment app. SIP debits after that date are added at cost until you update it."
      action={editing === null ? <button className="btn ghost sm" onClick={() => setEditing("new")}>Add a holding</button> : undefined}>
      {entries.length === 0 && editing !== "new" && <p className="muted small">None yet. Add your mutual-fund portfolio to see it at market value.</p>}
      <ul className="holdings">
        {entries.map((e) => {
          const h = e.holding!;
          const sipShort = h.monthly_sip ? h.monthly_sip - h.sip_this_month : 0;
          return (
            <li key={h.id}>
              <div className="holding-head">
                <div><strong>{e.label}</strong><p className="muted small">{h.provider ?? "—"} · value on {dateLabel(`${h.as_of}T12:00:00+05:30`)}</p></div>
                <strong className="holding-value">{money(e.amount ?? 0, { whole: true })}</strong>
              </div>
              <dl className="facts">
                <div className="fact"><dt>Invested</dt><dd>{money(h.invested, { whole: true })}</dd></div>
                <div className="fact"><dt>Current value</dt><dd>{money(h.value, { whole: true })}</dd></div>
                <div className="fact"><dt>Gain</dt><dd className={h.gain >= 0 ? "pos" : "neg"}>{money(h.gain, { whole: true, sign: true })}{h.gain_pct !== null ? ` (${h.gain_pct >= 0 ? "+" : ""}${h.gain_pct.toFixed(1)}%)` : ""}</dd></div>
                {h.added_since > 0 && <div className="fact"><dt>SIPs since then</dt><dd>{money(h.added_since, { whole: true })} <span className="muted small">at cost</span></dd></div>}
                {h.monthly_sip !== null && (
                  <div className="fact"><dt>SIP this month</dt>
                    <dd>{money(h.sip_this_month, { whole: true })} of {money(h.monthly_sip, { whole: true })}
                      {sipShort > 0 && <span className="muted small">· {money(sipShort, { whole: true })} not seen yet (later in the month, or paid from another account)</span>}
                    </dd></div>
                )}
              </dl>
              {editing === h.id
                ? <HoldingForm entry={e} today={today} onDone={done} onCancel={() => setEditing(null)} />
                : <button className="link small" onClick={() => setEditing(h.id)}>Update from your app</button>}
            </li>
          );
        })}
      </ul>
      {editing === "new" && <HoldingForm today={today} onDone={done} onCancel={() => setEditing(null)} />}
    </Card>
  );
}

function HoldingForm({ entry, today, onDone, onCancel }: { entry?: WorthEntry; today: string; onDone: () => void; onCancel: () => void }) {
  const h = entry?.holding;
  const [f, setF] = useState({
    name: entry?.label ?? "Mutual funds", provider: h?.provider ?? "",
    invested: h ? toUnits(h.invested) : "", value: h ? toUnits(h.value) : "",
    as_of: today, monthly_sip: h?.monthly_sip ? toUnits(h.monthly_sip) : "",
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (ev: { target: { value: string } }) => setF({ ...f, [k]: ev.target.value });
  async function submit(ev: FormEvent) {
    ev.preventDefault();
    setBusy(true); setErr(null);
    const body = {
      name: f.name.trim(), provider: f.provider.trim() || null, category: h?.category ?? "Mutual funds / SIP",
      invested: toMinor(f.invested), value: toMinor(f.value), as_of: f.as_of,
      monthly_sip: f.monthly_sip ? toMinor(f.monthly_sip) : null,
    };
    try {
      if (h) await api.updateHolding(h.id, body); else await api.addHolding(body);
      onDone();
    } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  }
  return (
    <form className="form-grid holding-form" onSubmit={(ev) => void submit(ev)}>
      <label>Name<input required value={f.name} onChange={set("name")} /></label>
      <label>Provider<input value={f.provider} onChange={set("provider")} placeholder="e.g. Example Wealth" /></label>
      <label>Invested ({getCurrency()})<input required inputMode="decimal" value={f.invested} onChange={set("invested")} /></label>
      <label>Current value ({getCurrency()})<input required inputMode="decimal" value={f.value} onChange={set("value")} /></label>
      <label>Value as of<input required type="date" value={f.as_of} max={today} onChange={set("as_of")} /></label>
      <label>Monthly SIP ({getCurrency()})<input inputMode="decimal" value={f.monthly_sip} onChange={set("monthly_sip")} /></label>
      {err && <p className="error small span-all" role="alert">{err}</p>}
      <div className="row-actions span-all">
        <button className="btn primary sm" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        <button type="button" className="link small" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- cash cushion

/** How many months of recent spending the visible money would cover. Arithmetic, not advice. */
function CushionCard({ c }: { c: Cushion }) {
  const months = (v: number | null) => (v === null ? "—" : `${v.toFixed(1)} months`);
  return (
    <Card title="Cash cushion" sub="How long the money you can see would cover your recent spending">
      <dl className="facts">
        <div className="fact"><dt>Your bank balances</dt><dd>{money(c.own_liquid, { whole: true })}</dd></div>
        <div className="fact"><dt>Recent spending a month</dt><dd>{money(c.monthly_need, { whole: true })}</dd></div>
        <div className="fact"><dt>Covers</dt><dd><strong>{months(c.months_own)}</strong></dd></div>
        <div className="fact"><dt>Counting family accounts</dt><dd>{months(c.months_with_family)} <span className="muted small">({money(c.in_family_accounts, { whole: true })} of yours their statements show in the account)</span></dd></div>
      </dl>
      <p className="muted small">{c.basis}</p>
    </Card>
  );
}

// ---------------------------------------------------------------- bank loans

/** Loans from a bank (education loan etc.): the balance the lender showed, what you've repaid
 *  since, and an estimate of when it ends. The lender's statement is the truth. */
function Loans({ entries, today, reload }: { entries: WorthEntry[]; today: string; reload: () => void }) {
  const { bump } = useRefresh();
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const done = () => { setEditing(null); reload(); bump(); };
  return (
    <Card title="Bank loans" sub="Enter the balance your lender shows. Repayments the app sees after that date are taken off; interest is estimated."
      action={editing === null ? <button className="btn ghost sm" onClick={() => setEditing("new")}>Add a loan</button> : undefined}>
      {entries.length === 0 && editing !== "new" && <p className="muted small">None yet. Add your education loan from the lender's latest statement so it counts as what you owe.</p>}
      <ul className="holdings">
        {entries.map((e) => {
          const l = e.loan!;
          return (
            <li key={l.id}>
              <div className="holding-head">
                <div><strong>{e.label}</strong><p className="muted small">{e.lender ?? "—"} · estimate</p></div>
                <strong className="holding-value">{money(e.amount ?? 0, { whole: true })}</strong>
              </div>
              <dl className="facts">
                <div className="fact"><dt>Lender showed</dt><dd>{money(l.outstanding, { whole: true })} <span className="muted small">on {dateLabel(`${l.as_of}T12:00:00+05:30`)}</span></dd></div>
                {l.repaid_since > 0 && <div className="fact"><dt>Repaid since</dt><dd>{money(l.repaid_since, { whole: true })}</dd></div>}
                {l.rate_bps !== null && <div className="fact"><dt>Interest a year (est.)</dt><dd>{money(l.interest_per_year, { whole: true })} <span className="muted small">at {(l.rate_bps / 100).toFixed(2)}%. Use the lender's certificate for tax</span></dd></div>}
                {l.emi !== null && <div className="fact"><dt>Monthly instalment</dt><dd>{money(l.emi, { whole: true })}</dd></div>}
                <div className="fact"><dt>Clears</dt><dd>{l.months_left === 0 ? "Paid off" : l.months_left === null ? "Not at this instalment, or instalment unknown" : `about ${dateLabel(`${l.payoff_by}T12:00:00+05:30`)} (${l.months_left} months)`}</dd></div>
              </dl>
              <p className="muted small">{e.basis}</p>
              {editing === l.id
                ? <LoanForm entry={e} today={today} onDone={done} onCancel={() => setEditing(null)} />
                : <button className="link small" onClick={() => setEditing(l.id)}>Update from the lender's statement</button>}
            </li>
          );
        })}
      </ul>
      {editing === "new" && <LoanForm today={today} onDone={done} onCancel={() => setEditing(null)} />}
    </Card>
  );
}

function LoanForm({ entry, today, onDone, onCancel }: { entry?: WorthEntry; today: string; onDone: () => void; onCancel: () => void }) {
  const l = entry?.loan;
  const [f, setF] = useState({
    name: entry?.label ?? "Education loan", lender: entry?.lender ?? "", outstanding: l ? toUnits(l.outstanding) : "",
    as_of: today, rate: l?.rate_bps ? String(l.rate_bps / 100) : "", emi: l?.emi ? toUnits(l.emi) : "",
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (ev: { target: { value: string } }) => setF({ ...f, [k]: ev.target.value });
  async function submit(ev: FormEvent) {
    ev.preventDefault();
    setBusy(true); setErr(null);
    const body = {
      name: f.name.trim(), lender: f.lender.trim() || null, outstanding: toMinor(f.outstanding), as_of: f.as_of,
      rate_percent: f.rate ? Number(f.rate) : null, emi: f.emi ? toMinor(f.emi) : null,
    };
    try {
      if (l) await api.updateLoan(l.id, body); else await api.addLoan(body);
      onDone();
    } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  }
  return (
    <form className="form-grid holding-form" onSubmit={(ev) => void submit(ev)}>
      <label>Name<input required value={f.name} onChange={set("name")} /></label>
      <label>Lender<input value={f.lender} onChange={set("lender")} placeholder="e.g. Example Bank" /></label>
      <label>Outstanding ({getCurrency()})<input required inputMode="decimal" value={f.outstanding} onChange={set("outstanding")} /></label>
      <label>Balance as of<input required type="date" value={f.as_of} max={today} onChange={set("as_of")} /></label>
      <label>Interest rate (% a year)<input inputMode="decimal" value={f.rate} onChange={set("rate")} /></label>
      <label>Monthly instalment ({getCurrency()})<input inputMode="decimal" value={f.emi} onChange={set("emi")} /></label>
      {err && <p className="error small span-all" role="alert">{err}</p>}
      <div className="row-actions span-all">
        <button className="btn primary sm" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        <button type="button" className="link small" onClick={onCancel}>Cancel</button>
        {l && <button type="button" className="link small" onClick={() => { if (window.confirm("Remove this loan?")) void api.deleteLoan(l.id).then(onDone); }}>Remove</button>}
      </div>
    </form>
  );
}
