import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ApiError } from "./api";
import { useVoice } from "./skin";

// ---------------------------------------------------------------- data refresh

/** Bumped after any edit so every page re-fetches what it shows. */
export const RefreshContext = createContext<{ version: number; bump: () => void }>({ version: 0, bump: () => {} });
export const useRefresh = () => useContext(RefreshContext);
/** The currency every figure on screen is in (see format.ts); components that fetch re-run when it changes. */
export const CurrencyContext = createContext<string>("INR");
export const useCurrency = () => useContext(CurrencyContext);

export function useLoad<T>(load: () => Promise<T>, deps: unknown[]): { data: T | null; error: string | null; loading: boolean; reload: () => void } {
  const { version } = useRefresh();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setLoading(true);
    const attempt = (n: number) => {
      load().then(
        (d) => { if (live) { setData(d); setError(null); setLoading(false); } },
        (e: unknown) => {
          if (!live) return;
          // Transient failures (e.g. the server busy writing) get two quiet retries.
          if (n < 2 && !(e instanceof ApiError && e.status < 500)) {
            timer = setTimeout(() => attempt(n + 1), 600 * (n + 1));
            return;
          }
          setError(e instanceof Error ? e.message : "Failed to load");
          setLoading(false);
        },
      );
    };
    attempt(0);
    return () => { live = false; if (timer) clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version, nonce]);
  return { data, error, loading, reload: () => setNonce((n) => n + 1) };
}

/** Renders loaded content, a skeleton while loading, or an error with a retry button. */
export function Loaded<T>({ state, h, children }: {
  state: { data: T | null; error: string | null; reload: () => void }; h: number; children: (d: T) => ReactNode;
}) {
  if (state.data) return <>{children(state.data)}</>;
  if (state.error) return (
    <div className="load-error"><p className="error small">Couldn't load this: {state.error}</p>
      <button className="btn ghost sm" onClick={state.reload}>Try again</button></div>
  );
  return <Skeleton h={h} />;
}

export const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------------------------------------------------------------- odometer

/** The text of a figure counting up to its value: the first number in it climbs, the rest stays. */
function useCountedText(value: string, ms: number): string {
  // Starts at zero when it is going to count, so the final figure never flashes first.
  const [text, setText] = useState(() => (ms && !reducedMotion() ? value.replace(/\d[\d,]*/, "0") : value));
  const from = useRef(0);
  useEffect(() => {
    const m = /\d[\d,]*/.exec(value);
    const target = m ? Number(m[0].replace(/,/g, "")) : 0;
    if (!m || !target || !ms || reducedMotion()) { setText(value); if (m) from.current = target; return; }
    const grouped = m[0].includes(",");
    const start = from.current;
    const t0 = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const k = Math.min(1, (now - t0) / ms);
      const eased = 1 - (1 - k) ** 4;
      const n = Math.round(start + (target - start) * eased);
      setText(value.slice(0, m.index) + (grouped ? n.toLocaleString("en-IN") : String(n)) + value.slice(m.index + m[0].length));
      if (k < 1) frame = requestAnimationFrame(tick); else from.current = target;
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value, ms]);
  return text;
}

/** A figure that counts up to its value. */
export function Odometer({ value, className }: { value: string; className?: string }) {
  const counted = useCountedText(value, useVoice().countMs);
  return <span className={`odo ${className ?? ""}`} aria-label={value}>{counted}</span>;
}

// ---------------------------------------------------------------- tooltip

export interface TipState { x: number; y: number; content: ReactNode }

export function useTip() {
  const [tip, setTip] = useState<TipState | null>(null);
  const show = useCallback((e: { clientX: number; clientY: number }, content: ReactNode) =>
    setTip({ x: e.clientX, y: e.clientY, content }), []);
  const hide = useCallback(() => setTip(null), []);
  return { tip, show, hide };
}

export function Tooltip({ tip }: { tip: TipState | null }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ left: 0, top: 0 });
  useLayoutEffect(() => {
    if (!tip || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    let left = tip.x + 14;
    let top = tip.y + 14;
    if (left + r.width > window.innerWidth - 8) left = tip.x - r.width - 14;
    if (top + r.height > window.innerHeight - 8) top = tip.y - r.height - 14;
    setPos({ left, top });
  }, [tip]);
  if (!tip) return null;
  return createPortal(
    <div ref={ref} className="tooltip" role="tooltip" style={pos}>{tip.content}</div>,
    document.body,
  );
}

// ---------------------------------------------------------------- drawer

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** A modal side panel: focus moves into it, Tab stays inside, and focus returns on close. */
export function Drawer({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const panel = useRef<HTMLElement>(null);
  const closeBtn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeBtn.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { onClose(); return; }
      if (e.key !== "Tab" || !panel.current) return;
      const items = Array.from(panel.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      const first = items[0];
      const last = items[items.length - 1];
      if (!first || !last) return;
      const inside = panel.current.contains(document.activeElement);
      if (e.shiftKey && (document.activeElement === first || !inside)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (document.activeElement === last || !inside)) { e.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (opener?.isConnected) opener.focus();
    };
  }, [open, onClose]);
  if (!open) return null;
  return createPortal(
    <div className="drawer-root">
      <div className="drawer-scrim" onClick={onClose} />
      <aside ref={panel} className="drawer" role="dialog" aria-modal="true" aria-label={title}>
        <header className="drawer-head">
          <h2>{title}</h2>
          <button ref={closeBtn} className="icon-btn" onClick={onClose} aria-label="Close">✕</button>
        </header>
        <div className="drawer-body">{children}</div>
      </aside>
    </div>,
    document.body,
  );
}

// ---------------------------------------------------------------- small pieces

export function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T; options: { id: T; label: string }[]; onChange: (v: T) => void; label: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [ind, setInd] = useState({ left: 0, width: 0 });
  useLayoutEffect(() => {
    const el = ref.current?.querySelector<HTMLButtonElement>(`[data-id="${CSS.escape(value)}"]`);
    if (el) setInd({ left: el.offsetLeft, width: el.offsetWidth });
  }, [value, options]);
  // Radio-group keyboard pattern: one Tab stop; arrow keys move (and select) the option.
  const onKey = (e: ReactKeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    const at = options.findIndex((o) => o.id === value);
    let next: number | null = step ? (at + step + options.length) % options.length : null;
    if (e.key === "Home") next = 0;
    if (e.key === "End") next = options.length - 1;
    if (next === null) return;
    e.preventDefault();
    const o = options[next]!;
    onChange(o.id);
    ref.current?.querySelector<HTMLButtonElement>(`[data-id="${CSS.escape(o.id)}"]`)?.focus();
  };
  return (
    <div ref={ref} className="segmented" role="radiogroup" aria-label={label} onKeyDown={onKey}>
      <span className="segmented-ind" style={{ transform: `translateX(${ind.left}px)`, width: ind.width }} />
      {options.map((o) => (
        <button key={o.id} data-id={o.id} role="radio" aria-checked={o.id === value}
          tabIndex={o.id === value ? 0 : -1}
          className={o.id === value ? "on" : ""} onClick={() => onChange(o.id)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Delta({ now, before, goodWhenUp, vs = "vs previous" }: { now: number; before: number; goodWhenUp: boolean; vs?: string }) {
  if (!before) return <span className="delta muted">no earlier data</span>;
  const ch = (now - before) / Math.abs(before);
  if (Math.abs(ch) < 0.005) return <span className="delta muted">● same as before</span>;
  const up = ch > 0;
  const good = up === goodWhenUp;
  return (
    <span className={`delta ${good ? "good" : "bad"}`}>
      {up ? "▲" : "▼"} {Math.abs(ch * 100).toFixed(0)}% <span className="muted">{vs}</span>
    </span>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty-state">
      <div className="empty-orb" aria-hidden="true" />
      <strong>{title}</strong>
      {children && <p className="muted">{children}</p>}
    </div>
  );
}

export function Skeleton({ h = 120 }: { h?: number }) {
  return <div className="skeleton" style={{ height: h }} aria-hidden="true" />;
}

export function Card({ title, sub, children, className, action }: {
  title?: string; sub?: string; children: ReactNode; className?: string; action?: ReactNode;
}) {
  return (
    <section className={`card reveal ${className ?? ""}`}>
      {(title || action) && (
        <header className="card-head">
          <div>
            {title && <h2>{title}</h2>}
            {sub && <p className="muted small">{sub}</p>}
          </div>
          {action}
        </header>
      )}
      {children}
    </section>
  );
}
