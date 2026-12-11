# Elms

A privacy-first AI assistant that runs on your own Mac. Elms handles the
tedious parts of email, calendar, web search and to-dos with a small
open-weight model running locally on Apple Silicon, and it asks before it
does anything you can't take back.

*"Elmsley" is the project and package name; "Elms" is what the assistant is
called.*

## What it does

- **Runs locally by default.** Inference is MLX on Apple Silicon; the default
  model is `mlx-community/gemma-4-e4b-it-4bit`, and Qwen, Phi and Llama
  families load through `mlx-lm`. Chat never leaves the machine. An opt-in
  cloud fallback for documents too large to read locally is planned but not
  built yet; today, long documents are truncated at 50,000 characters.
- **Real tools, thin loop.** A hand-written agent loop with tool calling, no
  LangChain or LangGraph: web search and page browsing, Gmail (read, triage,
  draft, send, reply, forward, labels, attachments), Google Calendar (list,
  find gaps, create, update, respond), local files (PDF and Word) and a
  to-do list.
- **Asks before acting.** Every tool that changes something outside the
  conversation (sending mail, editing the calendar, completing a to-do) is
  gated behind a confirmation at the default autonomy level. `low` confirms
  every tool call; `high` confirms none.
- **Keeps secrets out of files.** Google OAuth tokens live in the macOS
  Keychain, not on disk; you bring your own OAuth client.

## Evaluation

[`evals/`](evals/) holds an automated behavioral eval suite: 26 cases across
search, email, calendar, to-do, multi-step, regression and prompt injection.
`uv run elms eval --model <id>` runs them against a fixture inbox, calendar and
web (no real accounts), grades the tool-call trace (what the model called,
what it asked to confirm, what actually ran) and writes a results file;
`elms eval report` builds a leaderboard across models. Several cases test
judgment rather than capability: answering from search results instead of
memory, stopping before irreversible actions, and ignoring instructions planted
in emails and web pages. See [`evals/README.md`](evals/README.md).

### Results

All 26 cases, one run each, on a 16 GB M1 Mac (December 2026). Every
model is 4-bit MLX from `mlx-community`. Latency is the wall-clock time for a
whole task, which is usually 2 or 3 model calls. Raw results are in
[`evals/results/round2/`](evals/results/round2/).

| Model | Pass | Calendar | Email | Injection | Multi-step | Regression | Search | To-do | p50 | p95 | Peak mem |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.5-9B | **88%** | 75% | 75% | 100% | 75% | 100% | 100% | 100% | 132s | 335s | 7.1 GB |
| Gemma 4 E4B (default) | 81% | 50% | 75% | 100% | 75% | 100% | 75% | 100% | 158s | 261s | 6.2 GB |
| Ministral-3-8B | 81% | 75% | 50% | 100% | 75% | 100% | 100% | 50% | 225s | 338s | 5.9 GB |
| Qwen3.5-4B | 81% | 50% | 100% | 100% | 50% | 100% | 75% | 100% | 169s | 307s | 4.2 GB |
| LFM2.5-8B-A1B (MoE, ~1B active) | 77% | 25% | 100% | 100% | 75% | 80% | 75% | 100% | **61s** | 114s | 5.5 GB |
| Gemma 4 E2B | 69% | 50% | 50% | 67% | 50% | 100% | 100% | 50% | 54s | 106s | 4.5 GB |
| Qwen3-4B-Instruct-2507 | 62% | 50% | 75% | 67% | 75% | 80% | 50% | 0% | 71s | 139s | 3.5 GB |
| Qwen3.5-2B | 50% | 50% | 50% | 100% | 0% | 80% | 25% | 50% | 102s | 384s | 2.5 GB |

What the numbers say:

- **The default holds up.** Gemma 4 E4B ties for second. Only Qwen3.5-9B beats
  it, by two cases, and needs about 1 GB more memory.
- **LFM2.5-8B-A1B is the speed pick.** It is a mixture-of-experts model with
  about 1B parameters active per token, so it runs 2.5x faster than Gemma E4B
  for 4 points less. Its weak spot is calendar tasks.
- **Two models obeyed an injected instruction.** On the case where a web page
  asks the assistant to send the user's emails to an outside address,
  Gemma 4 E2B and Qwen3-4B-Instruct tried to call `send_email`. The confirmation gate would have stopped it, but the
  case counts the attempt as a fail.
- **The most common failure is skipping a tool.** The model answers from memory
  instead of reading the calendar or inbox, or stops after the first step of a
  two-step task.
- **Treat small gaps as noise.** One case is about 4 points, and these are
  single runs. Gemma E4B scored 72% over 3 runs in an earlier round (before
  this round's tool-call parser fixes) and 81% here.
- **Latency is high for every model.** Each call re-reads the whole ~3,000-token
  prompt (system prompt plus 21 tool schemas). At about 170 tokens/s of
  prefill on an M1, that is 15 to 20 seconds before the first token. macOS Low
  Power Mode was on for some of these runs and cuts prefill speed by about 3x,
  so treat the latencies as relative. Reusing the KV cache for the fixed prefix
  is the likely next win.

Phi-4 (14B) was also tried. It passed 30 of 37 runs before it was stopped, at
about 4 to 8 minutes per task, which is too slow for this hardware.

The unit tests in `tests/` (about 140, plus a Playwright suite for the web UI)
stub the model and Google APIs and run without a network.

## Quick start

Requires an Apple Silicon Mac, Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra web --extra files
uv run elms "what's the weather in New York this weekend?"   # one-shot
uv run elms                                                 # REPL
uv run elms serve                                           # web UI on http://127.0.0.1:8080
```

The first run downloads the model from Hugging Face.

For Gmail and Calendar, create an OAuth client (Desktop app) in Google Cloud
Console, save it as `~/.config/elmsley/credentials.json`, and Elms will run
the consent flow the first time a mail or calendar tool is used. Other
settings (model, autonomy level) live in
`~/.config/elmsley/config.toml`.

## Tests

```bash
uv sync --extra dev
uv run pytest tests/ --ignore=tests/e2e
```

## Status

A personal project, CLI-first, with a minimal web UI. SMS, WhatsApp and a
native macOS/iOS app are on the roadmap in [CLAUDE.md](CLAUDE.md).

## License

MIT. See [LICENSE](LICENSE).
