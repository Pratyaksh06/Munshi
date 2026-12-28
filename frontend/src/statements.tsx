// Bank statements: upload a PDF or CSV, see the bank's arithmetic checked, how it lines up with the
// alert emails, and where the money went. All analysis is rule-based on the server.
import { useEffect, useMemo, useRef, useState, type DragEvent, type FormEvent } from "react";
import { ApiError, api, type Meta, type StatementDetail, type StatementRow, type StatementSummary } from "./api";
import { CategoryBars } from "./charts";
import { dateLabel, getCurrency, money, titleCase } from "./format";
import { TypeChip } from "./features/common";
import { Card, Empty, Segmented, Skeleton, useLoad, useRefresh } from "./ui";

const MAX_MB = 25;

const who = (s: StatementSummary) => (s.is_own ? "You" : s.person.name ?? "Someone");
const period = (s: StatementSummary) =>
  s.period_start && s.period_end ? `${dateLabel(s.period_start)} – ${dateLabel(s.period_end)}` : "Period unknown";

export function StatementsPage({ meta, openTxn }: { meta: Meta; openTxn: (key: string) => void }) {
  const { bump } = useRefresh();
  const list = useLoad(() => api.statements(), []);
  const [selected, setSelected] = useState<number | null>(null);
  const [removeErr, setRemoveErr] = useState<string | null>(null);
  const items = list.data?.items ?? [];
  const current = selected ?? items[0]?.id ?? null;

  const onUploaded = (d: StatementDetail) => {
    setSelected(d.id);
    list.reload();
    bump();
  };
  const remove = async (s: StatementSummary) => {
    if (!window.confirm(`Remove ${who(s)}'s statement ${s.account ?? ""} (${period(s)})? Transactions that only it showed will disappear; alerts stay.`)) return;
    setRemoveErr(null);
    try {
      await api.deleteStatement(s.id);
    } catch (e) {
      setRemoveErr(e instanceof Error ? e.message : "Couldn't remove the statement.");
      return;
    }
    setSelected(null);
    list.reload();
    bump();
  };

  return (
    <div className="content">
      <div className="grid-2">
        {list.data ? <UploadCard people={list.data.people} supported={list.data.supported} onDone={onUploaded}
          onPersonAdded={() => { list.reload(); bump(); }} /> : <Skeleton h={260} />}
        <Card title="Uploaded statements" sub="Kept as text inside the encrypted database, not as the file">
          {!list.data ? <Skeleton h={160} /> : items.length === 0 ? (
            <Empty title="No statements yet">Upload a PDF or CSV to check it against your alerts.</Empty>
          ) : (
            <ul className="stmt-list">
              {items.map((s) => (
                <li key={s.id}>
                  <button className={s.id === current ? "stmt-item on" : "stmt-item"} onClick={() => setSelected(s.id)} aria-pressed={s.id === current}>
                    <span className={`stmt-owner ${s.is_own ? "own" : ""}`}>{who(s).charAt(0)}</span>
                    <span className="stmt-main">
                      <strong>{who(s)} · {titleCase(s.institution)} {s.account}</strong>
                      <span className="muted small">{period(s)} · {s.rows} rows</span>
                    </span>
                    <CheckBadge s={s} />
                  </button>
                  <button className="link small" onClick={() => void remove(s)} aria-label={`Remove statement ${s.file_name}`}>Remove</button>
                </li>
              ))}
            </ul>
          )}
          {removeErr && <p className="error small" role="alert">{removeErr}</p>}
        </Card>
      </div>
      {current !== null && <StatementView key={current} id={current} meta={meta} openTxn={openTxn} />}
    </div>
  );
}

function CheckBadge({ s }: { s: StatementSummary }) {
  const ok = s.checks.balance_chain_ok && s.checks.totals_ok;
  return <span className={`chip ${ok ? "t-invest" : "t-unclassified"}`}>{ok ? "Adds up" : "Check"}</span>;
}

const FAMILY_RELATIONSHIPS = ["spouse", "mother", "father", "sibling", "child", "other"];
const NEW_PERSON = "new";

function UploadCard({ people, supported, onDone, onPersonAdded }: {
  people: { id: number; name: string; relationship: string }[];
  supported: string[];
  onDone: (d: StatementDetail) => void;
  onPersonAdded: () => void;
}) {
  const self = people.find((p) => p.relationship === "self");
  const [personId, setPersonId] = useState<number | null>(self?.id ?? null);
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [newRel, setNewRel] = useState("spouse");
  const [addErr, setAddErr] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [needPassword, setNeedPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const family = people.filter((p) => p.relationship !== "self");

  const pick = (f: File | undefined) => {
    setMsg(null);
    setNeedPassword(false);
    setPassword("");
    if (!f) return;
    if (!/\.(pdf|csv)$/i.test(f.name)) { setMsg({ tone: "error", text: "Choose a PDF or CSV file." }); return; }
    if (f.size > MAX_MB * 1024 * 1024) { setMsg({ tone: "error", text: `The file is larger than ${MAX_MB} MB.` }); return; }
    setFile(f);
  };
  const onDrop = (e: DragEvent) => { e.preventDefault(); setDrag(false); pick(e.dataTransfer.files[0]); };

  const choosePerson = (value: string) => {
    setAddErr(null);
    if (value === NEW_PERSON) { setAdding(true); setPersonId(null); return; }
    setAdding(false);
    setPersonId(Number(value));
  };
  // A <div>, not a nested <form>: it sits inside the upload form.
  const addPerson = async () => {
    const name = newName.trim();
    if (!name) { setAddErr("Enter their name as the bank prints it."); return; }
    setAddErr(null);
    try {
      const p = await api.addPerson({ name, relationship: newRel, bank_names: [name] });
      setPersonId(p.id);
      setAdding(false);
      setNewName("");
      onPersonAdded();
    } catch (err) {
      setAddErr(err instanceof Error ? err.message : "Couldn't add them.");
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file || personId === null) return;
    setBusy(true);
    setMsg(null);
    try {
      const d = await api.uploadStatement({
        person_id: personId, file,
        password: needPassword && password ? password : undefined,
      });
      const rec = d.reconciliation;
      const cut = d.checks.overlap_trimmed;
      const trimmedNote = cut ? ` ${cut.rows_dropped} rows up to ${dateLabel(cut.covered_to)} were already covered by earlier statements and were left out, so nothing counts twice.` : "";
      setMsg({
        tone: "ok",
        text: (!d.created ? "Already uploaded: showing it below."
          : rec ? `Read ${d.rows} rows: ${rec.matched} match your alerts, ${rec.statement_only} added from the statement.`
          : `Read ${d.rows} rows from ${d.person.name}'s statement.`) + trimmedNote,
      });
      setFile(null);
      setPassword("");
      setNeedPassword(false);
      if (input.current) input.current.value = "";
      onDone(d);
    } catch (err) {
      if (err instanceof ApiError && err.code === "password") setNeedPassword(true);
      setMsg({ tone: "error", text: err instanceof Error ? err.message : "Upload failed" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="Upload a statement" sub={`Read by fixed rules: columns, reference numbers, balances. No AI. Amounts are read as ${getCurrency()}: for a statement in another currency, add it in Settings and switch to it (top right) first.`}>
      <form className="form upload-form" onSubmit={(e) => void submit(e)}>
        <label>Whose account is it?
          <select value={adding ? NEW_PERSON : personId ?? ""} onChange={(e) => choosePerson(e.target.value)} required>
            {self && <option value={self.id}>Mine</option>}
            {family.map((p) => <option key={p.id} value={p.id}>{p.name} ({titleCase(p.relationship)})</option>)}
            <option value={NEW_PERSON}>Someone else (wife, mother…)</option>
          </select>
        </label>
        {adding && (
          <div className="form-grid">
            <label>Their name as on the statement
              <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="e.g. Nandini Rao" autoFocus
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void addPerson(); } }} />
            </label>
            <label>Relationship
              <select value={newRel} onChange={(e) => setNewRel(e.target.value)}>
                {FAMILY_RELATIONSHIPS.map((r) => <option key={r} value={r}>{r === "spouse" ? "Wife / husband" : titleCase(r)}</option>)}
              </select>
            </label>
            <button type="button" className="btn sm" onClick={() => void addPerson()}>Add and choose</button>
            {addErr && <p className="error small span-all" role="alert">{addErr}</p>}
          </div>
        )}
        <label
          className={`dropzone ${drag ? "drag" : ""} ${busy ? "scanning" : ""} ${file ? "has-file" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={onDrop}>
          <input ref={input} type="file" accept="application/pdf,.pdf,text/csv,.csv" onChange={(e) => pick(e.target.files?.[0])} />
          <span className="dz-sheet" aria-hidden="true"><i /><i /><i /><i /></span>
          <span className="dz-text">
            {file ? <><strong>{file.name}</strong><span className="muted small">{(file.size / 1024).toFixed(0)} KB · ready</span></>
              : <><strong>Drop the PDF or CSV here</strong><span className="muted small">or click to choose · up to {MAX_MB} MB</span></>}
          </span>
        </label>
        {needPassword && (
          <label>PDF password
            <input type="password" autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus />
            <span className="muted small">Used once to open the file on this computer. Not stored.</span>
          </label>
        )}
        <button className="btn primary" disabled={!file || busy || personId === null}>{busy ? "Reading…" : "Read statement"}</button>
        {msg && <p className={msg.tone === "error" ? "error small" : "muted small"} role="status">{msg.text}</p>}
        <p className="muted small">{supported.join(". ")}. Scanned (photographed) PDFs can't be read: download the statement from net banking.</p>
      </form>
    </Card>
  );
}

type RowFilter = "all" | "new" | "review" | "matched";

function StatementView({ id, meta, openTxn }: { id: number; meta: Meta; openTxn: (key: string) => void }) {
  const d = useLoad(() => api.statement(id), [id]);
  const [filter, setFilter] = useState<RowFilter>("all");
  const rows = useMemo(() => {
    const all = d.data?.rows_detail ?? [];
    const newestFirst = [...all].reverse();
    if (filter === "new") return newestFirst.filter((r) => r.match === "statement_only");
    if (filter === "matched") return newestFirst.filter((r) => r.match === "matched");
    if (filter === "review") return newestFirst.filter((r) => r.needs_review);
    return newestFirst;
  }, [d.data, filter]);
  useEffect(() => setFilter("all"), [id]);

  if (!d.data) return d.error ? <Card><p className="error">{d.error}</p></Card> : <Skeleton h={420} />;
  const s = d.data;
  const c = s.checks;
  const rec = s.reconciliation;
  const fam = s.family_view;
  const reviewCount = s.rows_detail.filter((r) => r.needs_review).length;

  return (
    <>
      <section className="kpis" aria-label="Statement figures">
        <Figure label="Opening → closing" value={`${s.opening !== null ? money(s.opening, { whole: true }) : "—"} → ${s.closing !== null ? money(s.closing, { whole: true }) : "—"}`} hint={`${who(s)} · ${titleCase(s.institution)} ${s.account ?? ""}`} compact />
        <Figure label="Money in" value={money(c.credits, { whole: true })} hint={period(s)} />
        <Figure label="Money out" value={money(c.debits, { whole: true })} hint={`${s.rows} rows`} />
        {s.is_own && s.totals && <Figure label="Actual spending" value={money(s.totals.expenses, { whole: true })} hint="After matching, rules and your answers" />}
        {fam && <Figure label="Their spending" value={money(fam.spending, { whole: true })} hint="Excludes transfers with you and family" />}
      </section>

      <div className="grid-2">
        <Card title="Bank's own arithmetic" sub="Every printed balance must follow from the rows above it">
          <ul className="checks">
            <Check ok={c.balance_chain_ok} text={c.balance_chain_ok ? `All ${s.rows} running balances add up` : `Balances don't add up at row(s) ${c.mismatched_rows.join(", ")}`} />
            <Check ok={c.totals_ok} text="Opening + deposits − withdrawals = closing" />
            {c.holder_name_matches !== null && <Check ok={c.holder_name_matches} text={`Account holder: ${s.holder_name ?? "—"}${c.holder_name_matches ? "" : " (doesn't match the person chosen)"}`} />}
            {c.unknown_direction_rows > 0 && <Check ok={false} text={`${c.unknown_direction_rows} rows without a clear withdrawal/deposit`} />}
            {c.unread_lines.length > 0 && <Check ok={false} text={`${c.unread_lines.length} lines inside the table couldn't be read`} />}
          </ul>
        </Card>
        {rec && (
          <Card title="Matched with your alert emails" sub="By UPI/card/IMPS reference, else same amount and day">
            <MatchBar matched={rec.matched} added={rec.statement_only} />
            <dl className="facts">
              <div className="fact"><dt>Confirmed alerts</dt><dd>{rec.matched}</dd></div>
              <div className="fact"><dt>Only in statement</dt><dd>{rec.statement_only} <span className="muted small">added as transactions</span></dd></div>
              <div className="fact"><dt>Alerts not in statement</dt><dd>{rec.alerts_not_in_statement.length === 0 ? "None" : rec.alerts_not_in_statement.length}</dd></div>
              {reviewCount > 0 && <div className="fact"><dt>Need your answer</dt><dd><button className="link" onClick={() => setFilter("review")}>{reviewCount} {reviewCount === 1 ? "row" : "rows"}</button></dd></div>}
            </dl>
            {rec.alerts_not_in_statement.length > 0 && (
              <ul className="runs">
                {rec.alerts_not_in_statement.map((a) => (
                  <li key={a.key}><button className="link small" onClick={() => openTxn(a.key)}>{dateLabel(a.date)} · {a.counterparty ?? "—"} · {money(a.amount)}</button></li>
                ))}
              </ul>
            )}
          </Card>
        )}
        {fam && (
          <Card title={`Money between you and ${s.person.name}`} sub="Rows paired with your own transfers (same amount, within 2 days)">
            <dl className="facts">
              <div className="fact"><dt>Linked to your transfers</dt><dd>{fam.linked_to_you}</dd></div>
              {fam.received_by_category.map((r) => <div className="fact" key={r.category}><dt>Received · {r.category}</dt><dd>{money(r.amount)}</dd></div>)}
            </dl>
          </Card>
        )}
      </div>

      <div className="grid-2">
        {s.totals && s.totals.by_category.length > 0 && (
          <Card title="Spending by category" sub="This statement's period">
            <CategoryBars rows={s.totals.by_category.filter((r) => r.amount > 0)} total={s.totals.expenses} />
          </Card>
        )}
        {fam && fam.by_category.length > 0 && (
          <Card title="Where their money went" sub="Rule-based categories from their side">
            <CategoryBars rows={fam.by_category} total={fam.by_category.reduce((a, r) => a + r.amount, 0)} />
          </Card>
        )}
        {s.top_payees && s.top_payees.length > 0 && (
          <Card title="Biggest payees">
            <ol className="toplist">
              {s.top_payees.map((p, i) => <li key={p.name}><span className="rank">{i + 1}</span><span>{p.name}</span><strong>{money(p.amount, { whole: true })}</strong></li>)}
            </ol>
          </Card>
        )}
      </div>

      <Card title="Statement rows" sub={s.is_own ? "Newest first. Click a row to see or change how it's counted." : "Newest first."}
        action={s.is_own ? (
          <Segmented<RowFilter> label="Show rows" value={filter} onChange={setFilter}
            options={[{ id: "all", label: "All" }, { id: "new", label: "Only in statement" }, { id: "review", label: `Needs answer${reviewCount ? ` (${reviewCount})` : ""}` }, { id: "matched", label: "Matched" }]} />
        ) : undefined}>
        <div className="table-wrap">
          <table className="table stmt-table">
            <thead><tr><th>Date</th><th>Description</th><th>{s.is_own ? "Counted as" : "Category"}</th><th>Amount</th><th>Balance</th></tr></thead>
            <tbody>
              {rows.map((r, i) => <RowLine key={`${r.row}-${i}`} r={r} meta={meta} own={s.is_own} openTxn={openTxn} />)}
            </tbody>
          </table>
          {rows.length === 0 && <p className="muted">No rows here.</p>}
        </div>
      </Card>
    </>
  );
}

function RowLine({ r, meta, own, openTxn }: { r: StatementRow; meta: Meta; own: boolean; openTxn: (key: string) => void }) {
  const key = own ? r.key : r.linked_key;
  const open = key ? () => openTxn(key) : undefined;
  return (
    <tr className={`${open ? "clickable" : ""} ${r.status === "failed" ? "struck" : ""}`} onClick={open} tabIndex={open ? 0 : undefined}
      onKeyDown={(e) => { if (open && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); open(); } }}>
      <td>{dateLabel(r.date)}</td>
      <td className="stmt-desc"><div>
        <span>{r.counterparty ?? r.description}</span>
        <span className="muted small" title={r.description}>{r.description}</span></div>
      </td>
      <td>
        {own ? (
          <span className="stmt-tags">
            {r.txn_type && <TypeChip type={r.txn_type} meta={meta} />}
            {r.category && <span className="muted small">{r.category}</span>}
            {r.match === "statement_only" && <span className="chip t-refund">new</span>}
            {r.needs_review && <span className="chip t-unclassified">answer</span>}
          </span>
        ) : (
          <span className="stmt-tags"><span className="muted small">{r.category}</span>{r.linked_key && <span className="chip t-family">↔ you</span>}</span>
        )}
      </td>
      <td className={r.direction === "credit" ? "pos" : ""} title={r.direction === "unknown" ? "The statement doesn't say whether this was money in or out" : undefined}>
        {r.direction === "credit" ? "+" : r.direction === "debit" ? "−" : "?"}{money(r.amount)}
      </td>
      <td className="muted">{r.balance !== null ? money(r.balance) : ""}</td>
    </tr>
  );
}

function Figure({ label, value, hint, compact }: { label: string; value: string; hint: string; compact?: boolean }) {
  return (
    <div className="card kpi reveal">
      <span className="kpi-label">{label}</span>
      <span className={compact ? "kpi-value compact" : "kpi-value"}>{value}</span>
      <span className="kpi-hint muted small">{hint}</span>
    </div>
  );
}

function Check({ ok, text }: { ok: boolean | null; text: string }) {
  return <li className={ok ? "ok" : "bad"}><span aria-hidden="true">{ok ? "✓" : "!"}</span>{text}</li>;
}

function MatchBar({ matched, added }: { matched: number; added: number }) {
  const total = Math.max(1, matched + added);
  return (
    <div className="match-bar" role="img" aria-label={`${matched} rows matched alerts, ${added} only in the statement`}>
      <span className="mb-matched" style={{ flexGrow: matched / total }} />
      <span className="mb-added" style={{ flexGrow: added / total }} />
    </div>
  );
}
