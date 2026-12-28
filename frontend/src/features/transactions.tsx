// The Transactions page: the list, its filters and paging.
import { useEffect, useMemo, useState } from "react";
import { api, exportUrls, type Meta, type Txn } from "../api";
import { FlagChips } from "../flags";
import { dateLabel, money, titleCase } from "../format";
import { ManualForm } from "../stories";
import { Drawer, Empty, useLoad, useRefresh } from "../ui";
import { TYPE_TONE, TypeChip } from "./common";

export function Transactions({ meta, params, openTxn }: { meta: Meta; params: Record<string, string>; openTxn: (k: string) => void }) {
  const [q, setQ] = useState(params.q ?? "");
  const [type, setType] = useState(params.txn_type ?? "");
  const [category, setCategory] = useState(params.category ?? "");
  const [start, setStart] = useState(params.start ?? "");
  const [end, setEnd] = useState(params.end ?? "");
  const [flaggedOnly, setFlaggedOnly] = useState(params.flagged === "1");
  const [debounced, setDebounced] = useState(q);
  useEffect(() => { const id = setTimeout(() => setDebounced(q), 250); return () => clearTimeout(id); }, [q]);

  // Keep the filters in the address, so refresh, Back and opening a transaction keep them.
  const filters = useMemo(() => ({
    ...(debounced && { q: debounced }), ...(type && { txn_type: type }), ...(category && { category }),
    ...(start && { start }), ...(end && { end }), ...(flaggedOnly && { flagged: "1" }),
  }), [debounced, type, category, start, end, flaggedOnly]);
  useEffect(() => {
    const query = new URLSearchParams(filters).toString();
    history.replaceState(history.state, "", `#transactions${query ? `?${query}` : ""}`);
  }, [filters]);

  const apiFilters = useMemo(() => { const { flagged: _f, ...rest } = filters as Record<string, string>; return { ...rest, ...(flaggedOnly && { flagged: true }) }; }, [filters, flaggedOnly]);
  const list = useLoad(() => api.transactions({ ...apiFilters, limit: PAGE }), [apiFilters]);
  const [more, setMore] = useState<Txn[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreErr, setMoreErr] = useState<string | null>(null);
  useEffect(() => { setMore([]); setMoreErr(null); }, [list.data]);
  const items = useMemo(() => [...(list.data?.items ?? []), ...more], [list.data, more]);
  const total = list.data?.total ?? 0;
  // `count` more rows, or every remaining row (fetched in the biggest pieces the server allows).
  async function loadMore(count: number | "all") {
    setLoadingMore(true); setMoreErr(null);
    try {
      let have = items.length;
      const want = count === "all" ? total : Math.min(total, have + count);
      while (have < want) {
        const page = await api.transactions({ ...apiFilters, limit: Math.min(want - have, MAX_CHUNK), offset: have });
        if (!page.items.length) break;
        have += page.items.length;
        setMore((m) => [...m, ...page.items]);
      }
    } catch (e) { setMoreErr(e instanceof Error ? e.message : "Failed"); } finally { setLoadingMore(false); }
  }
  const allCats = [...meta.expense_categories, ...meta.income_categories, ...meta.investment_categories];

  const groups = useMemo(() => {
    const out: { day: string; items: Txn[]; net: number }[] = [];
    for (const t of items) {
      const day = t.date.slice(0, 10);
      let g = out[out.length - 1];
      if (!g || g.day !== day) { g = { day, items: [], net: 0 }; out.push(g); }
      g.items.push(t);
      // The day's bank movement: cash spent or a purchase someone paid for you moved no bank money.
      if (t.status === "posted" && !(t.rail in RAIL_LABEL)) g.net += t.direction === "credit" ? t.amount : -t.amount;
    }
    return out;
  }, [items]);

  const csvHref = exportUrls.transactionsCsv(filters);
  const [adding, setAdding] = useState(false);
  const { bump } = useRefresh();

  return (
    <div className="content">
      <div className="filters reveal">
        <input className="search" placeholder="Search payee, reference, category…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search transactions" />
        <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Type">
          <option value="">All types</option>
          {Object.entries(meta.txn_types).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
          <option value="">All categories</option>
          {allCats.map((c) => <option key={c}>{c}</option>)}
        </select>
        <input type="date" value={start} onChange={(e) => setStart(e.target.value)} aria-label="From" />
        <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} aria-label="To" />
        <label className="check small"><input type="checkbox" checked={flaggedOnly} onChange={(e) => setFlaggedOnly(e.target.checked)} /> Worth a look</label>
        <a className="btn ghost" href={csvHref} download title="Every transaction matching these filters">Export CSV</a>
        <button className="btn primary" onClick={() => setAdding(true)}>Add transaction</button>
      </div>
      <Drawer open={adding} onClose={() => setAdding(false)} title="Add a transaction">
        <p className="muted small">For what no bank shows: cash you spent, or something someone else paid for you. It counts once, like any other transaction.</p>
        <ManualForm meta={meta} onCancel={() => setAdding(false)} onDone={(t) => { setAdding(false); bump(); openTxn(t.key); }} />
      </Drawer>
      <p className="muted small">{list.data ? (items.length < total ? `Showing ${items.length} of ${total} transactions` : `${total} transactions`) : "Loading…"}</p>
      {list.data && !list.data.items.length && <Empty title="No transactions match">Try clearing a filter.</Empty>}
      <div className="txn-days">
        {groups.map((g, gi) => (
          <section key={g.day} className="txn-day reveal" style={{ animationDelay: `${Math.min(gi, 12) * 40}ms` }}>
            <header><strong>{dateLabel(`${g.day}T12:00:00+05:30`)}</strong><span className={`muted small ${g.net >= 0 ? "pos" : ""}`}>{money(g.net, { whole: true, sign: true })}</span></header>
            <ul>
              {g.items.map((t) => <TxnRow key={t.key} t={t} meta={meta} onOpen={() => openTxn(t.key)} />)}
            </ul>
          </section>
        ))}
      </div>
      {(items.length < total || items.length > PAGE) && (
        <div className="load-more">
          <div className="row-actions">
            {items.length < total && (
              <>
                <button className="btn ghost" disabled={loadingMore} onClick={() => void loadMore(PAGE)}>
                  {loadingMore ? "Loading…" : `Show ${Math.min(PAGE, total - items.length)} more`}
                </button>
                {total - items.length > PAGE && (
                  <button className="btn ghost" disabled={loadingMore} onClick={() => void loadMore("all")}>
                    {loadingMore ? "Loading…" : `Show all ${total}`}
                  </button>
                )}
              </>
            )}
            {items.length > PAGE && (
              <button className="btn ghost" disabled={loadingMore} onClick={() => setMore([])}>Show first {PAGE}</button>
            )}
          </div>
          {moreErr && <p className="error small" role="alert">{moreErr}</p>}
        </div>
      )}
    </div>
  );
}

const PAGE = 15;        // rows shown at first, and added by each "Show more"

const MAX_CHUNK = 2000; // the most the server returns in one request

const RAIL_LABEL: Record<string, string> = { cash: "Cash", on_behalf: "Paid by someone" };

function TxnRow({ t, meta, onOpen }: { t: Txn; meta: Meta; onOpen: () => void }) {
  const sign = t.direction === "credit" ? "+" : t.direction === "debit" ? "−" : "?";
  return (
    <li>
      <button className={`txn-row ${t.status !== "posted" ? "struck" : ""}`} onClick={onOpen}>
        <span className={`txn-avatar ${TYPE_TONE[t.txn_type] ?? ""}`} aria-hidden="true">{(t.counterparty ?? "?").trim().charAt(0).toUpperCase()}</span>
        <span className="txn-main">
          <span className="txn-name">{titleCase(t.counterparty) || "Unknown"}{t.needs_review && <><span className="pulse-dot" title="Needs review" aria-hidden="true" /><span className="sr-only"> (needs review)</span></>}</span>
          <span className="muted small">{t.category ?? meta.txn_types[t.txn_type]} · {RAIL_LABEL[t.rail] ?? t.rail.toUpperCase()}{t.person ? ` · ${t.person}` : ""}{t.story ? ` · 🔗 ${t.story.title}` : ""}</span>
          <FlagChips t={t} />
        </span>
        <TypeChip type={t.txn_type} meta={meta} />
        <span className={`txn-amt ${t.direction}`}>{sign}{money(t.amount)}</span>
      </button>
    </li>
  );
}
