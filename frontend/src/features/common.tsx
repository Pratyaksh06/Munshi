// Small pieces several pages share.
import { type Meta } from "../api";
import { dateLabel } from "../format";

export type Nav = (page: string, params?: Record<string, string>) => void;

export const TYPE_TONE: Record<string, string> = {
  expense: "t-expense", income: "t-income", transfer_own: "t-own", family: "t-family",
  investment: "t-invest", cash_withdrawal: "t-cash", loan_repayment: "t-loan", loan: "t-loan", refund: "t-refund",
  failed: "t-failed", unclassified: "t-unclassified",
};

export function TypeChip({ type, meta }: { type: string; meta: Meta | null }) {
  return <span className={`chip ${TYPE_TONE[type] ?? ""}`}>{meta?.txn_types[type] ?? type}</span>;
}

export function banksText(banks?: string[]): string {
  if (!banks?.length) return "No source yet";
  return banks.map((b) => b.charAt(0).toUpperCase() + b.slice(1)).join(", ");
}

export function coverageText(c: { first_alert: string | null; last_alert: string | null; statements?: { start: string; end: string }[] }): string {
  const starts = [c.first_alert?.slice(0, 10), ...(c.statements ?? []).map((s) => s.start)].filter((x): x is string => !!x).sort();
  const ends = [c.last_alert?.slice(0, 10), ...(c.statements ?? []).map((s) => s.end)].filter((x): x is string => !!x).sort();
  if (!starts.length) return "No data yet.";
  const label = (d: string) => dateLabel(`${d}T12:00:00+05:30`);
  return `Data from ${label(starts[0]!)} to ${label(ends[ends.length - 1]!)}.`;
}

export function ago(iso: string): string {
  const mins = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

/** How current the numbers are, so a stopped import or failed backup can't hide. */
