import { useMemo, useState, type FormEvent } from "react";
import { api, type Preferences } from "./api";
import { currencySymbol } from "./format";
import { Card, useRefresh } from "./ui";

/** "USD — US Dollar ($)", in the reader's own language where the browser knows it. */
function currencyName(code: string): string {
  try {
    const name = new Intl.DisplayNames(undefined, { type: "currency" }).of(code);
    return name && name !== code ? `${code} — ${name}` : code;
  } catch { return code; }
}

function zoneList(current: string): string[] {
  try {
    const all = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
    return all.includes(current) ? all : [current, ...all];
  } catch { return [current]; }
}

/** Which currencies the user keeps money in, the main one, the time zone, and the amounts that
 * decide what is worth a look in each currency. Amounts in different currencies are never added. */
export function CurrencyCard({ prefs, onSaved }: { prefs: Preferences; onSaved: (p: Preferences) => void }) {
  const { bump } = useRefresh();
  const [main, setMain] = useState(prefs.currency);
  const [list, setList] = useState(prefs.currencies);
  const [zone, setZone] = useState(prefs.timezone);
  const [amounts, setAmounts] = useState(() => {
    const out: Record<string, { review: string; salary_min: string }> = {};
    for (const [code, a] of Object.entries(prefs.effective_amounts)) out[code] = { review: String(a.review), salary_min: String(a.salary_min) };
    return out;
  });
  const [adding, setAdding] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const inUse = useMemo(() => new Map(prefs.in_use.map((u) => [u.code, u.transactions])), [prefs.in_use]);
  const zones = useMemo(() => zoneList(prefs.timezone), [prefs.timezone]);
  const addable = prefs.supported.map((s) => s.code).filter((c) => !list.includes(c));

  function add() {
    if (!adding) return;
    setList([...list, adding]);
    setAdding("");
    setSaved(false);
  }
  function remove(code: string) {
    setList(list.filter((c) => c !== code));
    if (main === code) setMain(list.find((c) => c !== code) ?? main);
    setSaved(false);
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    const payload: Record<string, { review: number; salary_min: number }> = {};
    for (const code of list) {
      if (code === "INR") continue; // the rupee's amounts are set in the server's environment
      const a = amounts[code];
      const review = Number(a?.review), salary = Number(a?.salary_min);
      if (!a || !Number.isFinite(review) || !Number.isFinite(salary) || review < 0 || salary < 0) {
        setErr(`${code}: enter amounts of zero or more.`);
        return;
      }
      payload[code] = { review: Math.round(review), salary_min: Math.round(salary) };
    }
    try {
      const next = await api.savePreferences({ currency: main, currencies: list, timezone: zone, amounts: payload });
      onSaved(next);
      setSaved(true);
      bump();
    } catch (ex) { setErr(ex instanceof Error ? ex.message : "Failed"); }
  }

  return (
    <Card title="Currencies and time zone"
      sub="Every amount belongs to one currency. You look at one currency at a time; amounts in different currencies are never added together.">
      <form className="form-grid" onSubmit={(e) => void save(e)}>
        <label>Main currency
          <select value={main} onChange={(e) => { setMain(e.target.value); if (!list.includes(e.target.value)) setList([...list, e.target.value]); setSaved(false); }}>
            {[...new Set([...list, main])].map((c) => <option key={c} value={c}>{currencyName(c)}</option>)}
          </select>
        </label>
        <label>Time zone
          <select value={zone} onChange={(e) => { setZone(e.target.value); setSaved(false); }}>
            {zones.map((z) => <option key={z} value={z}>{z.replace(/_/g, " ")}</option>)}
          </select>
        </label>

        <div className="span-all">
          <strong className="small">Currencies you keep money in</strong>
          <ul className="currency-list" aria-label="Currencies you keep money in">
            {list.map((c) => {
              const n = inUse.get(c) ?? 0;
              const locked = n > 0 || c === main;
              return (
                <li key={c} className="currency-item">
                  <span title={currencyName(c)}>{currencySymbol(c) === c ? c : `${c} ${currencySymbol(c)}`}</span>
                  {n > 0 && <span className="muted small"> · {n.toLocaleString()} txns</span>}
                  <button type="button" className="link small" disabled={locked} onClick={() => remove(c)}
                    title={c === main ? "This is your main currency" : n > 0 ? "It has transactions, so it stays" : `Remove ${c}`}
                    aria-label={`Remove ${c}`}>✕</button>
                </li>
              );
            })}
          </ul>
          <div className="currency-add">
            <select value={adding} onChange={(e) => setAdding(e.target.value)} aria-label="Add a currency">
              <option value="">Add a currency…</option>
              {addable.map((c) => <option key={c} value={c}>{currencyName(c)}</option>)}
            </select>
            <button type="button" className="btn ghost sm" disabled={!adding} onClick={add}>Add</button>
          </div>
        </div>

        {list.filter((c) => c !== "INR").map((c) => (
          <fieldset key={c} className="span-all amounts-row">
            <legend className="small">{c}: what counts as a big amount</legend>
            <label>Look twice at payments of
              <input inputMode="numeric" value={amounts[c]?.review ?? ""} onChange={(e) => { setAmounts({ ...amounts, [c]: { review: e.target.value.replace(/[^\d]/g, ""), salary_min: amounts[c]?.salary_min ?? "" } }); setSaved(false); }} />
            </label>
            <label>A credit is salary from
              <input inputMode="numeric" value={amounts[c]?.salary_min ?? ""} onChange={(e) => { setAmounts({ ...amounts, [c]: { salary_min: e.target.value.replace(/[^\d]/g, ""), review: amounts[c]?.review ?? "" } }); setSaved(false); }} />
            </label>
          </fieldset>
        ))}

        {err && <p className="error span-all" role="alert">{err}</p>}
        {saved && <p className="muted small span-all" role="status">Saved.</p>}
        <button className="btn primary">Save</button>
      </form>
    </Card>
  );
}
