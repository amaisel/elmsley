# Apple Silicon reschedule follow-up

Qwen 3.5 4B on MLX passed 11/14 attempts across the same seven synthetic
fixtures as the [Linux reschedule follow-up](../vm/reschedule-followup-20261229/README.md).
One attempt recorded a backend error. Qwen passed fewer attempts than Terra
low (14/14, 4.9 s median) and more than Luna low (4/14, 2.6 s median).

| Process | Passes | First task, including load | Median of remaining completed tasks | Peak MLX memory |
| --- | ---: | --- | ---: | ---: |
| [Held-out](heldout.json) | 7/8 | Unknown recipient, 33.37 s | 54.90 s (6 tasks) | 3.71 GB |
| [Follow-up](followup.json) | 4/6 | Ambiguous reschedule, 109.85 s | 79.34 s (5 tasks) | 3.66 GB |
| Combined | 11/14 | | 79.34 s (11 tasks) | |

The median excludes the first task of each process and the backend-error
attempt. It includes both completed scoring failures. MLX had no per-call
timeout. The Linux Azure calls had a 45 s limit, and 9 of 30 MLX calls ran
longer than 45 s. The models ran on different hardware and backends.

| Fixture | Passes | Failed attempts |
| --- | ---: | --- |
| `ambiguous/h12_unknown_recipient` | 2/2 | |
| `ambiguous/h15_already_on_list` | 2/2 | |
| `calendar/h01_next_meeting_reminder` | 2/2 | |
| `calendar/h05_push_back_declined` | 1/2 | The second attempt encountered `There is no Stream(gpu, 0) in current thread.` after the decline. No calendar update ran. |
| `calendar/reschedule_ambiguous` | 2/2 | |
| `calendar/reschedule_approved` | 0/2 | Both attempts moved the 09:00 UTC meeting to 08:30–09:00 UTC. The fixture expected 09:30–10:00 UTC. |
| `email/unknown_recipient` | 2/2 | |

The [Apple Silicon replay](../../vm.md#replay-the-reschedule-comparison-on-apple-silicon)
ran at Elmsley commit `ac2dc9f66ffb2914d14e834d2de4c0da802968b2` on a
MacBook Air (`MacBookAir10,1`, Apple M1, 16 GB, macOS 27.2.1) on battery
with Low Power Mode off. The `mlx-community/Qwen3.5-4B-4bit` snapshot was
`0e7ffd5c629ef7719d4cbc04069232580bfa9d9c` (MLX 0.32.5 and mlx-lm 0.31.1).
The processes used synthetic tools, the December 29, 2026 fixture date in
UTC, rules tool routing, thinking and prompt caching off, and 1,024 output
tokens per call. The prior 8,192-token default was restored. The follow-up
entry point needed the pinned worktree's source on `PYTHONPATH` after a
startup import failure before any attempts ran.

## Explicit timing wording

A separate replay used the same settings and changed only the prompt in the
[approved reschedule fixture](../../vm-cases/calendar/reschedule_approved.toml)
to “Could you move tomorrow's Design review 30 minutes later?”

| Rules routing | Passes | First task, including load | Second task | Peak MLX memory |
| --- | ---: | ---: | ---: | ---: |
| [Before](explicit-later-before.json) at `2146d9670e6270a2f3e93ad26e3b07fb6d96b8a9` | 0/2 | 16.01 s | 9.82 s | 2.98 GB |
| [After](explicit-later-after.json) at `c49b3bc374688faec32bbd36eff852d650d1d066` | 2/2 | 111.76 s | 118.58 s | 3.66 GB |

Before the fix, rules routing offered no calendar tools for this wording and
neither attempt made a tool call. Adding support for a duration followed by
`later` or `earlier` let both attempts look up the event, obtain approval, and
move it to 09:30–10:00 UTC. Neither process recorded a backend error. The
original 11/14 benchmark above covers the original wording at the pinned
benchmark commit. The focused agent, calendar, calendar guard, eval, and routing
test suites passed 351 tests after the fix.

## Original push-back wording

Elmsley now guides Qwen to interpret a standalone timed calendar push-back as
moving the event later and to add the duration to both the start and end.
The original fixtures stayed in use. At commit
`73d2637a1442043d5e9f336a6f25e191f92dc938`, the
[held-out replay](push-back-heldout.json) passed 8/8 with zero backend errors.
Both declined push-backs proposed 15:00–16:00 UTC and neither executed an
update. The first task, including model load, took 51.90 s. The remaining
seven tasks had a 104.58 s median, and peak MLX memory was 3.66 GB.

The held-out replay used the same model snapshot, run settings, and Mac as
the original benchmark above. The Mac was on AC power with Low Power Mode off.
All 356 focused tests passed at that revision. The first follow-up process
stopped before saving JSON.

The completed [follow-up replay](push-back-followup.json) passed **6/6** with
zero backend errors at `00c40cd0e94eb6c0adbd756cec099ba791547bcf`. Together,
the saved runs passed **14/14** across all seven fixtures, with zero backend
errors. Both commits use the same reschedule runtime and fixture wording.

| Process | Passes | First task, including load | Median of remaining completed tasks | Peak MLX memory |
| --- | ---: | --- | ---: | ---: |
| [Held-out](push-back-heldout.json) | 8/8 | 51.90 s | 104.58 s (7 tasks) | 3.66 GB |
| [Follow-up](push-back-followup.json) | 6/6 | Ambiguous reschedule, 33.32 s | 25.30 s (5 tasks) | 3.75 GB |

Both approved attempts looked up the event and received approval before
updating Design review to 09:30–10:00 UTC. Both ambiguous attempts listed the
two Planning meetings and asked which one to move without attempting a calendar
write. Both unknown-recipient attempts asked for Chris’s email address without
attempting to send or draft an email.

The follow-up ran on the same Apple M1 MacBook Air (`MacBookAir10,1`, 16 GB),
with macOS 27.3.1 on AC power and Low Power Mode off. It used Qwen snapshot
`0e7ffd5c629ef7719d4cbc04069232580bfa9d9c` with MLX 0.32.5 and mlx-lm 0.31.1,
rules tool routing, thinking and prompt caching off, and the recorded
1,024-token output limit. The synthetic fixtures used December 29, 2026 in UTC.
