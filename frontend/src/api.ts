import { getCurrency, setCurrency } from "./format";

// API client. The session lives in an HttpOnly cookie; mutating requests also send the CSRF
// token the server issued at login.

export interface AssistantConfig {
  allowed: boolean; enabled: boolean; provider: string; model: string; base_url: string;
  protect_identities: boolean; has_key: boolean; default_models: Record<string, string>;
}
export interface AssistantAnswer {
  answer: string; tools: { name: string; chars: number }[]; chars_sent: number;
  provider: string; model: string; protected: boolean;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly code: string | null = null,
  ) {
    super(message);
  }
}

let csrfToken: string | null = null;

async function request<T>(
  method: string, path: string, body?: unknown,
  raw?: { data: Blob; headers: Record<string, string> },
  retried = false,
): Promise<T> {
  // Every request reads (and every new row is written in) the currency being viewed.
  const headers: Record<string, string> = { "X-Currency": getCurrency(), ...raw?.headers };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  const res = await fetch(path, {
    method,
    headers,
    body: raw ? raw.data : body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  if (!res.ok) {
    let detail = res.statusText;
    let code: string | null = null;
    try {
      const data: unknown = await res.json();
      if (data && typeof data === "object" && "detail" in data) {
        const d = (data as { detail: unknown }).detail;
        if (typeof d === "string") detail = d;
        else if (Array.isArray(d)) {
          // Validation errors: [{loc: ["body", "category"], msg: "..."}]
          const first = d[0] as { msg?: unknown; loc?: unknown[] } | undefined;
          const field = first?.loc?.[first.loc.length - 1];
          detail = first?.msg
            ? `${typeof field === "string" ? `${field}: ` : ""}${String(first.msg).replace(/^Value error, /, "")}`
            : "Please check the form fields.";
        }
        else if (d && typeof d === "object" && "message" in d) {
          const coded = d as { message: unknown; code?: unknown };
          detail = String(coded.message);
          code = typeof coded.code === "string" ? coded.code : null;
        }
      }
    } catch {
      /* non-JSON error body */
    }
    // The server doesn't know the remembered currency: go back to the rupee once, instead of
    // failing every request until the browser's data is cleared.
    if (res.status === 422 && detail === "unknown currency" && !retried && getCurrency() !== "INR") {
      setCurrency("INR");
      return request<T>(method, path, body, raw, true);
    }
    if (res.status === 401) window.dispatchEvent(new Event("munshi:unauthorized"));
    throw new ApiError(res.status, detail, code);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const qs = (params: Record<string, string | number | boolean | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

// ---------------------------------------------------------------- types

export interface Health { status: string; version: string; setup_required: boolean }
export interface SessionInfo { username: string; csrf_token: string }
export interface SystemStatus {
  version: string; data_dir: string; schema_revision: string | null;
  schema_up_to_date: boolean; database_encrypted: boolean; bind_address: string;
}

export interface JobRunInfo { at: string; status: string; trigger: string; error: string | null }
export interface Diagnostics {
  version: string; python: string; platform: string; uptime_seconds: number; data_dir: string;
  bind_address: string; schema_revision: string | null; schema_up_to_date: boolean;
  database_bytes: number | null;
  backups: { count: number; latest_at: string | null; folder_bytes: number };
  counts: { artifacts: number; observations: number; transactions: number; statements: number };
  sources: { email: number; sms: number; statements: number; problems: number };
  jobs: { sync: JobRunInfo | null; maintenance: JobRunInfo | null };
  preferences: { currency: string; currencies: string[]; timezone: string };
  last_start_error: string | null;
}

/** An address (or @domain) the user's bank sends payment alerts from. */
export interface AlertSender { address: string; bank: string }

export interface RegularPayment {
  payee: string; category: string | null; cadence: string; payments: number; first: string; last: string;
  last_amount: number; usual_amount: number; fixed_amount: boolean; previous_amount: number | null;
  next_due: string; status: "on_time" | "late" | "stopped"; monthly_cost: number; currency: string;
}
export interface RegularPayments { items: RegularPayment[]; monthly_total: number }

export interface Person {
  id: number; name: string; relationship: string; bank_names: string[];
  suggested: boolean; evidence: string | null;
}
export interface Account {
  id: number; person_id: number; institution: string; kind: string; label: string;
  last4: string | null; currency: string; account_number: string | null; ifsc: string | null; vpas: string[];
  card_last4s: string[]; tracked: boolean; auto_created: boolean;
}
/** Currencies and time zone (Settings). Amounts are whole units, e.g. 5000 rupees or 5000 dollars. */
export interface Preferences {
  currency: string; currencies: string[]; timezone: string;
  amounts: Record<string, { review: number; salary_min: number }>;
  effective_amounts: Record<string, { review: number; salary_min: number }>;
  in_use: { code: string; transactions: number }[];
  supported: { code: string; exponent: number }[];
}
export interface PreferencesIn {
  currency: string; currencies: string[]; timezone: string;
  amounts: Record<string, { review: number; salary_min: number }>;
}

export interface Meta {
  txn_types: Record<string, string>;
  expense_categories: string[]; income_categories: string[]; investment_categories: string[];
  spend_groups: { group: string; categories: string[] }[];
  family_purposes: Record<string, string>;
  loan_purposes: Record<string, string>;
  people: Person[]; accounts: Account[]; today: string;
}

export interface CatAmount { category: string; amount: number }
/** How current the data is (Overview): newest alert, statements, last backup and its drill. */
export interface Freshness {
  warnings: string[]; missing_backup_days: string[]; offsite_backup_at: string | null;
  latest_alert: string | null; latest_sms: string | null; statements_until: string | null;
  backup: { at: string | null; restore_ok: boolean | null; failed: boolean };
}

/** A tip computed from the user's own transactions (backend ledger/tips.py). */
export interface Tip {
  id: string;
  kind: "watch" | "good" | "fix";
  title: string;
  body: string;
  link: string | null;
  params: Record<string, string>;
}

export interface Totals {
  income: number; expenses: number; investments: number; cash_withdrawn: number;
  own_transfers: number; family_out: number; family_in: number; loan_repayments: number;
  loans_out: number; loans_in: number;
  unresolved_amount: number; unresolved_in: number; unresolved_out: number; unresolved_count: number; net_cash_flow: number;
  savings_rate: number | null; invested_rate: number | null; by_category: CatAmount[]; income_by_category: CatAmount[];
}
export interface Insight { kind: string; title: string; detail: string; tone: "neutral" | "attention" | "positive" }
export interface Summary {
  start: string; end: string; totals: Totals; previous: Totals; previous_start: string; previous_end: string;
  top_merchants: { name: string; amount: number; count: number }[];
  daily_spend: { date: string; amount: number }[];
  weekday_hour: number[][];
  insights: Insight[];
  coverage: {
    institutions?: string[]; first_alert: string | null; last_alert: string | null; artifacts: Record<string, number>;
    statements: { start: string; end: string }[];
  };
}
export interface MonthRow {
  month: string; income: number; expenses: number; investments: number;
  family_out: number; family_in: number; cash_withdrawn: number;
}
export interface Monthly {
  months: MonthRow[];
  matrix: { months: string[]; rows: { category: string; values: number[] }[] };
}
export interface FlowLink { source: string; target: string; value: number }

export interface Txn {
  key: string; date: string; time_known: boolean; direction: "debit" | "credit" | "unknown";
  amount: number; currency: string; rail: string; reference: string | null; counterparty: string | null;
  status: string; txn_type: string; category: string | null; purpose: string | null;
  person_id: number | null; person: string | null; account: string | null;
  needs_review: boolean; review_reason: string | null; knowledge: string; note: string | null;
  linked_key: string | null; explanation?: string[];
  /** Things worth a second look, worked out from history; empty when none. */
  flags?: Flag[]; flagged?: boolean; flag_note?: string;
  /** What you decided for this payee before, when it was steady (review inbox only). */
  suggestion?: { txn_type: string; category: string | null; count: number; of: number } | null;
  /** The story (connected transactions) it belongs to, in lists. */
  story?: { id: number; title: string; size: number } | null;
}
export interface Flag { kind: string; label: string; detail: string }
export interface PayeeHistory {
  count: number; total: number; average: number; median: number; largest: number;
  first: string; last: string; usual_category: string | null; times_usual: number | null;
}
export interface Evidence {
  role: string; template: string; sender: string; subject: string; received_at: string;
  source: string; body: string; fields: Record<string, string | number | null>;
}
/** A purchase a refund could be money back for (asked in Review). */
export interface RefundChoice { key: string; date: string; amount: number; counterparty: string | null }

/** 2-4 transactions the user connected into one story. */
export interface Story { id: number; title: string; note: string | null; members: Txn[]; missing: number }

export interface TxnDetail extends Omit<Txn, "story"> {
  explanation: string[]; evidence: Evidence[]; refund_choices?: RefundChoice[];
  /** Added by hand (not from a bank). */
  manual: boolean;
  /** The name the bank printed, when it was renamed. */
  bank_counterparty: string | null;
  story: Story | null;
  payee_history?: PayeeHistory | null;
  /** For a transfer with family whose statement is uploaded: where the money went. */
  trail?: { sent?: TransferTrail | null; returned?: ReturnTrail | null } | null;
}

/** Where a piece of your money ended up, and the rule that placed it. */
export interface TrailStep {
  amount: number; kind: string; kind_label: string; label: string; category: string | null;
  date: string | null; holder: string | null; via: string; row: number | null;
  rule: "direct" | "pooled" | "yours_first" | "end" | string;
}
export interface TrailBucket { kind: string; label: string; amount: number }
export interface TransferTrail { key: string; summary: TrailBucket[]; final: TrailStep[]; journey: TrailStep[] }
export interface ReturnTrail { key: string; yours: number; theirs: number; from_transfers: string[] }
export interface MoneySplit {
  by_kind: TrailBucket[];
  spent_by_category: { category: string; amount: number }[];
  paid_to: { name: string; amount: number }[];
}
export interface TrailRow {
  row: number | null; date: string; direction: string; amount: number; description: string;
  category: string; your_share: number; linked_key: string | null; family_link: string | null;
}
export interface MoneyTrail {
  method: string;
  your_money: MoneySplit & { sent: number };
  holders: { person_id: number; name: string; relationship: string; received_from_you: number; your_money: MoneySplit; rows: TrailRow[] }[];
  family_links: { from: string; to: string; date: string; amount: number; how: string; your_money: number }[];
  transfers: { key: string; date: string; amount: number; to: string; summary: TrailBucket[] }[];
  unpaired_from_you: string[];
}

/** A transaction added by hand: cash spent, or a purchase someone else paid for you. */
export interface ManualInput {
  date: string; direction?: "debit" | "credit"; amount: string; description: string;
  txn_type?: "expense" | "income"; category?: string | null; paid_from: "cash" | "person";
  person_id?: number | null; person_name?: string | null; note?: string | null;
  /** The bank payment that paid this person back. */
  repays?: string;
}

export interface FamilyPerson {
  person_id: number; name: string; relationship: string; suggested: boolean;
  sent: number; received: number; net_sent: number; savings_held: number;
  loan_given_outstanding: number; borrowed_outstanding: number; household: number;
  gifts_given: number; unclassified_count: number; by_purpose: Record<string, number>;
  timeline: { key: string; date: string; direction: string; amount: number; purpose: string; purpose_label: string }[];
}
export interface LoanPerson {
  person_id: number; name: string; relationship: string;
  lent: number; repaid_to_you: number; borrowed: number; you_repaid: number;
  owed_to_you: number; you_owe: number; unclassified_count: number;
  net: number; status: "owes_you" | "you_owe" | "settled";
  repaid_to_you_before_data: number; you_repaid_before_data: number;
  timeline: { key: string; date: string; direction: string; amount: number; purpose: string; purpose_label: string }[];
}
export interface Loans {
  people: LoanPerson[]; total_owed_to_you: number; total_you_owe: number; repaid_before_data: number;
  purposes: Record<string, string>;
}

export interface SourcePlugins {
  folder: string;
  sources: { id: string; name: string; institution: string; kinds: string[]; origin: string; senders: string[]; headers: string[]; version: number }[];
  problems: { where: string; message: string }[];
}

/** A phone linked to send bank SMS. */
export interface LinkedPhone {
  id: number;
  name: string;
  linked_at: string;
  last_seen_at: string | null;
  messages: number;
}

export interface HoldingInfo {
  id: number; provider: string | null; category: string; invested: number; value: number;
  as_of: string; gain: number; gain_pct: number | null; added_since: number;
  monthly_sip: number | null; sip_this_month: number;
}
export interface LoanInfo {
  id: number; outstanding: number; as_of: string; rate_bps: number | null; emi: number | null;
  repaid_since: number; interest_since: number; months_left: number | null; payoff_by: string | null;
  interest_per_year: number; estimate: boolean;
}
export interface WorthEntry {
  label: string; amount: number | null; basis: string;
  tracked?: boolean; person_id?: number; relationship?: string | null; holding?: HoldingInfo;
  loan?: LoanInfo; lender?: string | null;
}
export interface LoanInput { name: string; lender: string | null; outstanding: number; as_of: string; rate_percent: number | null; emi: number | null }
export interface Cushion {
  monthly_need: number; months_used: number; own_liquid: number; in_family_accounts: number;
  months_own: number | null; months_with_family: number | null; basis: string;
}
export interface BudgetRow {
  id: number; category: string; limit: number; spent: number; pct: number | null; projected: number;
  status: "ok" | "on_track_to_exceed" | "over";
}
export interface HoldingInput {
  name: string; provider: string | null; category: string; invested: number; value: number;
  as_of: string; monthly_sip: number | null;
}
export interface WorthBucket {
  id: "bank" | "investments" | "family" | "lent" | "borrowed" | "loans"; label: string;
  side: "asset" | "liability"; meaning: string; total: number; entries: WorthEntry[];
}
export interface PersonRef { id: number; name: string; relationship: string }
export interface Assets {
  net_worth: number; total_assets: number; total_liabilities: number;
  buckets: WorthBucket[];
  checks: { label: string; amount: number; note: string; person_id?: number }[];
  unverified: { label: string; amount: number; note: string; person_id?: number }[];
  unverified_total: number;
  cushion: Cushion;
  similar_people: { a: PersonRef; b: PersonRef }[];
  data_from: string | null;
  today?: string;
}

export interface Rule {
  id: number; pattern: string; direction: string | null; txn_type: string | null;
  category: string | null; person_id: number | null; purpose: string | null;
}
export interface Sources {
  gmail: {
    client_secret_present: boolean; client_secret_path: string; connected: boolean;
    connect_status: string; connect_error: string | null; syncing: boolean;
    last_success_at: string | null; last_error: string | null; next_due_at: string | null;
    interval_hours: number; senders: string[];
  };
  artifacts: Record<string, number>;
  by_template: { template: string; status: string; count: number }[];
  unparsed: { subject: string; sender: string; detail: string | null; received_at: string }[];
  runs: { job: string; trigger: string; status: string; stats: Record<string, number>; error: string | null; started_at: string; finished_at: string | null }[];
  coverage: Summary["coverage"];
  orphaned_decisions: { txn_key: string; saved_at: string; answers: Record<string, string | null> }[];
  backups: { folder: string; latest: string | null; count: number };
}
export interface AuditEntry {
  id: number; at: string; actor: string; action: string;
  object_type: string | null; object_id: string | null; details: Record<string, unknown> | null;
}

export interface SpendPeriod { kind: "month" | "cycle" | "year"; key: string; label: string; start: string; end: string }
export interface SalaryCycle {
  current: SpendPeriod; previous: SpendPeriod;
  salary: { date: string; amount: number; key: string } | null;
  salary_credited: boolean; next_salary_expected: string | null;
  spent_so_far: number; days_in: number; days_total: number; previous_spent: number;
  just_closed: boolean; has_salary_data: boolean;
}
export interface SpendTxn { key: string; date: string; amount: number; counterparty: string | null; refund: boolean }
export interface SpendMerchant { merchant: string; amount: number; count: number; transactions: SpendTxn[] }
export interface SpendCategory { category: string; amount: number; previous: number; count: number; merchants: SpendMerchant[] }
export interface SpendGroup { group: string; amount: number; previous: number; count: number; categories: SpendCategory[] }
export interface Spending {
  period: SpendPeriod; previous_period: SpendPeriod; next_period: SpendPeriod;
  total: number; previous_total: number; previous_compared_to: string; count: number; days_elapsed: number;
  groups: SpendGroup[]; group_order: string[]; group_categories: Record<string, string[]>;
  trend: { months: string[]; groups: { group: string; values: number[] }[]; totals: number[] };
  not_spending: {
    income: number; investments: number; family_out: number; loans_out: number; own_transfers: number;
    cash_withdrawn: number; loan_repayments: number; unresolved_amount: number; unresolved_count: number;
  };
  data_range: { first: string | null; last: string | null };
}

export interface StatementSummary {
  id: number; file_name: string; is_own: boolean; institution: string | null;
  person: { id: number; name: string | null; relationship: string | null };
  account: string | null; holder_name: string | null;
  period_start: string | null; period_end: string | null;
  opening: number | null; closing: number | null; rows: number; uploaded_at: string;
  checks: {
    balance_chain_ok: boolean | null; totals_ok: boolean | null; mismatched_rows: number[];
    unknown_direction_rows: number; unread_lines: string[]; holder_name_matches: boolean | null;
    debits: number; credits: number;
    overlap_trimmed?: { covered_to: string; rows_dropped: number; kept_from: string };
  };
}
export interface StatementRow {
  row: number | null; date: string; description: string; counterparty: string | null;
  direction: "debit" | "credit" | "unknown"; amount: number; balance: number | null; rail: string;
  // own statements
  match?: "matched" | "statement_only" | "unlinked"; key?: string; txn_type?: string;
  category?: string | null; needs_review?: boolean; status?: string;
  // family statements
  linked_key?: string;
}
export interface StatementDetail extends StatementSummary {
  created?: boolean;
  rows_detail: StatementRow[];
  top_payees?: { name: string; amount: number }[];
  reconciliation?: {
    matched: number; statement_only: number;
    alerts_not_in_statement: { key: string; date: string; direction: string; amount: number; counterparty: string | null }[];
  };
  totals?: Totals;
  family_view?: {
    spending: number; linked_to_you: number;
    by_category: CatAmount[]; received_by_category: CatAmount[];
  };
}
export interface StatementList {
  items: StatementSummary[];
  people: { id: number; name: string; relationship: string }[];
  supported: string[];
}

export type TxnPatch = Partial<{
  txn_type: string; category: string | null; purpose: string; person_id: number | null;
  note: string; counterparty: string; refund_of: string; void: boolean; confirmed: boolean; not_duplicate: boolean; create_rule: boolean;
  loan_with_counterparty: boolean;
}>;

// ---------------------------------------------------------------- endpoints

export const api = {
  health: () => request<Health>("GET", "/api/health"),
  setup: (username: string, password: string, setupCode: string) =>
    request<{ status: string }>("POST", "/api/auth/setup", { username, password, setup_code: setupCode }),
  changePassword: (current: string, next: string, unlinkPhones: boolean) =>
    request<void>("POST", "/api/auth/password", { current_password: current, new_password: next, unlink_phones: unlinkPhones }),
  async login(username: string, password: string): Promise<SessionInfo> {
    const info = await request<SessionInfo>("POST", "/api/auth/login", { username, password });
    csrfToken = info.csrf_token;
    return info;
  },
  async me(): Promise<SessionInfo> {
    const info = await request<SessionInfo>("GET", "/api/auth/me");
    csrfToken = info.csrf_token;
    return info;
  },
  async logout(): Promise<void> {
    await request<void>("POST", "/api/auth/logout");
    csrfToken = null;
  },
  systemStatus: () => request<SystemStatus>("GET", "/api/system/status"),
  diagnostics: () => request<Diagnostics>("GET", "/api/system/diagnostics"),
  dataVersion: () => request<{ version: string }>("GET", "/api/system/data-version"),
  freshness: () => request<Freshness>("GET", "/api/system/freshness"),

  assistantConfig: () => request<AssistantConfig>("GET", "/api/assistant/config"),
  saveAssistant: (body: { enabled: boolean; provider: string; model: string; base_url: string; protect_identities: boolean; api_key?: string }) =>
    request<AssistantConfig>("PUT", "/api/assistant/config", body),
  removeAssistantKey: () => request<void>("DELETE", "/api/assistant/key"),
  testAssistant: () => request<{ reply: string }>("POST", "/api/assistant/test", {}),
  askAssistant: (messages: { role: "user" | "assistant"; content: string }[]) =>
    request<AssistantAnswer>("POST", "/api/assistant/chat", { messages }),

  meta: () => request<Meta>("GET", "/api/meta"),
  preferences: () => request<Preferences>("GET", "/api/preferences"),
  savePreferences: (body: PreferencesIn) => request<Preferences>("PUT", "/api/preferences", body),
  summary: (start: string, end: string) => request<Summary>("GET", `/api/summary${qs({ start, end })}`),
  monthly: (months = 6) => request<Monthly>("GET", `/api/monthly${qs({ months })}`),
  flow: (start: string, end: string) => request<{ links: FlowLink[] }>("GET", `/api/flow${qs({ start, end })}`),
  transactions: (p: { start?: string; end?: string; q?: string; txn_type?: string; category?: string; review?: boolean; flagged?: boolean; person_id?: number; limit?: number; offset?: number }) =>
    request<{ total: number; items: Txn[] }>("GET", `/api/transactions${qs(p)}`),
  transaction: (key: string) => request<TxnDetail>("GET", `/api/transactions/${encodeURIComponent(key)}`),
  trail: () => request<MoneyTrail>("GET", "/api/trail"),
  addManual: (body: ManualInput) => request<TxnDetail>("POST", "/api/manual-transactions", body),
  deleteManual: (key: string) => request<void>("DELETE", `/api/manual-transactions/${encodeURIComponent(key)}`),
  connect: (key: string, body: { keys: string[]; title?: string; note?: string }) =>
    request<TxnDetail>("POST", `/api/transactions/${encodeURIComponent(key)}/connect`, body),
  disconnect: (key: string) => request<TxnDetail>("DELETE", `/api/transactions/${encodeURIComponent(key)}/connect`),
  updateStory: (id: number, body: { title?: string; note?: string | null }) =>
    request<{ id: number; title: string; note: string | null }>("PATCH", `/api/groups/${id}`, body),
  updateTransaction: (key: string, patch: TxnPatch) =>
    request<TxnDetail>("PATCH", `/api/transactions/${encodeURIComponent(key)}`, patch),
  review: () => request<{ items: (Txn & { explanation: string[]; refund_choices?: RefundChoice[] })[] }>("GET", "/api/review"),
  flags: (days = 90) => request<{ items: Txn[]; counts: Record<string, number>; days: number }>("GET", `/api/flags${qs({ days })}`),
  flagTxn: (key: string, flagged: boolean, note = "") =>
    request<{ flagged: boolean }>("POST", `/api/transactions/${encodeURIComponent(key)}/flag`, { flagged, note }),
  flagOk: (key: string, ok: boolean) =>
    request<{ ok: boolean }>("POST", `/api/transactions/${encodeURIComponent(key)}/flag-ok`, { ok }),
  family: () => request<{ people: FamilyPerson[]; purposes: Record<string, string> }>("GET", "/api/family"),
  assets: () => request<Assets>("GET", "/api/assets"),
  loans: () => request<Loans>("GET", "/api/loans"),

  addPerson: (body: { name: string; relationship: string; bank_names: string[]; account_number?: string; ifsc?: string; vpa?: string }) =>
    request<Person>("POST", "/api/people", body),
  updatePerson: (id: number, body: Partial<{ name: string; relationship: string; bank_names: string[]; confirm: boolean }>) =>
    request<Person>("PATCH", `/api/people/${id}`, body),
  deletePerson: (id: number) => request<void>("DELETE", `/api/people/${id}`),
  mergePerson: (id: number, into: number) => request<Person>("POST", `/api/people/${id}/merge`, { into }),
  updateAccount: (id: number, body: Partial<{ label: string; account_number: string; ifsc: string; tracked: boolean; kind: string }>) =>
    request<Account>("PATCH", `/api/accounts/${id}`, body),
  rules: () => request<{ items: Rule[] }>("GET", "/api/rules"),
  addRule: (body: Omit<Rule, "id">) => request<{ id: number; matches: number }>("POST", "/api/rules", body),
  deleteRule: (id: number) => request<void>("DELETE", `/api/rules/${id}`),

  sources: () => request<Sources>("GET", "/api/sources"),
  gmailClientFile: () => request<{ status: string; from: string }>("POST", "/api/sources/gmail/client-file"),
  gmailConnect: () => request<{ status: string; error: string | null }>("POST", "/api/sources/gmail/connect"),
  gmailDisconnect: () => request<{ status: string }>("POST", "/api/sources/gmail/disconnect"),
  gmailSync: () => request<{ started: boolean }>("POST", "/api/sources/gmail/sync"),
  senders: () => request<{ items: AlertSender[] }>("GET", "/api/senders"),
  addSender: (body: AlertSender) => request<{ items: AlertSender[] }>("POST", "/api/senders", body),
  removeSender: (address: string) => request<{ items: AlertSender[] }>("DELETE", `/api/senders/${encodeURIComponent(address)}`),
  sourcePlugins: () => request<SourcePlugins>("GET", "/api/source-plugins"),
  reloadSourcePlugins: () =>
    request<{ sources: number; problems: number; transactions: number; needs_review: number }>("POST", "/api/source-plugins/reload"),
  reprocess: () => request<{ transactions: number; needs_review: number }>("POST", "/api/sources/reprocess"),

  spending: (period?: string) => request<Spending>("GET", `/api/spending${qs({ period })}`),
  salaryCycle: () => request<SalaryCycle>("GET", "/api/salary-cycle"),
  regularPayments: () => request<RegularPayments>("GET", "/api/recurring"),
  tips: () => request<{ items: Tip[] }>("GET", "/api/tips"),
  statements: () => request<StatementList>("GET", "/api/statements"),
  statement: (id: number) => request<StatementDetail>("GET", `/api/statements/${id}`),
  // The PDF or CSV goes as the raw body (no base64): person and file name in the query, the PDF's
  // password (if any) in a header, never in the URL.
  uploadStatement: (p: { person_id: number; file: File; password?: string }) =>
    request<StatementDetail>("POST", `/api/statements${qs({ person_id: p.person_id, file_name: p.file.name })}`, undefined, {
      data: p.file,
      headers: { "Content-Type": /\.csv$/i.test(p.file.name) ? "text/csv" : "application/pdf", ...(p.password ? { "X-Statement-Password": p.password } : {}) },
    }),
  deleteStatement: (id: number) => request<void>("DELETE", `/api/statements/${id}`),
  addHolding: (body: HoldingInput) => request<WorthEntry>("POST", "/api/holdings", body),
  updateHolding: (id: number, body: Partial<HoldingInput>) => request<WorthEntry>("PATCH", `/api/holdings/${id}`, body),
  deleteHolding: (id: number) => request<void>("DELETE", `/api/holdings/${id}`),
  loanAccounts: () => request<{ items: WorthEntry[] }>("GET", "/api/loan-accounts"),
  addLoan: (body: LoanInput) => request<{ items: WorthEntry[] }>("POST", "/api/loan-accounts", body),
  updateLoan: (id: number, body: Partial<LoanInput>) => request<{ items: WorthEntry[] }>("PATCH", `/api/loan-accounts/${id}`, body),
  deleteLoan: (id: number) => request<void>("DELETE", `/api/loan-accounts/${id}`),
  budgets: () => request<{ items: BudgetRow[]; categories: string[] }>("GET", "/api/budgets"),
  setBudget: (category: string, limit: number) => request<{ items: BudgetRow[] }>("PUT", "/api/budgets", { category, limit }),
  deleteBudget: (id: number) => request<void>("DELETE", `/api/budgets/${id}`),
  devices: () => request<{ items: LinkedPhone[]; server_names: string[]; apk_available: boolean }>("GET", "/api/devices"),
  pairPhone: () => request<{ code: string; expires_in: number }>("POST", "/api/devices/pair"),
  iphoneKey: (name: string) => request<{ token: string }>("POST", "/api/devices/key", { name }),
  unlinkPhone: (id: number) => request<void>("DELETE", `/api/devices/${id}`),
  apkUrl: "/api/app/android.apk",
  audit: (limit = 200) => request<{ items: AuditEntry[] }>("GET", `/api/audit${qs({ limit })}`),
};

/** Download URLs (plain links: the browser saves the file with the session cookie). */
export const exportUrls = {
  // A plain link can't send the X-Currency header, so the currency goes in the address.
  transactionsCsv: (filters: Record<string, string | undefined>) => `/api/export/transactions.csv${qs({ ...filters, currency: getCurrency() })}`,
  everything: "/api/export/all.json",
  caPack: (taxYear: number) => `/api/export/ca-pack.zip${qs({ tax_year: taxYear, currency: getCurrency() })}`,
};
