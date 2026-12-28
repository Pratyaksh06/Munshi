// Hand-built SVG charts. Colours come from CSS tokens (validated reference palette); text
// always uses text tokens, never series colours. Every chart has a hover tooltip and the
// values are also reachable in tables elsewhere in the app.

import { useId, useMemo, useState } from "react";
import type { MonthRow, Totals } from "./api";
import { money, moneyShort, monthLabel } from "./format";
import { PlainShare } from "./shares";
import { Tooltip, useTip } from "./ui";

/** The numbers behind a chart as a real table, for keyboard and screen-reader users. */
export function ChartTable({ caption, head, rows }: { caption: string; head: string[]; rows: string[][] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  if (!rows.length) return null;
  return (
    <div className="chart-table">
      <button className="link small" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        {open ? "Hide table" : "Show as table"}
      </button>
      {open && (
        <div id={id} className="table-wrap">
          <table className="table">
            <caption className="sr-only">{caption}</caption>
            <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>{r.map((c, j) => (j === 0 ? <th key={j} scope="row">{c}</th> : <td key={j}>{c}</td>))}</tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- monthly columns

export function MonthlyColumns({ rows }: { rows: MonthRow[] }) {
  const { tip, show, hide } = useTip();
  const bars = BARS;
  const W = 640;
  const H = 240;
  const pad = { l: 52, r: 8, t: 12, b: 28 };
  const max = Math.max(1, ...rows.flatMap((r) => [r.income, r.expenses]));
  const nice = niceMax(max);
  const plotH = H - pad.t - pad.b;
  const band = (W - pad.l - pad.r) / Math.max(rows.length, 1);
  const barW = Math.min(bars.w, band / 3);
  const y = (v: number) => pad.t + plotH - (v / nice) * plotH;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * nice);
  const series = [
    { key: "income" as const, label: "Income", color: "var(--s-blue)" },
    { key: "expenses" as const, label: "Actual spending", color: "var(--s-orange)" },
  ];
  return (
    <div>
      <div className="legend">
        {series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Income and spending by month">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} className="grid" />
            <text x={pad.l - 8} y={y(t)} className="axis" textAnchor="end" dominantBaseline="middle">{moneyShort(t)}</text>
          </g>
        ))}
        {rows.map((r, i) => {
          const cx = pad.l + band * i + band / 2;
          return (
            <g key={r.month}
              onMouseMove={(e) => show(e, (
                <div><strong>{monthLabel(r.month)}</strong>
                  <div>Income {money(r.income, { whole: true })}</div>
                  <div>Spending {money(r.expenses, { whole: true })}</div>
                  {r.investments > 0 && <div className="muted">Invested {money(r.investments, { whole: true })}</div>}
                </div>))}
              onMouseLeave={hide}>
              <rect x={cx - band / 2} y={pad.t} width={band} height={plotH} fill="transparent" />
              {series.map((s, si) => {
                const v = r[s.key];
                const h = Math.max(0, plotH - (y(v) - pad.t));
                const x = cx + (si === 0 ? -barW - 1 : 1);
                return (
                  <path key={s.key} className="col-grow" style={{ animationDelay: `${i * 70 + si * 40}ms` }}
                    d={roundedTop(x, y(v), barW, h, Math.min(bars.r, h))} fill={s.color} />
                );
              })}
              <text x={cx} y={H - 8} className="axis" textAnchor="middle">{monthLabel(r.month)}</text>
            </g>
          );
        })}
        <line x1={pad.l} x2={W - pad.r} y1={y(0)} y2={y(0)} className="baseline" />
      </svg>
      <Tooltip tip={tip} />
    </div>
  );
}

/** Column shape: corner radius and width. */
const BARS = { r: 0, w: 7, stacked: 16 };

function roundedTop(x: number, y: number, w: number, h: number, r: number) {
  if (h <= 0) return "";
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

function niceMax(v: number) {
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * exp >= v) return m * exp;
  return 10 * exp;
}

// ---------------------------------------------------------------- category bars

export function CategoryBars({ rows, total, onPick }: { rows: { category: string; amount: number }[]; total: number; onPick?: (c: string) => void }) {
  const max = Math.max(1, ...rows.map((r) => r.amount));
  if (!rows.length) return <p className="muted">No spending in this period.</p>;
  return (
    <ul className="barlist">
      {rows.map((r, i) => (
        <li key={r.category}>
          <button className="barlist-row" onClick={() => onPick?.(r.category)} title={`Show ${r.category} transactions`}>
            <span className="barlist-label">{r.category}</span>
            <span className="barlist-track">
              <span className="barlist-fill" style={{ width: `${(r.amount / max) * 100}%`, animationDelay: `${i * 60}ms` }} />
            </span>
            <span className="barlist-value">{money(r.amount, { whole: true })}<small>{total ? ` · ${Math.round((r.amount / total) * 100)}%` : ""}</small></span>
          </button>
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- heat cells (calendar + matrix)

const RAMP = ["var(--seq-1)", "var(--seq-2)", "var(--seq-3)", "var(--seq-4)", "var(--seq-5)"];

function binOf(v: number, max: number) {
  if (v <= 0) return -1;
  return Math.min(RAMP.length - 1, Math.floor((v / max) * RAMP.length));
}

export function SpendCalendar({ start, end, days }: { start: string; end: string; days: { date: string; amount: number }[] }) {
  const { tip, show, hide } = useTip();
  const byDate = new Map(days.map((d) => [d.date, d.amount]));
  const max = Math.max(1, ...days.map((d) => d.amount));
  const s = new Date(`${start}T00:00:00Z`);
  const e = new Date(`${end}T00:00:00Z`);
  const cells: { date: string; amount: number; col: number; row: number }[] = [];
  const offset = (s.getUTCDay() + 6) % 7; // Monday-first
  for (let d = new Date(s), i = 0; d <= e; d.setUTCDate(d.getUTCDate() + 1), i++) {
    const iso = d.toISOString().slice(0, 10);
    const idx = i + offset;
    cells.push({ date: iso, amount: byDate.get(iso) ?? 0, col: Math.floor(idx / 7), row: idx % 7 });
  }
  const cols = Math.max(1, ...cells.map((c) => c.col + 1));
  const size = 16;
  const g = 3;
  return (
    <div className="calendar">
      <svg viewBox={`0 0 ${cols * (size + g) + 28} ${7 * (size + g)}`} className="chart cal" role="img" aria-label="Spending per day"
        style={{ maxWidth: (cols * (size + g) + 28) * 1.6 }}>
        {["M", "", "W", "", "F", "", "S"].map((l, i) => (
          <text key={i} x={10} y={i * (size + g) + size / 2} className="axis" textAnchor="middle" dominantBaseline="middle">{l}</text>
        ))}
        {cells.map((c) => {
          const b = binOf(c.amount, max);
          return (
            <rect key={c.date} x={24 + c.col * (size + g)} y={c.row * (size + g)} width={size} height={size} rx={4}
              className="cell-pop" style={{ animationDelay: `${(c.col + c.row) * 18}ms` }}
              fill={b < 0 ? "var(--cell-empty)" : RAMP[b]}
              onMouseMove={(ev) => show(ev, <div><strong>{new Date(`${c.date}T00:00:00Z`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" })}</strong><div>{c.amount ? money(c.amount, { whole: true }) : "No spending"}</div></div>)}
              onMouseLeave={hide} />
          );
        })}
      </svg>
      <div className="ramp-legend"><span className="muted small">Less</span>{RAMP.map((r) => <i key={r} style={{ background: r }} />)}<span className="muted small">More</span></div>
      <Tooltip tip={tip} />
      <ChartTable caption="Spending per day" head={["Day", "Spending"]}
        rows={cells.filter((c) => c.amount > 0).map((c) => [
          new Date(`${c.date}T00:00:00Z`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }),
          money(c.amount, { whole: true }),
        ])} />
    </div>
  );
}

export function SpendMatrix({ months, rows }: { months: string[]; rows: { category: string; values: number[] }[] }) {
  const { tip, show, hide } = useTip();
  const max = Math.max(1, ...rows.flatMap((r) => r.values));
  if (!rows.length) return <p className="muted">No spending yet.</p>;
  return (
    <div className="matrix-wrap">
      <table className="matrix">
        <thead>
          <tr><th scope="col">Category</th>{months.map((m) => <th key={m} scope="col">{monthLabel(m)}</th>)}<th scope="col">Total</th></tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={r.category}>
              <th scope="row">{r.category}</th>
              {r.values.map((v, ci) => {
                const b = binOf(v, max);
                return (
                  <td key={ci}
                    onMouseMove={(e) => show(e, <div><strong>{r.category}</strong><div>{monthLabel(months[ci]!)}: {money(v, { whole: true })}</div></div>)}
                    onMouseLeave={hide}>
                    <span className={`mcell cell-pop ${b >= 3 ? "dark" : ""}`} style={{ background: b < 0 ? "var(--cell-empty)" : RAMP[b], animationDelay: `${(ri + ci) * 30}ms` }}>
                      {v ? moneyShort(v) : ""}
                    </span>
                  </td>
                );
              })}
              <td className="mtotal">{moneyShort(r.values.reduce((a, b) => a + b, 0))}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <Tooltip tip={tip} />
    </div>
  );
}

// ---------------------------------------------------------------- when you spend

export function WeekHourMatrix({ grid }: { grid: number[][] }) {
  const { tip, show, hide } = useTip();
  const max = Math.max(1, ...grid.flat());
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const size = 17;
  const g = 3;
  if (!grid.flat().some(Boolean)) return <p className="muted small">Needs card payments with exact times.</p>;
  const slots = grid.flatMap((row, r) => row.map((v, h) => ({ v, label: `${days[r]} ${String(h).padStart(2, "0")}:00` }))).filter((c) => c.v > 0);
  const busiest = [...slots].sort((a, b) => b.v - a.v).slice(0, 5);
  const sum = slots.reduce((a, c) => a + c.v, 0);
  return (
    <div className="heat-split">
      <div className="heat-main">
      <svg viewBox={`0 0 ${36 + 24 * (size + g)} ${7 * (size + g) + 22}`} className="chart" role="img" aria-label="Spending by weekday and hour">
        {days.map((d, r) => <text key={d} x={30} y={r * (size + g) + size / 2} className="axis axis-lg" textAnchor="end" dominantBaseline="middle">{d}</text>)}
        {grid.map((row, r) => row.map((v, h) => {
          const b = binOf(v, max);
          return (
            <rect key={`${r}-${h}`} x={36 + h * (size + g)} y={r * (size + g)} width={size} height={size} rx={3}
              className="cell-pop" style={{ animationDelay: `${(r + h) * 10}ms` }}
              fill={b < 0 ? "var(--cell-empty)" : RAMP[b]}
              onMouseMove={(e) => show(e, <div><strong>{days[r]} {String(h).padStart(2, "0")}:00</strong><div>{v ? money(v, { whole: true }) : "—"}</div></div>)}
              onMouseLeave={hide} />
          );
        }))}
        {[0, 6, 12, 18, 23].map((h) => <text key={h} x={36 + h * (size + g) + size / 2} y={7 * (size + g) + 14} className="axis axis-lg" textAnchor="middle">{h}</text>)}
      </svg>
      <Tooltip tip={tip} />
      </div>
      <div className="heat-side">
        <h3>Busiest times</h3>
        <ol className="toplist">
          {busiest.map((c, i) => (
            <li key={c.label}>
              <span className="rank">{i + 1}</span>
              <span>{c.label}</span>
              <span className="muted small">{Math.round((c.v / sum) * 100)}%</span>
              <strong>{money(c.v, { whole: true })}</strong>
            </li>
          ))}
        </ol>
        <ChartTable caption="Card spending by weekday and hour" head={["When", "Spending"]}
          rows={slots.map((c) => [c.label, money(c.v, { whole: true })])} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- stacked monthly columns

export interface StackSeries { name: string; color: string; values: number[] }

/** Monthly columns stacked by series (e.g. spending groups). Highlighted months are solid,
 *  the rest faded; clicking a column picks that month. */
export function StackedColumns({ months, series, highlight, onPick }: {
  months: string[]; series: StackSeries[]; highlight: Set<string>; onPick?: (month: string) => void;
}) {
  const { tip, show, hide } = useTip();
  const bars = BARS;
  const W = 680;
  const H = 250;
  const pad = { l: 52, r: 8, t: 12, b: 28 };
  const totals = months.map((_, i) => series.reduce((a, s) => a + Math.max(0, s.values[i] ?? 0), 0));
  const nice = niceMax(Math.max(1, ...totals));
  const plotH = H - pad.t - pad.b;
  const band = (W - pad.l - pad.r) / Math.max(months.length, 1);
  const barW = Math.min(bars.stacked, band * 0.62);
  const y = (v: number) => pad.t + plotH - (v / nice) * plotH;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * nice);
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="chart" role="img" aria-label="Spending by group, month by month">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} className="grid" />
            <text x={pad.l - 8} y={y(t)} className="axis" textAnchor="end" dominantBaseline="middle">{moneyShort(t)}</text>
          </g>
        ))}
        {months.map((m, i) => {
          const cx = pad.l + band * i + band / 2;
          const on = highlight.has(m);
          let acc = 0;
          const parts = series
            .map((s) => ({ s, v: Math.max(0, s.values[i] ?? 0) }))
            .filter((p) => p.v > 0);
          return (
            <g key={m} className={`stack-col ${on ? "on" : ""} ${onPick ? "pickable" : ""}`}
              onClick={() => onPick?.(m)}
              onMouseMove={(e) => show(e, (
                <div><strong>{monthLabel(m)} · {money(totals[i]!, { whole: true })}</strong>
                  {[...parts].reverse().map((p) => <div key={p.s.name}><i className="tip-dot" style={{ background: p.s.color }} />{p.s.name} {money(p.v, { whole: true })}</div>)}
                </div>))}
              onMouseLeave={hide}>
              <rect x={cx - band / 2} y={pad.t} width={band} height={plotH} fill="transparent" />
              {parts.map((p, pi) => {
                const top = y(acc + p.v);
                const h = y(acc) - top;
                acc += p.v;
                const last = pi === parts.length - 1;
                return (
                  <path key={p.s.name} className="stack-seg" style={{ animationDelay: `${i * 45 + pi * 25}ms` }}
                    d={last ? roundedTop(cx - barW / 2, top, barW, h, Math.min(bars.r, h)) : `M${cx - barW / 2},${top} h${barW} v${h} h${-barW} Z`}
                    fill={p.s.color} />
                );
              })}
              <text x={cx} y={H - 8} className={`axis ${on ? "axis-on" : ""}`} textAnchor="middle">{monthLabel(m)}</text>
            </g>
          );
        })}
        <line x1={pad.l} x2={W - pad.r} y1={y(0)} y2={y(0)} className="baseline" />
      </svg>
      <Tooltip tip={tip} />
    </div>
  );
}

// ---------------------------------------------------------------- money flow


interface Slice { id: string; label: string; amount: number; color: string; hint: string; to?: string }

/** Where the money came from and went, as a few big buckets in a fixed colour order (colour
 *  follows the bucket, never its rank; this order passes the palette validator in both themes).
 *  "Kept" is income that didn't leave; if more left than came in, "From earlier balance" makes
 *  up the difference on the way in, so both sides always add up to the same total. */
export function moneySlices(t: Totals): { inflow: Slice[]; outflow: Slice[]; base: number; fromBalance: number } {
  const income = t.income_by_category.filter((c) => c.amount > 0);
  const inflow: Slice[] = [
    ...income.map((c, i) => ({ id: `in-${c.category}`, label: c.category, amount: c.amount, color: ["var(--seq-5)", "var(--seq-4)", "var(--seq-3)", "var(--seq-2)"][Math.min(i, 3)]!, hint: "income" })),
    ...(t.family_in > 0 ? [{ id: "in-family", label: "From family", amount: t.family_in, color: "var(--s-violet)", hint: "money back from family" }] : []),
    ...(t.loans_in > 0 ? [{ id: "in-loans", label: "Loans received", amount: t.loans_in, color: "var(--s-red)", hint: "repaid to you, or borrowed" }] : []),
  ];
  const outflow: Slice[] = [
    { id: "spending", label: "Spending", amount: t.expenses, color: "var(--s-orange)", hint: "actual spending", to: "spending" },
    { id: "family", label: "To family", amount: t.family_out, color: "var(--s-violet)", hint: "savings, support and loans", to: "family" },
    { id: "loans", label: "Loans", amount: t.loans_out + t.loan_repayments, color: "var(--s-red)", hint: "lent, repaid or EMIs", to: "family" },
    { id: "invested", label: "Invested", amount: Math.max(0, t.investments), color: "var(--s-green)", hint: "SIPs and deposits", to: "assets" },
    { id: "own", label: "Own accounts", amount: t.own_transfers, color: "var(--s-magenta)", hint: "moved to your other accounts" },
    { id: "cash", label: "Cash", amount: t.cash_withdrawn, color: "var(--s-yellow)", hint: "ATM withdrawals" },
  ].filter((s) => s.amount > 0);
  const totalIn = inflow.reduce((s, x) => s + x.amount, 0);
  const totalOut = outflow.reduce((s, x) => s + x.amount, 0);
  if (totalIn > totalOut) outflow.push({ id: "kept", label: "Kept", amount: totalIn - totalOut, color: "var(--s-aqua)", hint: "stayed in your accounts" });
  const fromBalance = Math.max(0, totalOut - totalIn);
  if (fromBalance) inflow.push({ id: "in-balance", label: "From earlier balance", amount: fromBalance, color: "var(--ink-muted)", hint: "more went out than came in" });
  return { inflow, outflow, base: Math.max(totalIn, totalOut), fromBalance };
}


/** Money in and out: income at the centre of a sentence, and where it went as a ring beside a table.
 *  Pointing at a row lights up both; clicking a row opens its page. */
export function MoneyFlow({ totals, onOpen }: { totals: Totals; onOpen?: (page: string) => void }) {
  const { inflow, outflow, base } = useMemo(() => moneySlices(totals), [totals]);
  if (!base) return <p className="muted">No money moved in this period yet.</p>;

  const income = inflow.filter((s) => s.id !== "in-balance");
  const totalIn = income.reduce((s, x) => s + x.amount, 0);
  const kept = outflow.find((s) => s.id === "kept");
  const petals = [...outflow].sort((a, b) => b.amount - a.amount);
  const pct = (v: number) => (totalIn ? `${Math.round((v / totalIn) * 100)}%` : "");

  const sentence = (
    <p className="rg-lede">
      <strong>{money(totalIn, { whole: true })}</strong> came in.{" "}
      {kept
        ? <><strong className="pos">{money(kept.amount, { whole: true })}</strong> ({pct(kept.amount)}) is still with you.</>
        : <><strong className="neg">{money(base - totalIn, { whole: true })}</strong> more went out than came in, from your earlier balance.</>}
    </p>
  );
  return (
    <div className="rg rg-plain">
      {sentence}
      <PlainShare
        items={petals.map((s) => ({ id: s.id, label: s.id === "kept" ? "Still with you" : s.label, amount: s.amount, color: s.color, sign: s.id === "kept" ? "" : "−" }))}
        total={totalIn || base} centerLabel="Came in" centerValue={totalIn}
        onPick={(id) => { const to = petals.find((s) => s.id === id)?.to; if (to) onOpen?.(to); }}
        foot={`Came in from ${inflow.map((s) => `${s.label} ${moneyShort(s.amount)}`).join(", ")}.`} />
    </div>
  );
}
