// "Share of a total" charts: a hairline ring beside a bare table.
import { useState, type ReactNode } from "react";
import { money } from "./format";

export interface ShareItem {
  id: string;
  label: string;
  amount: number;
  color: string;
  /** Printed instead of the amount, e.g. a leading minus sign. */
  sign?: string;
  hint?: string;
}

/** A line that sits under the shares but isn't one of them (such as "You owe"). */
export interface ShareExtra { label: string; text: string; pct?: string; color: string }

interface Props {
  items: ShareItem[];
  /** What the percentages are of. */
  total: number;
  centerLabel: string;
  centerValue?: number;
  onPick?: (id: string) => void;
  extra?: ShareExtra;
  foot?: ReactNode;
}

const pctOf = (v: number, total: number) => (total ? `${Math.round((v / total) * 100)}%` : "");

export function PlainShare(props: Props) {
  const [hover, setHover] = useState<string | null>(null);
  const live = props.items.filter((i) => i.amount > 0);
  if (!live.length) return null;
  const common = { ...props, items: live, hover, setHover };
  return <RingShare {...common} />;
}

interface Inner extends Props { hover: string | null; setHover: (id: string | null) => void }

function useRow(p: Inner) {
  const dim = (id: string) => (p.hover !== null && p.hover !== id ? "dim" : "");
  const bind = (id: string) => ({
    onMouseEnter: () => p.setHover(id), onMouseLeave: () => p.setHover(null),
    onFocus: () => p.setHover(id), onBlur: () => p.setHover(null),
    onClick: () => p.onPick?.(id),
  });
  return { dim, bind };
}

// ---------------------------------------------------------------- ring and table

function RingShare(p: Inner) {
  const { dim, bind } = useRow(p);
  const sum = p.items.reduce((s, i) => s + i.amount, 0);
  const R = 74, C = 2 * Math.PI * R;
  let used = 0;
  const shownValue = p.hover ? p.items.find((i) => i.id === p.hover)!.amount : (p.centerValue ?? p.total);
  return (
    <div className="sh-min">
      <svg viewBox="0 0 200 200" className="sh-ring" role="img"
        aria-label={p.items.map((i) => `${i.label} ${pctOf(i.amount, p.total)}`).join(", ")}>
        <circle cx="100" cy="100" r={R} className="sh-ring-bg" />
        {p.items.map((i) => {
          const len = (i.amount / sum) * C;
          const el = (
            <circle key={i.id} cx="100" cy="100" r={R} fill="none" stroke={i.color} strokeWidth={14}
              strokeDasharray={`${Math.max(len - 1.5, 0.5)} ${C}`} strokeDashoffset={-used}
              transform="rotate(-90 100 100)" className={`sh-arc ${dim(i.id)}`} />
          );
          used += len;
          return el;
        })}
        <text x="100" y="94" textAnchor="middle" className="sh-ring-label">{p.hover ? p.items.find((i) => i.id === p.hover)!.label : p.centerLabel}</text>
        <text x="100" y="118" textAnchor="middle" className="sh-ring-total">{money(shownValue, { whole: true })}</text>
      </svg>
      <table className="sh-sheet">
        <tbody>
          {p.items.map((i) => (
            <tr key={i.id} className={dim(i.id)} {...bind(i.id)}>
              <td><i style={{ background: i.color }} aria-hidden="true" /></td>
              <th scope="row">{p.onPick ? <button type="button" {...bind(i.id)}>{i.label}</button> : i.label}</th>
              <td className="num">{i.sign ?? ""}{money(i.amount, { whole: true })}</td>
              <td className="num pct">{pctOf(i.amount, p.total)}</td>
            </tr>
          ))}
          {p.extra && (
            <tr className="sh-extra">
              <td><i style={{ background: p.extra.color }} aria-hidden="true" /></td>
              <th scope="row">{p.extra.label}</th>
              <td className="num">{p.extra.text}</td>
              <td className="num pct">{p.extra.pct}</td>
            </tr>
          )}
        </tbody>
      </table>
      {p.foot && <p className="sh-foot muted small">{p.foot}</p>}
    </div>
  );
}
