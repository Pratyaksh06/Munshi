// The optional AI assistant: a card in Settings to switch it on, and a panel to ask it things.
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import { api, type AssistantAnswer, type AssistantConfig } from "./api";
import { useVoice } from "./skin";
import { Card, Drawer } from "./ui";

const PROVIDER_NAMES: Record<string, string> = {
  anthropic: "Anthropic (Claude)", openai: "OpenAI", openai_compatible: "Another server (OpenAI-style)",
};
const CHANGED = "munshi:assistant";

/** The saved choices, reloaded whenever Settings changes them. Null until known. */
export function useAssistantConfig(): AssistantConfig | null {
  const [cfg, setCfg] = useState<AssistantConfig | null>(null);
  useEffect(() => {
    const load = () => { api.assistantConfig().then(setCfg, () => setCfg(null)); };
    load();
    window.addEventListener(CHANGED, load);
    return () => window.removeEventListener(CHANGED, load);
  }, []);
  return cfg;
}

export function AssistantCard() {
  const [cfg, setCfg] = useState<AssistantConfig | null>(null);
  const [form, setForm] = useState({ enabled: false, provider: "anthropic", model: "", base_url: "", protect: true, key: "" });
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const adopt = (c: AssistantConfig) => {
    setCfg(c);
    setForm({ enabled: c.enabled, provider: c.provider, model: c.model, base_url: c.base_url, protect: c.protect_identities, key: "" });
  };
  useEffect(() => { api.assistantConfig().then(adopt, () => undefined); }, []);
  if (!cfg || !cfg.allowed) return null;

  const run = async (work: () => Promise<string>) => {
    setBusy(true); setMsg(null);
    try { setMsg({ ok: true, text: await work() }); }
    catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : "Failed" }); }
    finally { setBusy(false); }
  };
  const save = () => run(async () => {
    const saved = await api.saveAssistant({
      enabled: form.enabled, provider: form.provider, model: form.model, base_url: form.base_url,
      protect_identities: form.protect, ...(form.key.trim() ? { api_key: form.key.trim() } : {}),
    });
    adopt(saved);
    window.dispatchEvent(new Event(CHANGED));
    return saved.enabled ? "Saved. The assistant is on." : "Saved. The assistant is off.";
  });
  const test = () => run(async () => {
    const r = await api.testAssistant();
    return `Connected. The model replied: ${r.reply || "(nothing)"}`;
  });
  const dropKey = () => run(async () => {
    await api.removeAssistantKey();
    adopt(await api.assistantConfig());
    window.dispatchEvent(new Event(CHANGED));
    return "The key was removed from this computer.";
  });
  const compat = form.provider === "openai_compatible";
  // The saved key belongs to the provider and address it was entered for.
  const keyApplies = cfg.has_key && form.provider === cfg.provider && (!compat || form.base_url.trim() === cfg.base_url);

  return (
    <Card title="AI assistant (optional)" sub="Ask questions about your own numbers in plain language. Off unless you turn it on.">
      <form className="assist-form" onSubmit={(e: FormEvent) => { e.preventDefault(); void save(); }}>
        <p className="small assist-note">
          When it is on, each question you ask is sent to the provider you pick, together with the figures
          Munshi looks up to answer it. Nothing else is sent, it can only read (never change) your data,
          and every question is noted in the audit log. Pick a model running on this computer (for example
          through Ollama) if you want nothing to leave it.
        </p>
        <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> Turn the assistant on</label>
        <label className="field"><span>Provider</span>
          <select value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value, model: cfg.default_models[e.target.value] ?? "" })}>
            {Object.entries(PROVIDER_NAMES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        {compat && (
          <label className="field"><span>Server address</span>
            <input value={form.base_url} placeholder="http://localhost:11434/v1" onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
          </label>
        )}
        <label className="field"><span>Model</span>
          <input value={form.model} placeholder={form.provider === "anthropic" ? "claude-sonnet-5-5" : "the model's name"} onChange={(e) => setForm({ ...form, model: e.target.value })} />
        </label>
        <label className="field"><span>API key{compat ? " (if the server wants one)" : ""}</span>
          <input type="password" autoComplete="off" value={form.key} placeholder={keyApplies ? "Saved in this computer's credential store" : "Paste it here"}
            onChange={(e) => setForm({ ...form, key: e.target.value })} />
        </label>
        <label className="check"><input type="checkbox" checked={form.protect} onChange={(e) => setForm({ ...form, protect: e.target.checked })} />
          <span>Hide family and contact names, payment IDs and account numbers before sending
            <span className="muted small hint">People in your People list appear as “Person 1”; you still read real names. Shop and other payee names are sent as they are.</span></span></label>
        <div className="assist-actions">
          <button className="btn primary" type="submit" disabled={busy}>Save</button>
          <button className="btn ghost" type="button" onClick={() => void test()} disabled={busy || !cfg.enabled}>Test connection</button>
          {cfg.has_key && <button className="btn ghost" type="button" onClick={() => void dropKey()} disabled={busy}>Remove key</button>}
        </div>
        {msg && <p className={msg.ok ? "small" : "small bad"} role="status">{msg.text}</p>}
      </form>
    </Card>
  );
}

interface Turn { role: "user" | "assistant"; content: string; meta?: AssistantAnswer }

const SUGGESTIONS = [
  "How much did I spend this month, and on what?",
  "What changed compared with last month?",
  "What is waiting in my review inbox?",
  "Who owes me money, and how much?",
];

export function AskDrawer({ open, onClose, cfg }: { open: boolean; onClose: () => void; cfg: AssistantConfig }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const voice = useVoice();
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [turns, busy]);

  async function send(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    const next: Turn[] = [...turns, { role: "user", content: q }];
    setTurns(next); setText(""); setErr(null); setBusy(true);
    try {
      const r = await api.askAssistant(next.map(({ role, content }) => ({ role, content })));
      setTurns([...next, { role: "assistant", content: r.answer || "(no answer)", meta: r }]);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong.");
    } finally { setBusy(false); }
  }

  return (
    <Drawer open={open} onClose={onClose} title="Ask Munshi">
      <div className="ask">
        <p className="muted small ask-note">
          Your questions and the figures needed to answer them go to {PROVIDER_NAMES[cfg.provider] ?? cfg.provider}
          {cfg.model ? ` (${cfg.model})` : ""}. This chat is not saved.
        </p>
        {!turns.length && (
          <div className="ask-suggest">
            {SUGGESTIONS.map((s) => <button key={s} className="chip-btn" onClick={() => void send(s)}>{s}</button>)}
          </div>
        )}
        <ol className="ask-turns">
          {turns.map((t, i) => (
            <li key={i} className={`ask-turn ${t.role}`}>
              <div className="ask-bubble">{t.content}</div>
              {t.meta && (
                <p className="ask-meta muted small">
                  Looked up {t.meta.tools.length ? [...new Set(t.meta.tools.map((x) => x.name.replace(/^munshi_/, "")))].join(", ") : "nothing"}
                  {" · "}{Math.max(1, Math.round(t.meta.chars_sent / 1000))}k characters sent
                  {t.meta.protected ? " · names hidden" : " · names not hidden"}
                </p>
              )}
            </li>
          ))}
          {busy && <li className="ask-turn assistant"><div className="ask-bubble ask-wait">{voice.wait}</div></li>}
        </ol>
        {err && <p className="small bad" role="alert">{err}</p>}
        <div ref={end} />
        <form className="ask-form" onSubmit={(e: FormEvent) => { e.preventDefault(); void send(text); }}>
          <textarea value={text} rows={2} placeholder="Ask about your spending, family transfers, loans…" aria-label="Your question"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(text); } }} />
          <div className="ask-form-row">
            {turns.length > 0 && <button type="button" className="link small" onClick={() => { setTurns([]); setErr(null); }}>Clear chat</button>}
            <button className="btn primary" type="submit" disabled={busy || !text.trim()}>Ask</button>
          </div>
        </form>
      </div>
    </Drawer>
  );
}

export function AskButton({ onClick }: { onClick: () => void }) {
  return (
    <button className="icon-btn" onClick={onClick} aria-label="Ask Munshi" title="Ask Munshi about your numbers">
      <Sparkles size={18} />
    </button>
  );
}
