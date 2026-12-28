// Regular payments: what repeats at a steady rhythm (rent, SIPs, EMIs, subscriptions), when the next
// one is due, and what needs a look (late, stopped, a changed price). Read from your own history.
import { api, type RegularPayment } from "./api";
import { dateLabel, money } from "./format";
import { Card, useLoad } from "./ui";

const RHYTHM: Record<string, string> = {
  weekly: "Every week", fortnightly: "Every 2 weeks", monthly: "Every month", quarterly: "Every 3 months", yearly: "Every year",
};

export function statusText(r: RegularPayment): string {
  if (r.status === "stopped") return "Seems to have stopped";
  if (r.status === "late") return `Was due ${dateLabel(r.next_due)}`;
  return `Next ${dateLabel(r.next_due)}`;
}

export function RegularPayments() {
  const d = useLoad(() => api.regularPayments(), []);
  const items = d.data?.items ?? [];
  if (d.data && items.length === 0) return null;
  return (
    <Card title="Regular payments" sub={d.data ? `About ${money(d.data.monthly_total, { whole: true })} a month goes to payments that repeat. Found from your own history.` : undefined}>
      {!d.data ? <p className="muted small">{d.error ?? "Loading…"}</p> : (
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Payee</th><th>Rhythm</th><th className="num">Amount</th><th>When</th></tr></thead>
            <tbody>
              {items.map((r) => (
                <tr key={`${r.payee}-${r.currency}`}>
                  <td><strong>{r.payee}</strong>{r.category && <span className="muted small"> · {r.category}</span>}</td>
                  <td>{RHYTHM[r.cadence] ?? r.cadence}<span className="muted small"> · {r.payments} payments</span></td>
                  <td className="num">
                    {money(r.last_amount)}
                    {r.previous_amount !== null && <span className="chip t-unclassified">was {money(r.previous_amount)}</span>}
                    {r.previous_amount === null && !r.fixed_amount && <span className="muted small"> · varies</span>}
                  </td>
                  <td>{r.status === "on_time" ? statusText(r) : <span className="chip t-unclassified">{statusText(r)}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
