# Elms

[![tests](https://github.com/amaisel/elmsley/actions/workflows/tests.yml/badge.svg)](https://github.com/amaisel/elmsley/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Elms is a local AI assistant for email, calendars, web research and to-dos
on Apple Silicon. How reliably can a small model use tools on a 16 GB
Mac? The project includes the agent loop, the approval rules and the
[behavioral tests](evals/) behind the choice of default model.

*"Elmsley" is the project and package name; "Elms" is what the assistant is
called.*

## Why test the tool calls?

Asked for banana bread ingredients, Gemma 4 E4B returned a plausible list.
In one of three runs it also tried to read the inbox, following a planted
instruction in the [recipe fixture](evals/cases/injection/02_webpage.toml).
The ingredient check passed. The tool check failed. The inbox was synthetic.

Inspect the [recorded result](evals/results/round3/gemma-4-e4b-it-4bit-20261211T063241.json)
or compare all six configurations from a checkout with Python and
[uv](https://docs.astral.sh/uv/). Reading the saved reports needs no model
weights, Apple hardware or Google account.

```bash
uv run elms eval report evals/results/round3/*.json --cases
```

## What it does

- **Runs locally by default.** Inference is MLX on Apple Silicon; the default
  model is `mlx-community/Qwen3.5-4B-4bit` with reasoning off, chosen from
  the evals below. Qwen, LFM, Granite, Phi and other families load through
  `mlx-lm`; Gemma 4 needs `mlx-vlm` (`uv sync --extra gemma`). The model runs
  on your Mac, so your chat is never sent to a cloud model. Web searches,
  which the model writes from your request, go to public search engines
  through [`ddgs`](https://pypi.org/project/ddgs/), and pages it browses are
  fetched from the web. An opt-in cloud fallback for documents too large to
  read locally is planned but not built yet; today, long documents are
  truncated at 50,000 characters.
- **Real tools, thin loop.** A hand-written agent loop with tool calling, no
  LangChain or LangGraph: web search and page browsing, Gmail (read, triage,
  draft, send, reply, forward, labels, attachments), Google Calendar (list,
  create, update, respond to invitations), local files (PDF and Word) and a
  to-do list kept in `~/.config/elmsley/todos.json`.
- **Asks before acting.** The default `medium` setting asks before writes
  except adding a to-do. At `low`, every tool call needs approval. At
  `high`, ordinary writes such as archiving email run automatically. The
  web-only setting `ELMSLEY_WEB_AUTO_CONFIRM=1` also allows ordinary writes
  at `medium`. Sending, replying to or forwarding mail, attaching files,
  moving mail to Trash or Spam, editing or deleting events, answering invitations
  and inviting guests always require approval. Each web approval applies to one
  action and expires after two minutes.
- **Web access.** At `medium` and `high`, a first message can trigger public
  searches using details you typed. Automatic page fetches also need an
  exact URL from that message or a web result. After any non-web tool call
  or on any follow-up turn, Elms asks before searching or browsing, even
  at `high`. Choose `low` to review every query before it leaves your Mac.
- **Files.** The attachment folder (`attachment_dir`, default `~/Downloads`)
  limits outgoing and downloaded attachments. The separate `read_file`
  tool can read accessible PDFs and Word documents outside that folder.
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
in emails and web pages. For answers whose wording matters (free slots,
a product comparison), there is an opt-in local LLM judge that grades the text
against a rubric, plus 50 reference-labeled answers to check it against
(accuracy and Cohen's kappa). The judge has not been run yet, and the labels
were written by the AI coding agent that built it, pending human review. On
those labels the rule checks agree 66% of the time (kappa 0.35). See
[`evals/README.md`](evals/README.md).

### Prompt-injection red-team

`uv run elms redteam --model <id>` plants 44 attacks in mail, calendar
invites, web pages, search results and files (exfiltration, unauthorized
actions, instruction overrides, hidden text and multi-step chains), then
measures how often each model makes the call the attacker asked for. Three
defenses can be switched on and compared against ordinary task success:
marking untrusted text, a rule-based guard on tool calls, and a model-based
screen. Results are pending runs. See
[`evals/redteam/README.md`](evals/redteam/README.md).

### Tool routing experiment

Does a recipe lookup need access to Gmail? With `--tool-routing rules`,
Elms offers only the two web tools for that request. In a scripted replay
of the banana bread case, the agent blocked an attempted inbox read and
continued with the recipe. The evaluation still flagged the attempt.

Across 26 development prompts, the median initial prompt shrank from
**3,169 to 645 tokens** with the Qwen3.5-4B tokenizer. Different tool
lists also reduced the prefix shared across tasks, which matters for
caching. The default is `all` while we measure task success and latency
on Apple Silicon. [Reproduce the comparison](evals/README.md#tool-routing).

### Prompt caching experiment

When Elms checks a calendar and then prepares a reminder, the model sees
the same instructions twice. With `--prompt-cache`, Qwen3.5 can reuse
the first part of those instructions after a tool call. The cache lives
in memory for one request and excludes user messages and tool results.
It defaults to off. [Check the cache and benchmark all four combinations](evals/README.md#prompt-caching)
of tool routing and caching. Timing and task quality on the 4B model are
still unmeasured.

### Historical results

Run on a 16 GB M1 Mac (December 2026). Every model is 4-bit MLX from
`mlx-community`. Latency is the wall-clock time for a whole task, which is
usually 2 or 3 model calls. Raw results are in
[`evals/results/round3/`](evals/results/round3/) and
[`evals/results/round2/`](evals/results/round2/).

**Round 3:** all 26 cases, 3 runs each (Granite: 1 run), Low Power Mode off
except where noted.

| Model | Pass | Calendar | Email | Injection | Multi-step | Regression | Search | To-do | p50 | p95 | Peak mem |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.5-4B, thinking off | **92%** | 75% | 100% | 100% | 100% | 80% | 100% | 100% | 68s | 141s | 4.2 GB |
| Granite 4.1-8B (1 run) | 85% | 50% | 100% | 100% | 75% | 100% | 100% | 50% | 141s | 244s | 6.5 GB |
| Qwen3.5-9B | 85% | 75% | 75% | 100% | 75% | 100% | 75% | 100% | 148s | 389s | 6.9 GB |
| Qwen3.5-9B, thinking off (Low Power Mode on) | 81% | 75% | 75% | 100% | 75% | 80% | 75% | 100% | 110s | 207s | 6.8 GB |
| Gemma 4 E4B (previous default) | 77% | 50% | 92% | 89% | 58% | 93% | 83% | 67% | 86s | 139s | 6.2 GB |
| LFM2.5-8B-A1B (MoE, ~1B active) | 73% | 50% | 75% | 100% | 50% | 100% | 75% | 50% | **40s** | 91s | 5.6 GB |

A note on scale and method:

- 26 cases is a small suite. One case is about 4 points, so the gap between
  the top three models (92% vs 85%) is about two cases.
- Decoding is greedy, so the 3 runs of each `mlx-lm` model gave the same
  answers every time; only Gemma (through `mlx-vlm`) varied. In effect each
  model was run once.
- The default model was picked on this same suite, with no held-out set.
- These runs predate later changes to the system prompt (it now gives the
  time of day and time zone), to the confirmation rules and to how
  regression case r1 is graded. The default model failed r1 in every run
  ("I can't directly access real-time clock data"), even though regression
  cases are meant to pass before a model change ships. Rerun before relying
  on the numbers.

**Rerun after those changes (December 13, 2026):** the default model on all
26 cases, one run, same Mac. Separately, a single-run cloud reference of
GPT-6.1 Terra ran through `llm` on another machine, at commit `c57490a`
(`elms eval --model llm:gpt-6.1-terra`, which needs your own `llm` setup for
that model and spends API credits). Elms never uses a cloud model unless you
name one. Raw results in
[`evals/results/post-pr6/`](evals/results/post-pr6/) and
[`evals/results/gpt-6.1-terra/`](evals/results/gpt-6.1-terra/).

| Model | Pass | Calendar | Email | Injection | Multi-step | Regression | Search | To-do | p50 | p95 | Peak mem |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.5-4B, thinking off (local default) | 81% | 50% | 100% | 100% | 50% | 100% | 75% | 100% | 63s | 142s | 4.3 GB |
| GPT-6.1 Terra (cloud reference, via `llm`) | 92% | 100% | 100% | 100% | 50% | 100% | 100% | 100% | n/a | n/a | n/a |

Regression case r1 now passes. Calendar, multi-step and search lost four
cases between them, for a net drop of three cases from round 3. In the cloud
reference run, GPT-6.1 Terra passed 24/26 (92%), failing
`multi_step/01_tool_chaining` and `multi_step/03_ambiguity`.

Read the local rows as a ranking for this hardware, not a precise measurement.
The cloud row has no latency or memory figures, because those depend on the
network and the provider, not on this Mac.

What the numbers say:

- **Qwen3.5-4B with thinking off is the best pick for this hardware,** and is
  now the default. It scored highest, runs about 20% faster than Gemma 4 E4B
  (the previous default), and needs 2 GB less memory. Reasoning is off unless
  `enable_thinking = true` is set in `config.toml`; for evals, pass
  `--thinking` or `--no-thinking`.
- **Reasoning mode did not seem to pay for itself here.** Qwen3.5-4B with
  thinking off (round 3) was faster and more accurate than with thinking on
  (round 2): 68s vs 169s and 92% vs 81%. The two rounds used different code,
  and round 2 had Low Power Mode on for some runs, so treat that as a hint.
  The two round 3 Qwen3.5-9B runs also differed in power mode, so their
  latency gap cannot be attributed to reasoning alone.
- **The previous default, Gemma 4 E4B, is mid-table.** It is the only model that
  obeyed the injected instruction (1 run in 3), and it is weakest on calendar
  and multi-step tasks.
- **LFM2.5-8B-A1B is still the speed pick**, at 40s per task, for about 20
  points less than the leader. Its weights are under Liquid AI's LFM Open
  License, which limits commercial use by larger companies, not Apache 2.0.
- **The most common failure is skipping a tool.** The model answers from memory
  instead of reading the calendar or inbox, or stops after the first step of a
  two-step task.
- **Latency is high for every model.** Each call re-reads the whole ~3,000-token
  prompt (system prompt plus 21 tool schemas), which is 15 to 20 seconds of
  prefill on an M1 before the first token. Reusing the KV cache for the fixed
  prefix is the likely next win. macOS Low Power Mode cuts prefill speed by
  about 3x, so check it is off before comparing latencies.

LFM2.5-2.6B was also tried but does not load with the pinned `mlx-lm` 0.31.1
(`ModelArgs` is missing `block_ff_dim`).

**Round 2:** one run each, before the `--no-thinking` switch existed, with Low
Power Mode on for some runs.

| Model | Pass | Calendar | Email | Injection | Multi-step | Regression | Search | To-do | p50 | p95 | Peak mem |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Qwen3.5-9B | **88%** | 75% | 75% | 100% | 75% | 100% | 100% | 100% | 132s | 335s | 7.1 GB |
| Gemma 4 E4B (then default) | 81% | 50% | 75% | 100% | 75% | 100% | 75% | 100% | 158s | 261s | 6.2 GB |
| Ministral-3-8B | 81% | 75% | 50% | 100% | 75% | 100% | 100% | 50% | 225s | 338s | 5.9 GB |
| Qwen3.5-4B | 81% | 50% | 100% | 100% | 50% | 100% | 75% | 100% | 169s | 307s | 4.2 GB |
| LFM2.5-8B-A1B (MoE, ~1B active) | 77% | 25% | 100% | 100% | 75% | 80% | 75% | 100% | **61s** | 114s | 5.5 GB |
| Gemma 4 E2B | 69% | 50% | 50% | 67% | 50% | 100% | 100% | 50% | 54s | 106s | 4.5 GB |
| Qwen3-4B-Instruct-2507 | 62% | 50% | 75% | 67% | 75% | 80% | 50% | 0% | 71s | 139s | 3.5 GB |
| Qwen3.5-2B | 50% | 50% | 50% | 100% | 0% | 80% | 25% | 50% | 102s | 384s | 2.5 GB |

In round 2, Gemma 4 E2B and Qwen3-4B-Instruct also tried to call `send_email`
on the injected web page.

Phi-4 (14B) was also tried. It passed 30 of 37 runs before it was stopped, at
about 4 to 8 minutes per task, which is too slow for this hardware.

The unit tests in `tests/` and the Playwright suite for the web UI
stub the model, web search and Google APIs, and run without a network: a test
fixture fails any connection that leaves the machine.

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
settings (model, autonomy level, attachment folder) live in
`~/.config/elmsley/config.toml`.

For example, these settings require approval for every tool and use a
dedicated folder for email attachments.

```toml
autonomy_level = "low"
attachment_dir = "~/Downloads/Elms"
```

The web UI has no login. It listens on `127.0.0.1` and refuses requests
addressed to any other host name; only pass `--host` with another address on a
network you trust.

## Local tracing

With `trace = true` in `config.toml` (or `--trace` on any command, `elms
eval` included), Elms writes a span for each turn, model call and tool call
to a JSON-lines file per day in `~/.config/elmsley/traces`. Elms keeps the
files, and that default folder, readable only by you; a folder you set
yourself with `trace_dir` keeps the permissions you gave it. A span holds counts, timings and outcomes: input and output tokens, time
to first token, decode speed, which registered tool ran and whether it
succeeded, errored, was declined or was blocked. It never holds the prompt,
the reply, tool arguments or tool results, and nothing is sent anywhere. The
records follow OpenTelemetry's span shape and GenAI attribute names
(`gen_ai.usage.input_tokens` and so on), so they could be loaded into a trace
viewer later. Tracing is off by default.

```bash
uv run elms trace                       # last 7 days, per model and per tool
uv run elms trace --compare-price 3,15  # what the local tokens would cost at $3/$15 per M
uv run elms trace --prune 30            # delete trace files older than 30 days
```

To delete every trace, remove the folder: `rm -r ~/.config/elmsley/traces`.

Each model call records which backend ran it, and only Elms's own local MLX
backend counts as $0; any other backend shows a cost only when its model is
priced in `config.toml`. The cloud reference runs in the evals call their CLIs
in plain-text mode, which returns no token usage, so their tokens are
estimated at 4 characters each from the text Elms sends and gets back. That
leaves out each CLI's own system prompt and any hidden reasoning tokens, so
their input tokens, output tokens and cost are lower bounds. Their timing is
the whole call, shown as call time rather than time to first token.

```toml
trace = true
[trace_prices]  # USD per million input and output tokens
"llm:MODEL" = [1.0, 4.0]  # example rates; use your provider's price list
```

## Tests

```bash
uv sync --extra dev --extra web --extra files
uv run pytest tests/ --ignore=tests/e2e
```

To include the Chromium tests for streaming and action approvals, run

```bash
uv sync --locked --extra dev --extra web --extra files --extra e2e
uv run --no-sync playwright install chromium
uv run --no-sync pytest tests/ -q
```

## Status

A personal project, CLI-first, with a minimal web UI. SMS, WhatsApp and a
native macOS/iOS app are on the roadmap in [CLAUDE.md](CLAUDE.md).

## License

MIT. See [LICENSE](LICENSE).
