// Settings > Diagnostics: what a bug report needs, with nothing private in it.
import { useState } from "react";
import { api, type Diagnostics } from "./api";
import { dateLabel } from "./format";
import { Card, useLoad } from "./ui";

export function formatBytes(n: number | null): string {
  if (n === null) return "—";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB"];
  let value = n / 1024;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) { value /= 1024; i += 1; }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[i]}`;
}

function duration(seconds: number): string {
  if (seconds < 90) return `${seconds} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h`;
  return `${Math.round(seconds / 86400)} days`;
}

function run(r: Diagnostics["jobs"]["sync"]): string {
  if (!r) return "Never";
  return `${dateLabel(r.at, true)} · ${r.status}${r.error ? ` (${r.error})` : ""}`;
}

/** The facts as plain text, so they can be pasted into a bug report. */
export function diagnosticsText(d: Diagnostics): string {
  return [
    `Munshi ${d.version} on ${d.platform}, Python ${d.python}, up ${duration(d.uptime_seconds)}`,
    `Data: ${d.data_dir} (database ${formatBytes(d.database_bytes)}), listening on ${d.bind_address}`,
    `Schema ${d.schema_revision ?? "none"}${d.schema_up_to_date ? "" : " (NOT up to date)"}`,
    `Rows: ${Object.entries(d.counts).map(([k, v]) => `${v} ${k}`).join(", ")}`,
    `Sources: ${d.sources.email} email, ${d.sources.sms} sms, ${d.sources.statements} statement, ${d.sources.problems} with problems`,
    `Backups: ${d.backups.count}, latest ${d.backups.latest_at ?? "none"}, ${formatBytes(d.backups.folder_bytes)}`,
    `Last sync: ${run(d.jobs.sync)}`,
    `Last maintenance: ${run(d.jobs.maintenance)}`,
    `Currencies: ${d.preferences.currencies.join(", ")} (main ${d.preferences.currency}), zone ${d.preferences.timezone}`,
    `Last start error: ${d.last_start_error ?? "none"}`,
  ].join("\n");
}

export function DiagnosticsCard() {
  const d = useLoad(() => api.diagnostics(), []);
  const [copied, setCopied] = useState(false);
  const data = d.data;
  return (
    <Card
      title="Diagnostics"
      sub="For a bug report. No names, amounts, addresses or keys are in it."
      action={data && (
        <button
          className="btn ghost sm"
          onClick={() => { void navigator.clipboard.writeText(diagnosticsText(data)).then(() => setCopied(true)); }}
        >{copied ? "Copied" : "Copy"}</button>
      )}
    >
      {!data ? <p className="muted small">{d.error ?? "Loading…"}</p> : (
        <dl className="facts">
          <div className="fact"><dt>Version</dt><dd>{data.version} · Python {data.python} · {data.platform}</dd></div>
          <div className="fact"><dt>Running for</dt><dd>{duration(data.uptime_seconds)}</dd></div>
          <div className="fact"><dt>Data folder</dt><dd>{data.data_dir}</dd></div>
          <div className="fact"><dt>Database</dt><dd>{formatBytes(data.database_bytes)} · schema {data.schema_revision ?? "none"}{!data.schema_up_to_date && <span className="chip t-unclassified">not up to date</span>}</dd></div>
          <div className="fact"><dt>Stored</dt><dd>{Object.entries(data.counts).map(([k, v]) => `${v.toLocaleString()} ${k}`).join(" · ")}</dd></div>
          <div className="fact"><dt>Bank sources</dt><dd>{data.sources.email} email · {data.sources.sms} SMS · {data.sources.statements} statement{data.sources.problems > 0 && <span className="chip t-unclassified">{data.sources.problems} with problems</span>}</dd></div>
          <div className="fact"><dt>Backups</dt><dd>{data.backups.count} kept ({formatBytes(data.backups.folder_bytes)}){data.backups.latest_at ? `, latest ${dateLabel(data.backups.latest_at, true)}` : ""}</dd></div>
          <div className="fact"><dt>Last sync</dt><dd>{run(data.jobs.sync)}</dd></div>
          <div className="fact"><dt>Last maintenance</dt><dd>{run(data.jobs.maintenance)}</dd></div>
          {data.last_start_error && <div className="fact"><dt>Last start error</dt><dd>{data.last_start_error}</dd></div>}
        </dl>
      )}
    </Card>
  );
}
