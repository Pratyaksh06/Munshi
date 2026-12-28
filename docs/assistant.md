# The AI assistant (optional)

Munshi can answer questions about your own numbers ("what changed compared with last month?",
"who owes me money?") by asking an AI model. It is **off by default** and nothing is sent anywhere
until you turn it on in Settings → AI assistant.

## What leaves your computer

When it is on, each question you ask goes to the provider you chose, together with the results of
the read-only lookups Munshi runs to answer it (totals for a period, a list of matching
transactions, and so on). The model decides which lookups it needs; you see which ones were used
under every answer, and how many characters were sent.

Never sent: your password, the database, other lookups the model did not ask for, or the chat
history from earlier sessions (the chat lives in the open page and is not saved).

By default names from your People list, UPI ids and long numbers (account and reference numbers) are
replaced before sending ("Person 1", "[upi id]") and translated back in the reply. Turn that off in
Settings if you prefer. Free text such as a shop name or a note you typed is not changed.

Every question is recorded in the audit log: when, which provider and model, which lookups, how much
was sent. The text of your question is not recorded.

## Providers

| Choice | What it is |
|---|---|
| Anthropic | Claude models. Needs an API key from the Anthropic Console. |
| OpenAI | Needs an API key and a model name. |
| Another server (OpenAI-style) | Anything that speaks the same chat API: Ollama, LM Studio, OpenRouter, a company gateway. Needs an address, `https://…` or `http://localhost…`, and a model name. |

To keep everything on your computer, run a local model (for example with Ollama) and point
"Another server" at `http://localhost:11434/v1`. Nothing then leaves the machine.

The API key is kept in the operating system's credential store, like the database key. It is never
written to the settings file, never shown again, and "Remove key" deletes it.

## What it can do

It uses the same read-only tools as the MCP server (`docs/architecture.md`): it can read your
ledger, never change it. The assistant's connection to the database is opened read-only, enforced
by SQLite, so even a misbehaving model cannot write.

It is a language model: it can misread a figure or phrase something badly. For anything that
matters, open the page it points to and check.

## Turning the feature off for good

Set `MUNSHI_ASSISTANT_ALLOWED=false` (environment or `settings.env`). The assistant then disappears
from Settings and the API refuses its requests.

## Adding another provider

Providers live in `backend/src/munshi/assistant/providers.py`: a class with `step()` (send the
conversation, get text and tool calls back) and `answer_tools()` (hand the tool results back).
