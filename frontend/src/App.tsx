import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeftRight, Cable, ChartPie, Eye, EyeOff, FileBarChart, FileText, GitBranch, Inbox, Landmark, LayoutDashboard, LogOut, Moon, Settings, Sun, Users } from "lucide-react";
import { api, ApiError, type Meta, type Preferences, type SessionInfo } from "./api";
import { areAmountsHidden, getCurrency, setAmountsHidden, setCurrency, setTimeZone } from "./format";
import { Family } from "./features/family";
import { Overview } from "./features/overview";
import { Reports } from "./features/reports";
import { Review } from "./features/review";
import { SettingsPage } from "./features/settings";
import { SourcesPage } from "./features/sources";
import { Transactions } from "./features/transactions";
import { TxnDrawer } from "./features/txn-drawer";
import { NetWorthPage } from "./networth";
import { SpendingPage } from "./spending";
import { StatementsPage } from "./statements";
import { MoneyTrailPage } from "./trail";
import { AskButton, AskDrawer, useAssistantConfig } from "./assistant";
import { TipToast } from "./tips";
import { installGlass } from "./glass";
import { useVoice } from "./skin";
import { CurrencyContext, RefreshContext, Skeleton, useLoad } from "./ui";

type Phase =
  | { kind: "loading" }
  | { kind: "unreachable" }
  | { kind: "setup" }
  | { kind: "login" }
  | { kind: "app"; session: SessionInfo };

export function App() {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });

  const resolve = useCallback(async () => {
    try {
      const health = await api.health();
      if (health.setup_required) return setPhase({ kind: "setup" });
      try {
        setPhase({ kind: "app", session: await api.me() });
      } catch {
        setPhase({ kind: "login" });
      }
    } catch {
      setPhase({ kind: "unreachable" });
    }
  }, []);

  useEffect(() => { void resolve(); }, [resolve]);
  useEffect(() => installGlass(), []);
  // While the service restarts (an update, the watchdog), keep trying instead of waiting for a click.
  useEffect(() => {
    if (phase.kind !== "unreachable") return;
    const id = setInterval(() => void resolve(), 5000);
    return () => clearInterval(id);
  }, [phase.kind, resolve]);
  useEffect(() => {
    const onUnauthorized = () => setPhase((p) => (p.kind === "app" ? { kind: "login" } : p));
    window.addEventListener("munshi:unauthorized", onUnauthorized);
    return () => window.removeEventListener("munshi:unauthorized", onUnauthorized);
  }, []);

  switch (phase.kind) {
    case "loading":
      return <Centered><div className="loader" aria-label="Loading" /></Centered>;
    case "unreachable":
      return (
        <Centered>
          <AuthCard title="Can't reach Munshi" subtitle="The background service isn't responding.">
            <p className="muted">It restarts automatically within 5 minutes, and this page reconnects on its own. If it doesn't, restart your computer.</p>
            <button className="btn primary" onClick={() => void resolve()}>Retry</button>
          </AuthCard>
        </Centered>
      );
    case "setup":
      return <SetupScreen onDone={(session) => setPhase(session ? { kind: "app", session } : { kind: "login" })} />;
    case "login":
      return <LoginScreen onLogin={(session) => setPhase({ kind: "app", session })} />;
    case "app":
      return <Shell session={phase.session} onLogout={() => setPhase({ kind: "login" })} />;
  }
}

/* ---------------------------------------------------------------- auth screens */

function Centered({ children }: { children: React.ReactNode }) {
  return <main className="centered">{children}</main>;
}

/** Sign-in screens: a short intro on the left, the form on the right. */
function AuthCard(props: { title: string; subtitle: string; children: React.ReactNode }) {
  return (
    <div className="auth-wrap">
      <div className="auth-hero">
        <h1>Your money, on your own computer.</h1>
        <p>Bank alerts and statements are read here, matched against each other, and kept in an encrypted database that never leaves this machine.</p>
      </div>
      <section className="auth-card" aria-labelledby="auth-title">
        <Brand />
        <h1 id="auth-title">{props.title}</h1>
        <p className="muted">{props.subtitle}</p>
        {props.children}
      </section>
    </div>
  );
}

function Brand() {
  return (
    <div className="brand">
      <span className="wordmark">Munshi</span>
    </div>
  );
}

function errorText(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  return "Something went wrong. Is the service running?";
}

export function SetupScreen({ onDone }: { onDone: (session: SessionInfo | null) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const tooShort = password.length > 0 && password.length < 12;
  const mismatch = confirm.length > 0 && confirm !== password;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (password.length < 12 || password !== confirm) return;
    setBusy(true);
    setError(null);
    try {
      await api.setup(username.trim(), password, code);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
      return;
    }
    // Signed straight in: no second form asking for what was just typed.
    try {
      onDone(await api.login(username.trim(), password));
    } catch {
      onDone(null);
    }
  }

  return (
    <Centered>
      <AuthCard title="Set up Munshi" subtitle="Create the login for this computer. Your data stays on it, encrypted.">
        <form onSubmit={(e) => void submit(e)} className="form">
          <label>Setup code
            <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" required maxLength={32} placeholder="XXXXX-XXXXX" />
            <span className="hint">Shown by the installer (or <code>munshi init</code>) in its window.</span>
          </label>
          <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required maxLength={64} /></label>
          <label>Password
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" required aria-invalid={tooShort} />
            <span className={tooShort ? "hint warn" : "hint"}>At least 12 characters.</span>
          </label>
          <label>Confirm password
            <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required aria-invalid={mismatch} />
            {mismatch && <span className="hint warn">Passwords don't match.</span>}
          </label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="btn primary" disabled={busy || tooShort || mismatch || !confirm || !code.trim()}>{busy ? "Creating…" : "Create login"}</button>
        </form>
      </AuthCard>
    </Centered>
  );
}

function LoginScreen({ onLogin }: { onLogin: (s: SessionInfo) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onLogin(await api.login(username.trim(), password));
    } catch (err) {
      setError(errorText(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Centered>
      <AuthCard title="Welcome back" subtitle="Sign in to continue.">
        <form onSubmit={(e) => void submit(e)} className="form">
          <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required autoFocus /></label>
          <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="btn primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>
      </AuthCard>
    </Centered>
  );
}

/* ---------------------------------------------------------------- app shell */

const NAV = [
  { id: "overview", label: "Overview", icon: LayoutDashboard, group: "Money", hint: "Where your money came from and where it went" },
  { id: "spending", label: "Spending", icon: ChartPie, group: "Money", hint: "Spending by group, category and merchant" },
  { id: "transactions", label: "Transactions", icon: ArrowLeftRight, group: "Money", hint: "Every payment, searchable" },
  { id: "review", label: "Review inbox", icon: Inbox, group: "Money", hint: "Items waiting for your answer" },
  { id: "family", label: "Family & loans", icon: Users, group: "People", hint: "Money with family, and who owes whom" },
  { id: "trail", label: "Money trail", icon: GitBranch, group: "People", hint: "Where the money you sent to family went next" },
  { id: "assets", label: "Net worth", icon: Landmark, group: "People", hint: "What you own and what you owe" },
  { id: "reports", label: "Reports", icon: FileBarChart, group: "Data", hint: "Month-by-month figures and exports" },
  { id: "statements", label: "Statements", icon: FileText, group: "Data", hint: "Bank statements, checked against your alerts" },
  { id: "sources", label: "Sources & sync", icon: Cable, group: "Data", hint: "Where the data comes from, and backups" },
  { id: "settings", label: "Settings", icon: Settings, group: "Data", hint: "People, rules, password and history" },
] as const;

type PageId = (typeof NAV)[number]["id"];

function parseHash(): { page: PageId; params: Record<string, string> } {
  const [id, query] = window.location.hash.slice(1).split("?");
  const page = (NAV.some((n) => n.id === id) ? id : "overview") as PageId;
  return { page, params: Object.fromEntries(new URLSearchParams(query ?? "")) };
}

const POLL_MS = 20_000;

function Shell(props: { session: SessionInfo; onLogout: () => void }) {
  // The provider must wrap every component that loads data (including the shell's own
  // people/accounts list), otherwise those loads never see edits.
  const [version, setVersion] = useState(0);
  const [synced, setSynced] = useState(() => Date.now());
  const bump = useCallback(() => { setVersion((v) => v + 1); setSynced(Date.now()); }, []);

  // Live data: a cheap fingerprint is polled while the tab is visible, and checked at once when
  // you come back to the tab. When a sync, an import or an edit in another window changes the
  // data, every page reloads what it shows; forms and open panels keep their state.
  const seen = useRef<string | null>(null);
  useEffect(() => {
    let stopped = false;
    const check = async () => {
      if (document.hidden) return;
      try {
        const { version: v } = await api.dataVersion();
        if (stopped) return;
        if (seen.current !== null && v !== seen.current) bump();
        else setSynced(Date.now());
        seen.current = v;
      } catch { /* offline or signed out: the next check retries */ }
    };
    void check();
    const id = setInterval(() => void check(), POLL_MS);
    const onVisible = () => { if (!document.hidden) void check(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { stopped = true; clearInterval(id); document.removeEventListener("visibilitychange", onVisible); };
  }, [bump]);

  return (
    <RefreshContext.Provider value={{ version, bump }}>
      <ShellBody {...props} synced={synced} />
    </RefreshContext.Provider>
  );
}

function ShellBody({ session, onLogout, synced }: { session: SessionInfo; onLogout: () => void; synced: number }) {
  const [route, setRoute] = useState(parseHash);
  const [txnKey, setTxnKey] = useState<string | null>(null);
  const assist = useAssistantConfig();
  const voice = useVoice();
  const [asking, setAsking] = useState(false);
  // Currency and time zone come first: nothing is drawn until the figures know which currency
  // they are in. Switching currency redraws the whole page (the key below) and reloads the data.
  const [prefs, setPrefs] = useState<Preferences | null>(null);
  const [cur, setCur] = useState(getCurrency);
  const [prefsError, setPrefsError] = useState<string | null>(null);
  const applyPrefs = useCallback((p: Preferences) => {
    setTimeZone(p.timezone);
    const mine = p.currencies.includes(getCurrency()) ? getCurrency() : p.currency;
    setCurrency(mine);
    setCur(mine);
    setPrefs(p);
  }, []);
  useEffect(() => {
    api.preferences().then(applyPrefs).catch((e: unknown) => setPrefsError(e instanceof Error ? e.message : "Could not load settings"));
  }, [applyPrefs]);
  const switchCurrency = useCallback((code: string) => {
    setCurrency(code);
    setCur(code);
  }, []);
  const meta = useLoad(() => (prefs ? api.meta() : Promise.resolve(null)), [prefs, cur]);
  const review = useLoad(() => (prefs ? api.review() : Promise.resolve(null)), [prefs, cur]);

  const [theme, setTheme] = useState<"light" | "dark" | null>(() => {
    try {
      const saved = localStorage.getItem("munshi-theme");
      return saved === "light" || saved === "dark" ? saved : null;
    } catch { return null; }
  });
  const [systemDark, setSystemDark] = useState(() => window.matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    const query = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setSystemDark(query.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  const isDark = theme ? theme === "dark" : systemDark;
  useEffect(() => {
    document.documentElement.dataset.theme = isDark ? "dark" : "light";
    try { if (theme) localStorage.setItem("munshi-theme", theme); else localStorage.removeItem("munshi-theme"); } catch { /* ignore */ }
  }, [theme, isDark]);

  // Hide every amount while the site is shown to someone else. The format helpers read the
  // flag directly, so the page, drawer and tips remount (via their key) to redraw with it.
  const [hidden, setHidden] = useState(areAmountsHidden);
  const toggleAmounts = () => {
    setAmountsHidden(!hidden);
    setHidden(!hidden);
  };

  const nav = useCallback((page: string, params: Record<string, string> = {}) => {
    const q = new URLSearchParams(params).toString();
    history.pushState(null, "", `#${page}${q ? `?${q}` : ""}`);
    setRoute({ page: page as PageId, params });
    window.scrollTo({ top: 0 });
  }, []);

  useEffect(() => {
    const onPop = () => setRoute(parseHash());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  async function logout() {
    try { await api.logout(); } finally { onLogout(); }
  }

  const current = NAV.find((n) => n.id === route.page)!;
  const reviewCount = review.data?.items.length ?? 0;
  const currencyChoices = prefs ? prefs.currencies : [];
  const groups = [...new Set(NAV.map((n) => n.group))];

  return (
    <CurrencyContext.Provider value={cur}>
      <a className="skip-link" href="#main">Skip to content</a>
      <div className="shell">
        <aside className="sidebar">
          <Brand />
          <nav aria-label="Main" className="nav-list">
            {groups.map((g) => (
              <div key={g} className="nav-group">
                <span className="nav-group-label">{g}</span>
                {NAV.filter((n) => n.group === g).map((item) => {
                  const Icon = item.icon;
                  return (
                    <a key={item.id} href={`#${item.id}`} data-id={item.id}
                      className={item.id === route.page ? "nav active" : "nav"} title={item.label}
                      aria-current={item.id === route.page ? "page" : undefined}
                      onClick={(e) => { e.preventDefault(); nav(item.id); }}>
                      <Icon className="nav-icon" size={18} aria-hidden="true" />
                      <span>{item.label}</span>
                      {item.id === "review" && reviewCount > 0 && <span className="count" aria-label={`${reviewCount} waiting`}>{reviewCount}</span>}
                    </a>
                  );
                })}
              </div>
            ))}
          </nav>
          <div className="sidebar-foot">
            <span className="user-chip" title="Signed in"><span className="user-avatar" aria-hidden="true">{session.username.charAt(0).toUpperCase()}</span>{session.username}</span>
            <span className="row-actions">
              {assist?.allowed && assist.enabled && <AskButton onClick={() => setAsking(true)} />}
              <button className="icon-btn" onClick={toggleAmounts} aria-pressed={hidden}
                aria-label={hidden ? "Show amounts" : "Hide amounts"} title={hidden ? "Amounts hidden: click to show" : "Hide amounts"}>
                {hidden ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
              <button className="icon-btn" onClick={() => setTheme(isDark ? "light" : "dark")} aria-label={isDark ? "Switch to light theme" : "Switch to dark theme"} title={isDark ? "Light theme" : "Dark theme"}>
                {isDark ? <Sun size={18} /> : <Moon size={18} />}
              </button>
              <button className="icon-btn" onClick={() => void logout()} aria-label="Sign out" title="Sign out"><LogOut size={18} /></button>
            </span>
          </div>
        </aside>
        <div className="main">
          <header className="page-head">
            <div className="page-head-text">
              <span className="eyebrow">{current.group}</span>
              <h1 key={current.id}>{current.label}</h1>
              <p className="topbar-sub">{voice.hints[current.id] ?? current.hint}</p>
            </div>
            <div className="page-head-side">
              {currencyChoices.length > 1 && (
                <label className="currency-switch" title="Everything on this page is in one currency; amounts in different currencies are never added together">
                  <span className="sr-only">Currency</span>
                  <select value={cur} onChange={(e) => switchCurrency(e.target.value)} aria-label="Currency">
                    {currencyChoices.map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                </label>
              )}
              <LiveBadge synced={synced} />
            </div>
          </header>
          <main id="main" className="page" key={`${route.page}-${JSON.stringify(route.params)}-${hidden}-${cur}`}>
            {prefsError ? <div className="content"><p className="error" role="alert">{prefsError}</p></div> : !meta.data || !prefs ? <div className="content"><Skeleton h={320} /></div> : (
              <>
                {route.page === "overview" && <Overview meta={meta.data} nav={nav} />}
                {route.page === "spending" && <SpendingPage meta={meta.data} openTxn={setTxnKey} nav={nav} params={route.params} />}
                {route.page === "transactions" && <Transactions meta={meta.data} params={route.params} openTxn={setTxnKey} />}
                {route.page === "review" && <Review meta={meta.data} openTxn={setTxnKey} />}
                {route.page === "family" && <Family meta={meta.data} nav={nav} openTxn={setTxnKey} />}
                {route.page === "trail" && <MoneyTrailPage openTxn={setTxnKey} />}
                {route.page === "assets" && <NetWorthPage nav={nav} />}
                {route.page === "reports" && <Reports meta={meta.data} />}
                {route.page === "statements" && <StatementsPage meta={meta.data} openTxn={setTxnKey} />}
                {route.page === "sources" && <SourcesPage />}
                {route.page === "settings" && <SettingsPage meta={meta.data} openTxn={setTxnKey} prefs={prefs} onPrefs={applyPrefs} />}
              </>
            )}
          </main>
        </div>
      </div>
      {meta.data && <TxnDrawer key={`drawer-${hidden}-${cur}`} txnKey={txnKey} meta={meta.data as Meta} onClose={() => setTxnKey(null)} onOpen={setTxnKey} />}
      {assist?.allowed && assist.enabled && <AskDrawer open={asking} onClose={() => setAsking(false)} cfg={assist} />}
      <TipToast key={`tips-${hidden}-${cur}`} nav={nav} />
    </CurrencyContext.Provider>
  );
}

/** "Up to date": the page checks for new data on its own. */
function LiveBadge({ synced }: { synced: number }) {
  const [, tick] = useState(0);
  useEffect(() => { const id = setInterval(() => tick((n) => n + 1), 30_000); return () => clearInterval(id); }, []);
  const mins = Math.floor((Date.now() - synced) / 60_000);
  return (
    <span className="live-badge" title="New data appears here on its own; no need to reload">
      <span className="live-dot" aria-hidden="true" />
      {mins < 1 ? "Up to date" : `Checked ${mins} min ago`}
    </span>
  );
}
