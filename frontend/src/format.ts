// Formatting helpers. Amounts arrive as integer minor units (paise, cents, yen...) of one
// currency, the one being viewed, and are never converted through floats for arithmetic, only
// for display.

// ---------------------------------------------------------------- the current currency

/** Decimal places of each currency's minor unit. Anything not listed has two. */
const EXPONENTS: Record<string, number> = {
  JPY: 0, KRW: 0, VND: 0, CLP: 0, ISK: 0, UGX: 0, PYG: 0, XAF: 0, XOF: 0, RWF: 0,
  BHD: 3, KWD: 3, OMR: 3, JOD: 3, TND: 3,
};

export const exponentOf = (code: string): number => EXPONENTS[code] ?? 2;

const CURRENCY_KEY = "munshi-currency";

/** A code this browser can format. What is stored in the browser is not trusted: a stale or
 * edited value would make every request fail and every amount throw. */
function usable(code: string | null | undefined): code is string {
  if (!code || !/^[A-Z]{3}$/.test(code)) return false;
  try { new Intl.NumberFormat("en", { style: "currency", currency: code }); return true; } catch { return false; }
}

let currency = (() => {
  try {
    const saved = localStorage.getItem(CURRENCY_KEY);
    return usable(saved) ? saved : "INR";
  } catch { return "INR"; }
})();

/** The currency every figure is shown (and every request read) in. */
export function getCurrency(): string {
  return currency;
}

export function setCurrency(code: string): void {
  if (!usable(code)) return;
  currency = code;
  try { localStorage.setItem(CURRENCY_KEY, code); } catch { /* ignore */ }
}

/** Indian digit grouping (1,23,456) belongs to the rupee; every other currency follows the
 * reader's own locale. */
let readerLocale: string | undefined; // undefined: the browser's own
const localeFor = (code: string): string | undefined => (code === "INR" ? "en-IN" : readerLocale);

/** Override the reader's locale (tests; the browser's own is used otherwise). */
export function setLocale(locale: string | undefined): void {
  readerLocale = locale;
  formatters.clear();
}

const formatters = new Map<string, Intl.NumberFormat>();
function numberFormat(code: string, decimals: number, compact = false): Intl.NumberFormat {
  const key = `${code}|${decimals}|${compact}`;
  let f = formatters.get(key);
  if (!f) {
    f = new Intl.NumberFormat(localeFor(code), {
      style: "currency", currency: code, currencyDisplay: "narrowSymbol",
      minimumFractionDigits: compact ? 0 : decimals,
      maximumFractionDigits: compact ? 1 : decimals,
      ...(compact ? { notation: "compact" as const } : {}),
    });
    formatters.set(key, f);
  }
  return f;
}

/** "₹", "$", "CHF"...: what precedes an amount. */
export function currencySymbol(code: string = currency): string {
  const part = numberFormat(code, 0).formatToParts(0).find((p) => p.type === "currency");
  return part?.value ?? code;
}

// Privacy switch for showing the site to someone else: while on, every amount reads
// "₹ ••••" (with the current currency's symbol). Kept in this tab's session storage, so a reload
// keeps it; a new tab starts shown.
const HIDE_KEY = "munshi-hide-amounts";
const mask = () => `${currencySymbol()} ••••`;
let amountsHidden = (() => {
  try { return sessionStorage.getItem(HIDE_KEY) === "1"; } catch { return false; }
})();

export function areAmountsHidden(): boolean {
  return amountsHidden;
}

export function setAmountsHidden(hide: boolean): void {
  amountsHidden = hide;
  try { sessionStorage.setItem(HIDE_KEY, hide ? "1" : "0"); } catch { /* ignore */ }
}

/** ₹1,23,456.78 / $1,234.56 (or without the minor units when `whole`). */
export function money(minor: number, opts: { whole?: boolean; sign?: boolean } = {}): string {
  if (amountsHidden) return mask();
  const exp = exponentOf(currency);
  const abs = Math.abs(Math.round(minor)) / 10 ** exp;
  const body = numberFormat(currency, opts.whole ? 0 : exp).format(abs);
  if (minor < 0) return `−${body}`;
  return opts.sign && minor > 0 ? `+${body}` : body;
}

/** Compact: ₹1.2L and ₹3.4Cr for rupees, $1.2K / €3.4M and so on for the rest. */
export function moneyShort(minor: number): string {
  if (amountsHidden) return mask();
  const r = Math.abs(minor) / 10 ** exponentOf(currency);
  const sign = minor < 0 ? "−" : "";
  const sym = currencySymbol();
  if (currency === "INR") {
    if (r >= 1e7) return `${sign}${sym}${(r / 1e7).toFixed(r >= 1e8 ? 0 : 1)}Cr`;
    if (r >= 1e5) return `${sign}${sym}${(r / 1e5).toFixed(r >= 1e6 ? 0 : 1)}L`;
    if (r >= 1e3) return `${sign}${sym}${(r / 1e3).toFixed(r >= 1e4 ? 0 : 1)}k`;
  } else if (r >= 1e3) {
    return `${sign}${numberFormat(currency, 0, true).format(r)}`;
  }
  if (r > 0 && r < 1) return `${sign}<${sym}1`;
  return `${sign}${numberFormat(currency, 0).format(Math.round(r))}`;
}

// ---------------------------------------------------------------- dates

// Fixed names: browsers disagree on "Sep" vs "Sept", and the server writes "Sep".
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// The user's own time zone (Settings), the one the server cuts days by.
let timeZone = "Asia/Kolkata";
let zoneParts: Intl.DateTimeFormat | null = null;

export function setTimeZone(zone: string): void {
  timeZone = zone;
  zoneParts = null;
}

function partsIn(): Intl.DateTimeFormat {
  zoneParts ??= new Intl.DateTimeFormat("en-GB", {
    timeZone, year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", hourCycle: "h23",
  });
  return zoneParts;
}

/** "15 Oct 2026" (or "15 Oct 2026, 14:05"), in the user's time zone. A bare "YYYY-MM-DD" is a
 * calendar day, shown as it is. */
export function dateLabel(iso: string, withTime = false): string {
  const plain = /^\d{4}-\d{2}-\d{2}$/.test(iso);
  const fmt = plain
    ? new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", year: "numeric", month: "numeric", day: "numeric" })
    : partsIn();
  const parts = Object.fromEntries(
    fmt.formatToParts(new Date(plain ? `${iso}T12:00:00Z` : iso)).map((p) => [p.type, p.value]),
  );
  const day = `${Number(parts.day)} ${MONTHS[Number(parts.month) - 1]} ${parts.year}`;
  return withTime && !plain ? `${day}, ${parts.hour}:${parts.minute}` : day;
}

/** Text typed into an amount box ("1,234.50") as minor units of the current currency. */
export function toMinor(text: string): number {
  return Math.round(Number(text.replace(/,/g, "")) * 10 ** exponentOf(currency));
}

/** Minor units as whole units for an amount box (rounded). */
export function toUnits(minor: number): string {
  return String(Math.round(minor / 10 ** exponentOf(currency)));
}

/** Minor units as the number a person would type ("6480" or "12.5"). */
export function toTyped(minor: number): string {
  return String(minor / 10 ** exponentOf(currency));
}

/** "Oct 26" for "2026-10". */
export function monthLabel(ym: string): string {
  const [y, m] = ym.split("-").map(Number);
  return `${MONTHS[(m ?? 1) - 1]} ${String(y).slice(2)}`;
}

/** "15 Oct" — a short day label for ranges within one year. */
export function dayLabel(iso: string): string {
  const [, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MONTHS[(m ?? 1) - 1]}`;
}

// Bank and payment acronyms stay upper case ("FIN NSE CLEARING" -> "Fin NSE Clearing").
const ACRONYMS = new Set([
  "NSE", "BSE", "ATM", "UPI", "SIP", "LIC", "IMPS", "NEFT", "RTGS", "NACH",
  "EMI", "KYC", "HUF", "GST", "PF", "EPF", "PPF", "NPS", "FD", "RD", "IOC", "BPCL", "HPCL", "AWS", "IRCTC",
]);

export function titleCase(s: string | null | undefined): string {
  if (!s) return "";
  return s.replace(/[A-Za-z0-9]+/g, (w) => {
    const up = w.toUpperCase();
    if (ACRONYMS.has(up) || /\d/.test(w)) return up; // codes like ATMX0001 stay as printed
    return up.charAt(0) + w.slice(1).toLowerCase();
  });
}

export function pctChange(now: number, before: number): number | null {
  if (!before) return null;
  return (now - before) / Math.abs(before);
}

// ---------------------------------------------------------------- periods

export interface Period { id: string; label: string; start: string; end: string }

const iso = (d: Date) => d.toISOString().slice(0, 10);

export function periods(todayIso: string): Period[] {
  const t = new Date(`${todayIso}T00:00:00Z`);
  const y = t.getUTCFullYear();
  const m = t.getUTCMonth();
  const monthStart = new Date(Date.UTC(y, m, 1));
  const lastStart = new Date(Date.UTC(y, m - 1, 1));
  const lastEnd = new Date(Date.UTC(y, m, 0));
  const q3Start = new Date(Date.UTC(y, m - 2, 1));
  return [
    { id: "month", label: "This month", start: iso(monthStart), end: todayIso },
    { id: "last", label: "Last month", start: iso(lastStart), end: iso(lastEnd) },
    { id: "3m", label: "3 months", start: iso(q3Start), end: todayIso },
    // Your financial year is the calendar year (1 Jan - 31 Dec).
    { id: "fy", label: `FY ${y}`, start: `${y}-01-01`, end: `${y}-12-31` },
  ];
}
