// Spend analysis: salary cycle / month / financial year (= calendar year, Jan-Dec). Broad groups (Food &
// groceries, E-commerce, Petrol & travel, ...) open into categories, merchants and single
// transactions, so the big picture and the detail live on one page.
import { useMemo, useState, type ReactNode } from "react";
import { api, type Meta, type SpendGroup, type Spending } from "./api";
import { SpendMatrix, StackedColumns } from "./charts";
import { PlainShare, type ShareExtra } from "./shares";
import { dateLabel, dayLabel, money, moneyShort, monthLabel } from "./format";
import type { Nav } from "./features/common";
import { Budgets } from "./budgets";
import { RegularPayments } from "./regular";
import { Card, Delta, Empty, Odometer, Segmented, Skeleton, useLoad } from "./ui";

type Mode = "cycle" | "month" | "year" | "tax";

// A salary cycle ("S2026-09": from September's salary credit to the day before October's) is
// picked by the server: "cycle" means the one running today.
const CURRENT_CYCLE = "cycle";
const modeOf = (key: string): Mode =>
  key === CURRENT_CYCLE || key.startsWith("S") ? "cycle" : key.startsWith("TY") ? "tax" : key.length === 4 || key.startsWith("FY") ? "year" : "month";

const PALETTE = [
  "var(--s-orange)", "var(--s-blue)", "var(--s-magenta)", "var(--s-yellow)", "var(--s-aqua)",
  "var(--s-violet)", "var(--s-red)", "var(--s-green)", "var(--seq-5)", "var(--ink-muted)",
];

function periodKey(mode: Mode, isoDay: string): string {
  const [y, m] = isoDay.split("-").map(Number) as [number, number];
  if (mode === "cycle") return CURRENT_CYCLE;
  if (mode === "month") return `${y}-${String(m).padStart(2, "0")}`;
  if (mode === "tax") return `TY${m >= 4 ? y : y - 1}`;
  return String(y);
}

export function SpendingPage({ meta, openTxn, nav, params = {} }: { meta: Meta; openTxn: (key: string) => void; nav: Nav; params?: Record<string, string> }) {
  // Salary cycle first: spending measured from one pay credit to the next.
  const [key, setKey] = useState(() => params.period ?? CURRENT_CYCLE);
  const mode = modeOf(key);
  const data = useLoad(() => api.spending(key), [key]);
  const d = data.data;
  const [open, setOpen] = useState<Set<string>>(new Set());

  const switchMode = (m: Mode) => {
    setKey(periodKey(m, d && d.period.start <= meta.today && meta.today <= d.period.end ? meta.today : d?.period.start ?? meta.today));
  };
  const color = useMemo(() => {
    const order = d?.group_order ?? [];
    return (g: string) => PALETTE[order.indexOf(g)] ?? "var(--ink-muted)";
  }, [d]);
  const toggle = (id: string) => setOpen((s) => {
    const next = new Set(s);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const canPrev = !!d && (!d.data_range.first || d.previous_period.end >= d.data_range.first);
  const canNext = !!d && d.next_period.start <= meta.today;

  return (
    <div className="content">
      <div className="toolbar reveal spend-bar">
        <Segmented<Mode> label="Period type" value={mode} onChange={switchMode}
          options={[{ id: "cycle", label: "Salary cycle" }, { id: "month", label: "Month" }, { id: "year", label: "Year (Jan–Dec)" }, { id: "tax", label: "Tax year (Apr–Mar)" }]} />
        <div className="period-nav">
          <button className="icon-btn" disabled={!canPrev} onClick={() => d && setKey(d.previous_period.key)} aria-label="Previous period">‹</button>
          <strong className="period-label" key={key}>{d?.period.label ?? "…"}</strong>
          <button className="icon-btn" disabled={!canNext} onClick={() => d && setKey(d.next_period.key)} aria-label="Next period">›</button>
        </div>
        {d && <span className="muted small">{dateLabel(d.period.start)} – {dateLabel(d.period.end)}</span>}
      </div>

      {!d ? (data.error ? <Card><p className="error">{data.error}</p></Card> : <Skeleton h={480} />) : (
        <>
          <Headline d={d} mode={mode} color={color} />
          {d.total === 0 && d.groups.length === 0 ? (
            <Card><Empty title={`No spending recorded for ${d.period.label}`}>The data starts {d.data_range.first ? dateLabel(d.data_range.first) : "—"}. Upload older statements to see earlier periods.</Empty></Card>
          ) : (
            <>
              <GroupShare groups={d.groups} total={d.total} color={color} onPick={(g) => setOpen((s) => new Set(s).add(`g:${g}`))} />
              <div className="grid-main">
                <Card className="span-2" title="Where the money went" sub={`Groups → categories → merchants → each payment. Compared with ${d.previous_period.label}.`}>
                  <Tree d={d} open={open} toggle={toggle} color={color} openTxn={openTxn} />
                </Card>
                <NotSpending d={d} nav={nav} />
              </div>
            </>
          )}
          <RegularPayments />
          <Budgets />
          <Card title={mode === "cycle" ? "Last 12 salary cycles" : mode === "month" ? "Last 12 months" : `${d.period.label}, month by month`}
            sub={mode === "cycle" ? "Each column is one pay packet, labelled by the salary's month. Click one to open it" : "Click a month to open it"}>
            <div className="legend">
              {d.trend.groups.map((g) => <span key={g.group}><i style={{ background: color(g.group) }} />{g.group}</span>)}
            </div>
            <StackedColumns months={d.trend.months}
              series={d.trend.groups.map((g) => ({ name: g.group, color: color(g.group), values: g.values }))}
              highlight={new Set(mode === "cycle"
                ? [d.period.key.slice(1)]
                : d.trend.months.filter((m) => `${m}-01` >= d.period.start && `${m}-01` <= d.period.end))}
              onPick={(m) => setKey(mode === "cycle" ? `S${m}` : m)} />
          </Card>
          {d.trend.groups.length > 0 && (
            <Card title="Group × month" sub="Stronger shade = more spent">
              <SpendMatrix months={d.trend.months} rows={d.trend.groups.map((g) => ({ category: g.group, values: g.values }))} />
            </Card>
          )}
        </>
      )}
    </div>
  );
}

function Headline({ d, mode, color }: { d: Spending; mode: Mode; color: (g: string) => string }) {
  const top = d.groups[0];
  const monthsWithData = d.trend.totals.filter((v, i) => v > 0 && `${d.trend.months[i]}-01` >= d.period.start).length;
  const average = mode === "month" || mode === "cycle"
    ? { label: "Per day", value: d.days_elapsed ? d.total / d.days_elapsed : 0, hint: `${d.days_elapsed} days so far` }
    : { label: "Per month", value: monthsWithData ? d.total / monthsWithData : 0, hint: `${monthsWithData} months with data` };
  return (
    <section className="kpis spend-kpis" aria-label="Spending figures">
      <div className="card kpi reveal">
        <span className="kpi-label">Actual spending · {d.period.label}</span>
        <Odometer value={money(d.total, { whole: true })} className="kpi-value" />
        <Delta now={d.total} before={d.previous_total} goodWhenUp={false} vs={vsLabel(d)} />
      </div>
      <div className="card kpi reveal">
        <span className="kpi-label">{average.label}</span>
        <span className="kpi-value">{money(Math.round(average.value), { whole: true })}</span>
        <span className="kpi-hint muted small">{average.hint}</span>
      </div>
      <div className="card kpi reveal">
        <span className="kpi-label">Payments</span>
        <span className="kpi-value">{d.count}</span>
        <span className="kpi-hint muted small">{d.previous_total ? `${d.previous_period.label}: ${money(d.previous_total, { whole: true })}` : "No earlier data"}</span>
      </div>
      <div className="card kpi reveal">
        <span className="kpi-label">Biggest group</span>
        <span className="kpi-value kpi-group">{top ? <><i style={{ background: color(top.group) }} />{top.group}</> : "—"}</span>
        <span className="kpi-hint muted small">{top && d.total ? `${money(top.amount, { whole: true })} · ${Math.round((top.amount / d.total) * 100)}% of spending` : ""}</span>
      </div>
    </section>
  );
}

/** Share of spending by group: a ring split by group (arc length = share) beside a table with the
 *  exact numbers; pointing at either lights up both, clicking opens the group. */
export function GroupShare({ groups, total, color, onPick, centerLabel = "Spent", title, extra }: {
  groups: SpendGroup[]; total: number; color: (g: string) => string; onPick?: (g: string) => void;
  centerLabel?: string; title?: ReactNode; extra?: ShareExtra;
}) {
  const shown = groups.filter((g) => g.amount > 0);
  if (!total || !shown.length) return null;
  return (
    <section className="card share-card reveal" aria-label={`Share by group: ${centerLabel}`}>
      {title && <div className="comp-head share-head">{title}</div>}
      <PlainShare items={shown.map((g) => ({ id: g.group, label: g.group, amount: g.amount, color: color(g.group) }))}
        total={total} centerLabel={centerLabel} onPick={onPick} extra={extra} />
    </section>
  );
}

function Tree({ d, open, toggle, color, openTxn }: {
  d: Spending; open: Set<string>; toggle: (id: string) => void; color: (g: string) => string; openTxn: (key: string) => void;
}) {
  const max = Math.max(1, ...d.groups.map((g) => g.amount));
  return (
    <ul className="tree" role="tree">
      {d.groups.map((g, gi) => {
        const gid = `g:${g.group}`;
        return (
          <TreeNode key={g.group} id={gid} open={open.has(gid)} toggle={toggle} level={1} delay={gi * 50}
            head={<>
              <span className="tree-dot" style={{ background: color(g.group) }} />
              <span className="tree-name">{g.group}</span>
              <span className="tree-track"><span className="tree-fill" style={{ width: `${Math.max(0, g.amount / max) * 100}%`, background: color(g.group), animationDelay: `${gi * 60}ms` }} /></span>
              <span className="tree-amt">{money(g.amount, { whole: true })}<small>{d.total ? ` · ${Math.round((g.amount / d.total) * 100)}%` : ""}</small></span>
              <span className="tree-delta"><Delta now={g.amount} before={g.previous} goodWhenUp={false} vs={vsLabel(d, true)} /></span>
            </>}>
            {g.categories.map((c) => {
              const cid = `c:${g.group}:${c.category}`;
              return (
                <TreeNode key={c.category} id={cid} open={open.has(cid)} toggle={toggle} level={2}
                  head={<>
                    <span className="tree-name">{c.category}</span>
                    <span className="muted small">{c.count} payment{c.count === 1 ? "" : "s"}</span>
                    <span className="tree-amt">{money(c.amount, { whole: true })}</span>
                    <span className="tree-delta"><Delta now={c.amount} before={c.previous} goodWhenUp={false} vs={vsLabel(d, true)} /></span>
                  </>}>
                  {c.merchants.map((m) => {
                    const mid = `m:${g.group}:${c.category}:${m.merchant}`;
                    return (
                      <TreeNode key={m.merchant} id={mid} open={open.has(mid)} toggle={toggle} level={3}
                        head={<>
                          <span className="tree-name">{m.merchant}</span>
                          <span className="muted small">{m.count ? `${m.count}×` : "refund only"}</span>
                          <span className="tree-amt">{money(m.amount)}</span>
                        </>}>
                        {m.transactions.map((t) => (
                          <li key={`${t.key}-${t.amount}`} className="tree-txn">
                            <button className="tree-row" onClick={() => openTxn(t.key)}>
                              <span className="muted small">{dateLabel(t.date)}</span>
                              <span className="tree-name small">{t.counterparty ?? "—"}</span>
                              {t.refund && <span className="chip t-refund">refund</span>}
                              <span className={`tree-amt ${t.refund ? "pos" : ""}`}>{t.refund ? "+" : ""}{money(Math.abs(t.amount))}</span>
                            </button>
                          </li>
                        ))}
                      </TreeNode>
                    );
                  })}
                </TreeNode>
              );
            })}
            {g.categories.length === 0 && <li className="muted small tree-empty">Nothing this period (was {money(g.previous, { whole: true })} in the previous one).</li>}
          </TreeNode>
        );
      })}
    </ul>
  );
}

function TreeNode({ id, open, toggle, level, head, children, delay = 0 }: {
  id: string; open: boolean; toggle: (id: string) => void; level: number; head: ReactNode; children: ReactNode; delay?: number;
}) {
  return (
    <li className={`tree-node l${level} ${open ? "open" : ""}`} role="treeitem" aria-expanded={open} style={{ animationDelay: `${delay}ms` }}>
      <button className="tree-row" onClick={() => toggle(id)}>
        <span className="tree-caret" aria-hidden="true">›</span>
        {head}
      </button>
      <div className="tree-kids"><ul role="group">{open && children}</ul></div>
    </li>
  );
}

function NotSpending({ d, nav }: { d: Spending; nav: Nav }) {
  const n = d.not_spending;
  const rows: [string, number, string][] = [
    ["Income", n.income, "Salary and other real income"],
    ["Invested", n.investments, "SIPs and other investments"],
    ["To family", n.family_out, "Savings, support and loans to family"],
    ["Loans paid out", n.loans_out, "Money lent, or paid back to someone you owed"],
    ["To your other accounts", n.own_transfers, "Moved between your own accounts"],
    ["Cash withdrawn", n.cash_withdrawn, "ATM: what it was spent on isn't visible"],
    ["Loan repayments", n.loan_repayments, "EMIs, education loan"],
  ];
  return (
    <Card title="Not counted as spending" sub="Money that came in or left, kept out of the totals" className="fill-card">
      <dl className="facts spread">
        {rows.filter(([, v]) => v).map(([label, v, hint]) => (
          <div className="fact" key={label} title={hint}><dt>{label}</dt><dd>{money(v, { whole: true })}</dd></div>
        ))}
        {n.unresolved_count > 0 && (
          <div className="fact"><dt>Waiting for your answer</dt>
            <dd><button className="link" onClick={() => nav("review")}>{n.unresolved_count} {n.unresolved_count === 1 ? "item" : "items"} · {moneyShort(n.unresolved_amount)}</button></dd></div>
        )}
      </dl>
      {d.trend.months.length > 0 && <p className="muted small">{d.period.kind === "cycle" ? "Trend: the last 12 salary cycles." : `Trend covers ${monthLabel(d.trend.months[0]!)} – ${monthLabel(d.trend.months[11]!)}.`}</p>}
    </Card>
  );
}

/** What a change is measured against. A period still running is compared with the same number
 *  of days of the previous one ("vs 31 Aug–15 Sep"), a finished one with the whole of it. */
function vsLabel(d: Spending, short = false): string {
  const partial = d.previous_compared_to < d.previous_period.end;
  if (partial) return `vs ${dayLabel(d.previous_period.start)}–${dayLabel(d.previous_compared_to)}`;
  return short ? "vs previous" : `vs ${d.previous_period.label}`;
}
