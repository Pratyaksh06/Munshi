// The Overview page.
import { useEffect, useMemo, useState } from "react";
import { api, type Meta, type SalaryCycle } from "../api";
import { CategoryBars, MoneyFlow, MonthlyColumns, SpendCalendar, WeekHourMatrix } from "../charts";
import { dateLabel, dayLabel, money, moneyShort, periods, type Period } from "../format";
import { TipCard } from "../tips";
import { Card, Delta, Loaded, Odometer, Segmented, Skeleton, useLoad } from "../ui";
import { Nav, ago, banksText, coverageText } from "./common";

export function Overview({ meta, nav }: { meta: Meta; nav: Nav }) {
  // The salary cycle comes first: salary lands on the last working day, so a calendar month
  // would leave this month's pay out of this month's income.
  const cycle = useLoad(() => api.salaryCycle(), []);
  const ps = useMemo(() => {
    const base = periods(meta.today);
    const c = cycle.data?.has_salary_data ? cycle.data.current : null;
    return c ? [{ id: "cycle", label: "Salary cycle", start: c.start, end: c.end < meta.today ? c.end : meta.today }, ...base] : base;
  }, [meta.today, cycle.data]);
  const [pid, setPid] = useState(() => sessionStorage.getItem("munshi-period") ?? "cycle");
  const period: Period = ps.find((p) => p.id === pid) ?? ps[0]!;
  useEffect(() => { try { sessionStorage.setItem("munshi-period", pid); } catch { /* ignore */ } }, [pid]);

  const summary = useLoad(() => api.summary(period.start, period.end), [period.start, period.end]);
  const monthly = useLoad(() => api.monthly(6), []);

  const t = summary.data?.totals;
  // Month-aligned periods compare with the same days of the previous month(s): say which.
  const vs = summary.data ? `vs ${dayLabel(summary.data.previous_start)}–${dayLabel(summary.data.previous_end)}` : undefined;
  const p = summary.data?.previous;

  return (
    <div className="content">
      <div className="toolbar reveal">
        <Segmented label="Period" value={period.id} onChange={setPid} options={ps.map((x) => ({ id: x.id, label: x.label }))} />
        <span className="muted small">{dateLabel(period.start)} – {dateLabel(period.end)}</span>
      </div>

      {summary.error && <p className="error">{summary.error}</p>}

      {t && t.unresolved_count > 0 && (
        <button className="banner reveal" onClick={() => nav("review")}>
          <span className="banner-dot" aria-hidden="true" />
          <span><strong>{t.unresolved_count} {t.unresolved_count === 1 ? "transaction" : "transactions"} in this period {t.unresolved_count === 1 ? "needs" : "need"} your input.</strong>{" "}
            {t.unresolved_in + t.unresolved_out > 0
              ? <>Not in any total yet: {t.unresolved_in > 0 && <strong>{money(t.unresolved_in, { whole: true })} in</strong>}{t.unresolved_in > 0 && t.unresolved_out > 0 && " and "}{t.unresolved_out > 0 && <strong>{money(t.unresolved_out, { whole: true })} out</strong>}.</>
              : "Answer them to make the numbers final."}</span>
          <span className="banner-cta">Review →</span>
        </button>
      )}

      <FreshnessStrip nav={nav} />

      <SalaryCycleCard nav={nav} today={meta.today} />

      {summary.data && (
        <p className="coverage-chip reveal">
          <span className="chip">{banksText(summary.data.coverage.institutions)}</span>
          <span className="muted small">{coverageText(summary.data.coverage)} Accounts and cards Munshi has no source for aren't included in these figures.</span>
        </p>
      )}

      <section className="kpis six" aria-label="Key figures">
        {!t || !p ? Array.from({ length: 6 }, (_, i) => <Skeleton key={i} h={108} />) : (
          <>
            <Kpi vs={vs} label="Income" value={t.income} before={p.income} goodWhenUp hint="Salary and other real income" />
            <Kpi vs={vs} label="Actual spending" value={t.expenses} before={p.expenses} goodWhenUp={false} hint="Excludes family transfers, investments, own transfers, cash" />
            <Kpi vs={vs} label="Invested" value={t.investments} before={p.investments} goodWhenUp hint="SIPs and other investments" />
            {t.family_out - t.family_in >= 0 ? (
              <Kpi vs={vs} label="To family (net)" value={t.family_out - t.family_in} before={p.family_out - p.family_in} goodWhenUp={false} neutral hint={`Sent ${moneyShort(t.family_out)} · received ${moneyShort(t.family_in)}`} />
            ) : (
              <Kpi vs={vs} label="From family (net)" value={t.family_in - t.family_out} before={p.family_in - p.family_out} goodWhenUp neutral hint={`Received ${moneyShort(t.family_in)} · sent ${moneyShort(t.family_out)}`} />
            )}
            <Kpi vs={vs} label="Net cash flow" value={t.net_cash_flow} before={p.net_cash_flow} goodWhenUp signed hint="Change in your tracked bank balance" />
            <Kpi vs={vs} label="Income invested" value={null} rate={t.invested_rate ?? null}
              hint={`Left after spending: ${moneyShort(t.income - t.expenses)}. Money sent to family isn't counted as saved`} />
          </>
        )}
      </section>

      <TipCard nav={nav} />

      <div className="grid-main">
        <Card title="Where your money went" sub="Everything that came in, and where it went. Click a row to open it." className="span-2">
          {t ? <MoneyFlow totals={t} onOpen={(page) => nav(page)} /> : <Skeleton h={340} />}
        </Card>

        <Card title="Spending by category" sub="Click a category to see its transactions" >
          {t ? <CategoryBars rows={t.by_category} total={t.expenses} onPick={(c) => nav("transactions", { category: c, start: period.start, end: period.end })} /> : <Skeleton h={260} />}
        </Card>

        <Card title="Insights" sub="Facts from your data, not financial advice" className="span-all">
          {summary.data ? (
            summary.data.insights.length ? (
              <ul className="insights wide">
                {summary.data.insights.map((i, idx) => (
                  <li key={idx} className={`insight ${i.tone}`} style={{ animationDelay: `${idx * 70}ms` }}>
                    <span className="insight-mark" aria-hidden="true">{i.tone === "attention" ? "!" : i.tone === "positive" ? "✓" : "i"}</span>
                    <div><strong>{i.title}</strong><p className="muted small">{i.detail}</p></div>
                  </li>
                ))}
              </ul>
            ) : <p className="muted">Nothing notable in this period.</p>
          ) : <Skeleton h={260} />}
        </Card>

        <Card title="Income vs spending" sub="Last 6 months" className="span-2">
          <Loaded state={monthly} h={240}>{(d) => <MonthlyColumns rows={d.months} />}</Loaded>
        </Card>

        <Card title="Daily spending">
          {summary.data ? <SpendCalendar start={period.start} end={period.end} days={summary.data.daily_spend} /> : <Skeleton h={160} />}
        </Card>

        <Card title="Top merchants & payees" className="span-all">
          {summary.data ? (
            <ol className="toplist spread">
              {summary.data.top_merchants.map((m, i) => (
                <li key={m.name} style={{ animationDelay: `${i * 50}ms` }}>
                  <span className="rank">{i + 1}</span>
                  <button className="link" onClick={() => nav("transactions", { q: m.name, start: period.start, end: period.end })}>{m.name}</button>
                  <span className="muted small">{m.count}×</span>
                  <strong>{money(m.amount, { whole: true })}</strong>
                </li>
              ))}
              {!summary.data.top_merchants.length && <p className="muted">No spending yet.</p>}
            </ol>
          ) : <Skeleton h={260} />}
        </Card>

        <Card title="When you spend" sub="Card payments with exact times" className="span-all">
          {summary.data ? <WeekHourMatrix grid={summary.data.weekday_hour} /> : <Skeleton h={140} />}
        </Card>
      </div>

      {summary.data?.coverage.last_alert && (
        <p className="muted small footnote">
          Built from your alerts and uploaded statements, {dateLabel(summary.data.coverage.first_alert!)} to {dateLabel(summary.data.coverage.last_alert, true)}.
          A transaction with neither an alert nor a statement row isn't visible to the app.
        </p>
      )}
    </div>
  );
}

/** Spending measured per pay packet: from the salary credit (last working day of the month) to
 *  the day before the next one. Right after a credit, the cycle that just closed is the news. */

function SalaryCycleCard({ nav, today }: { nav: Nav; today: string }) {
  const c = useLoad(() => api.salaryCycle(), []);
  const d = c.data;
  if (!d || !d.has_salary_data) return null;
  const day = (iso: string) => dateLabel(`${iso}T12:00:00+05:30`);
  const open = (key: string) => nav("spending", { period: key });
  const overdue = d.next_salary_expected !== null && d.next_salary_expected <= today;
  return (
    <section className={`card salary-card reveal ${d.just_closed ? "fresh" : ""}`} aria-label="Salary cycle">
      {d.just_closed && d.salary ? (
        <div className="salary-main">
          <span className="kpi-label">Salary credited {day(d.salary.date)} · {money(d.salary.amount, { whole: true })}</span>
          <strong className="salary-figure">Last cycle's spending: {money(d.previous_spent, { whole: true })}</strong>
          <span className="muted small">{day(d.previous.start)} – {day(d.previous.end)}, salary to salary. Family transfers, investments and loans are not counted.</span>
        </div>
      ) : (
        <div className="salary-main">
          <span className="kpi-label">Salary cycle · day {d.days_in} of {d.days_total}{d.salary ? ` · since ${day(d.salary.date)}` : ""}</span>
          <strong className="salary-figure">Spent {money(d.spent_so_far, { whole: true })} so far</strong>
          <span className="salary-progress" role="img" aria-label={`Day ${d.days_in} of ${d.days_total}`}><i style={{ width: `${Math.min(100, (d.days_in / Math.max(1, d.days_total)) * 100)}%` }} /></span>
          <Pace d={d} />
          <span className="muted small">
            Last cycle: {money(d.previous_spent, { whole: true })} ({day(d.previous.start)} – {day(d.previous.end)}).
            {d.next_salary_expected && (overdue
              ? ` Salary was expected ${day(d.next_salary_expected)} and isn't in the data yet.`
              : ` Next salary expected ${day(d.next_salary_expected)}.`)}
          </span>
        </div>
      )}
      <div className="row-actions">
        <button className="btn ghost sm" onClick={() => open(d.just_closed ? d.previous.key : d.current.key)}>Where it went →</button>
        {!d.just_closed && <button className="link small" onClick={() => open(d.previous.key)}>Last cycle</button>}
      </div>
    </section>
  );
}

function Kpi({ label, value, before, goodWhenUp, hint, signed, neutral, rate, vs }: {
  label: string; value: number | null; before?: number; goodWhenUp?: boolean; hint: string;
  signed?: boolean; neutral?: boolean; rate?: number | null; vs?: string;
}) {
  const text = value === null
    ? (rate === null || rate === undefined ? "—" : `${Math.round(rate * 100)}%`)
    : money(value, { whole: true, sign: signed });
  return (
    <div className="card kpi reveal" title={hint}>
      <span className="kpi-label">{label}</span>
      <Odometer value={text} className="kpi-value" />
      {value !== null && before !== undefined && !neutral && <Delta now={value} before={before} goodWhenUp={!!goodWhenUp} vs={vs} />}
      <span className="kpi-hint muted small">{hint}</span>
    </div>
  );
}

/** How current the numbers are, so a stopped import or failed backup can't hide. */
function FreshnessStrip({ nav }: { nav: Nav }) {
  const f = useLoad(() => api.freshness(), []);
  const d = f.data;
  if (!d) return null;
  const hours = (iso: string | null) => (iso ? (Date.now() - Date.parse(iso)) / 3_600_000 : Infinity);
  const staleAlerts = hours(d.latest_alert) > 12; // imports run every 5 hours
  const backupBad = d.backup.failed || d.backup.restore_ok === false || hours(d.backup.at) > 48;
  const warnings = d.warnings ?? []; // absent until the server is restarted on the new code
  return (
    <div className={`fresh-strip reveal ${staleAlerts || backupBad || warnings.length ? "warn" : ""}`} role="status">
      {warnings.length > 0 && (
        <ul className="fresh-warnings">
          {warnings.map((w) => <li key={w} className="bad">{w}</li>)}
        </ul>
      )}
      <span className={staleAlerts ? "bad" : ""}>Latest bank alert: {d.latest_alert ? ago(d.latest_alert) : "none yet"}</span>
      {d.latest_sms && <span>Latest SMS: {ago(d.latest_sms)}</span>}
      <button className="link" onClick={() => nav("statements")}>{d.statements_until ? `Statements up to ${dateLabel(d.statements_until)}` : "No statements yet"}</button>
      <span className={backupBad ? "bad" : ""}>
        Backup: {d.backup.at ? ago(d.backup.at) : "none yet"}
        {d.backup.restore_ok === true && " · restore test passed"}
        {(d.backup.restore_ok === false || d.backup.failed) && " · last backup job failed"}
      </span>
    </div>
  );
}

/** Anchoring on your own last cycle: a daily figure is easier to feel than a monthly total. */
function Pace({ d }: { d: SalaryCycle }) {
  if (!d.previous_spent) return null;
  const daysLeft = Math.max(1, d.days_total - d.days_in + 1);
  const left = d.previous_spent - d.spent_so_far;
  if (left <= 0) {
    return <span className="pace over">Already <strong>{money(-left, { whole: true })}</strong> past last cycle's total, with {daysLeft} days to go.</span>;
  }
  return <span className="pace"><strong>{money(left / daysLeft, { whole: true })}/day</strong> for the next {daysLeft} days keeps you at last cycle's pace.</span>;
}
