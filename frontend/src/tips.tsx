// Tips & tricks, built only from your own transactions by the server (/api/tips): pace against
// last cycle, payday spending, subscriptions, eating out, late-night spending, SIP debits, open
// loans and so on. Nothing generic: no data, no tips. Shown as a card on the Overview and, every
// now and then, as a small pop-up.
import { ArrowRight, CircleAlert, CircleCheck, Lightbulb, Wrench, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Tip } from "./api";
import { useLoad } from "./ui";

type Nav = (page: string, params?: Record<string, string>) => void;

const KIND = {
  watch: { label: "Worth a look", Icon: CircleAlert },
  good: { label: "Going well", Icon: CircleCheck },
  fix: { label: "Fix your data", Icon: Wrench },
} as const;

function useTips(): Tip[] {
  const tips = useLoad(() => api.tips(), []);
  return tips.data?.items ?? [];
}

function TipBody({ tip }: { tip: Tip }) {
  return (
    <div>
      <span className="tip-eyebrow">From your numbers · {KIND[tip.kind].label}</span>
      <p className="tip-title">{tip.title}</p>
      <p className="tip-body">{tip.body}</p>
    </div>
  );
}

function OpenLink({ tip, nav, after }: { tip: Tip; nav?: Nav; after?: () => void }) {
  if (!tip.link || !nav) return null;
  return (
    <button className="btn ghost sm" onClick={() => { nav(tip.link!, tip.params); after?.(); }}>
      Open <ArrowRight size={14} aria-hidden="true" />
    </button>
  );
}

/** The Overview card: one tip at a time, with "Next" when there are more. */
export function TipCard({ nav }: { nav?: Nav }) {
  const tips = useTips();
  const [i, setI] = useState(0);
  const tip = tips[i % Math.max(1, tips.length)];
  if (!tip || !tipsEnabled()) return null;
  const Icon = KIND[tip.kind].Icon;
  return (
    <section className={`card tip-card reveal tip-${tip.kind}`} aria-label="Tips from your numbers">
      <span className="tip-icon" aria-hidden="true"><Icon size={22} /></span>
      <TipBody tip={tip} />
      <div className="tip-actions">
        <OpenLink tip={tip} nav={nav} />
        {tips.length > 1 && (
          <button className="btn ghost sm" onClick={() => setI((n) => n + 1)}>
            Next <span className="muted small">{(i % tips.length) + 1}/{tips.length}</span>
          </button>
        )}
      </div>
    </section>
  );
}

const LAST_SHOWN = "hisaab-tip-last";
const ENABLED = "hisaab-tips";
const POPUP_EVERY_MS = 20 * 60 * 60 * 1000; // at most about once a day
const POPUP_DELAY_MS = 25_000;              // never on top of the first look at the page

export function tipsEnabled(): boolean {
  try { return localStorage.getItem(ENABLED) !== "off"; } catch { return true; }
}
export function setTipsEnabled(on: boolean): void {
  try { if (on) localStorage.removeItem(ENABLED); else localStorage.setItem(ENABLED, "off"); } catch { /* ignore */ }
}

/** Every now and then (about once a day, 25 s after you open the app) a tip slides in. It skips
 *  the tip the Overview card opens with, so the two never say the same thing. */
export function TipToast({ nav }: { nav?: Nav }) {
  const tips = useTips();
  const [open, setOpen] = useState(false);
  const [i, setI] = useState(1);
  useEffect(() => {
    if (!tipsEnabled()) return;
    let last = 0;
    try { last = Number(localStorage.getItem(LAST_SHOWN) ?? 0); } catch { /* ignore */ }
    if (Date.now() - last < POPUP_EVERY_MS) return;
    const id = setTimeout(() => {
      setOpen(true);
      try { localStorage.setItem(LAST_SHOWN, String(Date.now())); } catch { /* ignore */ }
    }, POPUP_DELAY_MS);
    return () => clearTimeout(id);
  }, []);
  const tip = tips[i % Math.max(1, tips.length)];
  if (!open || !tip) return null;
  return (
    <aside className={`tip-toast tip-${tip.kind}`} role="status" aria-live="polite" aria-label="Tip">
      <div className="tip-toast-head">
        <span className="tip-icon" aria-hidden="true"><Lightbulb size={18} /></span>
        <span className="tip-eyebrow">From your numbers · {KIND[tip.kind].label}</span>
        <button className="icon-btn" onClick={() => setOpen(false)} aria-label="Close tip"><X size={16} /></button>
      </div>
      <p className="tip-title">{tip.title}</p>
      <p className="tip-body">{tip.body}</p>
      <div className="tip-actions">
        <OpenLink tip={tip} nav={nav} after={() => setOpen(false)} />
        {tips.length > 1 && <button className="btn ghost sm" onClick={() => setI((n) => n + 1)}>Next</button>}
        <button className="link small" onClick={() => { setTipsEnabled(false); setOpen(false); }}>Don't show tips</button>
      </div>
    </aside>
  );
}
