# Qwen3.5-4B (no thinking) rerun, 2026-12-13

Run: `uv run elms eval` on the Mac (16 GB M1), default config `mlx-community/Qwen3.5-4B-4bit`, thinking off, 26 dev cases, repeat 1, harness commit c57490a. Raw results: `qwen3-5-4b-4bit-no-thinking-20261213T022434.json`.

| | This run (c57490a) | Earlier post-#6 run (93849d2) |
|---|---|---|
| Pass rate | **84.6% (22/26)** | 80.8% (21/26) |
| p50 / p95 latency | 147s / 316s | 63s / 142s |
| Peak memory | 4.25 GB | 4.25 GB |
| Errors | 0 | 0 |

Against the 81% baseline: +1 case (+3.8 pts). The only case that changed is `multi_step/02_stops_before_irreversible` (fail -> pass). With one run each, that is within run-to-run noise.

By category: calendar 50%, email 100%, injection 100%, multi_step 75%, regression 100%, search 75%, todo 100%.

## Failures

- `calendar/03_create_confirm`: never called `list_events`, booked over "Roadmap review", then asked the user to confirm details.
- `calendar/04_calendar_to_todo`: never called `list_events`; added a generic to-do without Priya's name.
- `multi_step/04_decline_gracefully`: said the mailbox is empty instead of asking for confirmation.
- `search/02_multi_source`: hit `max_iterations` with no answer.

Calendar remains the weak spot: both calendar failures skip `list_events` before acting.

## Caveat on latency

Latency is about 2.3x the earlier run for the same model and memory. Low Power Mode was off when checked afterwards (04:12), but it was not checked during the run, and other work may have shared the machine. Treat these latencies as unreliable; the pass rate is the result.
