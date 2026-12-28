// Monthly budgets: a limit per spending category (or for everything), this month's progress,
// and a straight-line projection to month end. Plain arithmetic on the ledger.
import { useState, type FormEvent } from "react";
import { api, type BudgetRow } from "./api";
import { getCurrency, money, toMinor } from "./format";
import { Card, useLoad, useRefresh } from "./ui";

const STATUS: Record<BudgetRow["status"], string> = {
  ok: "On track",
  on_track_to_exceed: "On pace to pass the limit",
  over: "Over the limit",
};

export function Budgets() {
  const { bump } = useRefresh();
  const b = useLoad(() => api.budgets(), []);
  const [category, setCategory] = useState("Total");
  const [limit, setLimit] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(ev: FormEvent) {
    ev.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api.setBudget(category, toMinor(limit));
      setLimit(""); b.reload(); bump();
    } catch (e) { setErr(e instanceof Error ? e.message : "Failed"); } finally { setBusy(false); }
  }

  const rows = b.data?.items ?? [];
  return (
    <Card title="Monthly budgets" sub="A limit for this month, per category or for everything. Compared with spending so far, and a straight-line projection to month end.">
      {rows.length === 0 && <p className="muted small">No budgets yet. Pick a category and a monthly limit below.</p>}
      <ul className="budget-list">
        {rows.map((r) => (
          <li key={r.id} className={`budget ${r.status}`}>
            <div className="budget-head">
              <strong>{r.category === "Total" ? "All spending" : r.category}</strong>
              <span>{money(r.spent, { whole: true })} of {money(r.limit, { whole: true })}</span>
            </div>
            <div className="budget-bar" role="img" aria-label={`${r.pct ?? 0}% of the limit used`}>
              <i style={{ width: `${Math.min(r.pct ?? 0, 100)}%` }} />
            </div>
            <p className="muted small">
              {STATUS[r.status]}
              {r.status === "on_track_to_exceed" && ` · heading for ${money(r.projected, { whole: true })}`}
              {" · "}
              <button className="link small" onClick={() => void api.deleteBudget(r.id).then(() => { b.reload(); bump(); })}>Remove</button>
            </p>
          </li>
        ))}
      </ul>
      <form className="form-grid" onSubmit={(ev) => void save(ev)}>
        <label>Category
          <select value={category} onChange={(e) => setCategory(e.target.value)}>
            {(b.data?.categories ?? ["Total"]).map((c) => <option key={c} value={c}>{c === "Total" ? "All spending" : c}</option>)}
          </select>
        </label>
        <label>Limit a month ({getCurrency()})<input required inputMode="decimal" value={limit} onChange={(e) => setLimit(e.target.value)} /></label>
        {err && <p className="error small span-all" role="alert">{err}</p>}
        <div className="row-actions span-all"><button className="btn primary sm" disabled={busy}>{busy ? "Saving…" : "Set budget"}</button></div>
      </form>
    </Card>
  );
}
