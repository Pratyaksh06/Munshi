// Reports and the accountant's pack.
import { useState } from "react";
import { api, exportUrls, type Meta } from "../api";
import { SpendMatrix } from "../charts";
import { money, monthLabel } from "../format";
import { Card, Segmented, Skeleton, useLoad } from "../ui";

function CaPack({ today }: { today: string }) {
  const [y, m] = today.split("-").map(Number) as [number, number];
  const current = m >= 4 ? y : y - 1;
  const [year, setYear] = useState(current);
  return (
    <span className="row-actions">
      <select aria-label="Tax year" value={year} onChange={(e) => setYear(Number(e.target.value))}>
        {[current, current - 1].map((v) => <option key={v} value={v}>Tax year {v}-{String(v + 1).slice(2)}</option>)}
      </select>
      <a className="btn ghost" href={exportUrls.caPack(year)} download title="CSV files for your CA: income by head, investments, loan repayments, family flows, statement checks">CA pack (zip)</a>
    </span>
  );
}

export function Reports({ meta }: { meta: Meta }) {
  const [months, setMonths] = useState<"3" | "6" | "12">("6");
  const m = useLoad(() => api.monthly(Number(months)), [months]);
  return (
    <div className="content">
      <div className="toolbar reveal">
        <Segmented label="Months" value={months} onChange={setMonths} options={[{ id: "3", label: "3 months" }, { id: "6", label: "6 months" }, { id: "12", label: "12 months" }]} />
        <span className="row-actions">
          <a className="btn ghost" href={exportUrls.transactionsCsv({})} download>Export all transactions (CSV)</a>
          <a className="btn ghost" href={exportUrls.everything} download title="People, accounts, rules, your answers, transactions and statement summaries">Export everything (JSON)</a>
          <CaPack today={meta.today} />
        </span>
      </div>
      <Card title="Spending matrix" sub="Category × month. Stronger shade = more">
        {m.data ? <SpendMatrix months={m.data.matrix.months} rows={m.data.matrix.rows} /> : <Skeleton h={260} />}
      </Card>
      <Card title="Monthly summary">
        {m.data ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Month</th><th>Income</th><th>Spending</th><th>Invested</th><th>To family</th><th>From family</th><th>Cash</th></tr></thead>
              <tbody>
                {m.data.months.map((r) => (
                  <tr key={r.month}>
                    <th scope="row">{monthLabel(r.month)}</th>
                    <td>{money(r.income, { whole: true })}</td><td>{money(r.expenses, { whole: true })}</td>
                    <td>{money(r.investments, { whole: true })}</td><td>{money(r.family_out, { whole: true })}</td>
                    <td>{money(r.family_in, { whole: true })}</td><td>{money(r.cash_withdrawn, { whole: true })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Skeleton h={200} />}
      </Card>
    </div>
  );
}

// ================================================================ sources

/** Banks and formats Munshi can read, including any you added yourself. */
