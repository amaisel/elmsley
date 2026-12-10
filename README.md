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
