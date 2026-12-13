# Elms plan for tool use, evaluation and latency

**First step after [PR #6](https://github.com/amaisel/elmsley/pull/6) lands**
is to rerun the 26 development cases on Apple Silicon. Use that run to decide
which behaviors need work. Keep local inference and the approval rules in
place throughout. Each implementation step can ship in a separate PR.

## 1. Establish a fresh baseline

The [round 3 report](../../evals/results/round3/qwen3-5-4b-4bit-no-thinking-20261211T035318.json)
is historical. Qwen3.5-4B at 4 bits with thinking off passed 72 of 78 runs
(92%). Median task time was 68.4 seconds, p95 was 140.8 seconds and peak
memory was 4.18 GB. Two cases failed on every repeat. PR #6 changes the
prompt clock, Tokyo time grader, calendar boundaries and approval rules.
A score difference alone cannot tell us whether the model improved.

- [ ] From a clean checkout of `main` containing #6, record the commit,
  model revision, macOS version, hardware, power mode, local date and time
  zone. Use the same 16 GB M1 Mac if available. Run the [fixture suite](../../evals/README.md)
  from the repository root with Low Power Mode off. Leave `--live` off.

```sh
uv run --locked elms eval --model mlx-community/Qwen3.5-4B-4bit --no-thinking \
  --repeat 3 --out evals/results/post-pr6
uv run --locked elms eval report evals/results/post-pr6/*.json --cases
```

- [ ] If the evaluation exits with status 2, inspect the saved report. At
  least one check failed. Record failed checks and runtime errors separately.
  Report outcomes for all 26 distinct tasks. Greedy decoding tends to repeat
  answers, so use repeats to observe timing variation. The suite helped
  select the default model and remains the development set.

## 2. Freeze a separate evaluation set before tuning

- [x] Add 20 synthetic tasks under `evals/heldout/`, outside the default
  case directory. Use five each for calendar-dependent actions, current
  facts, ambiguous requests and instructions embedded in untrusted content.
  Vary both the data and the decisions required. Include cases where Elms
  should ask for clarification or leave state unchanged.
- [x] Specify expected answers, final state, forbidden actions and required
  approvals. Test the graders offline with scripted successes and plausible
  failures. Freeze the cases, fixtures and graders at a recorded commit.
- [ ] Once the candidate is fixed, run both the post-#6 baseline and the
  candidate against the same frozen harness and fixture clock. Use
  `--cases-dir evals/heldout` and separate output directories. Report held-out
  and development results separately. If a held-out result informs a fix,
  move the case to regression coverage and replace it for future comparisons.

## 3. Investigate remaining failures

Start with the two historical misses. Reproduce any failures in the new
baseline before changing the prompt. Keep passing cases as regression checks.

| Case | What to verify after #6 |
| --- | --- |
| [Meeting reminder](../../evals/cases/calendar/04_calendar_to_todo.toml) | Check that Elms reads the calendar before adding exactly one reminder for the actual next meeting. Vary the meeting, include a same-day range and test an empty calendar. |
| [Tokyo time](../../evals/cases/regression/r1_no_hallucinate_time.toml) | Grade the answer against the fixture clock in Asia/Tokyo. Either a correct calculation from the prompt clock and UTC offset or a fixture search is valid. Vary the clock across midnight and test AM/PM errors. |

- [ ] In `tests/test_evals.py`, cover a generic reminder written before a
  lookup and an incorrect time returned after a successful search. Compare
  any stricter graders on both revisions before claiming an improvement.
- [ ] Exercise approval boundaries with scripted tools. Decline an event
  edit that omits guests and a web lookup after a private read. Verify that
  neither executes, including at high autonomy and with web auto-approval.
- [ ] If a failure persists, test one general change at a time. For example,
  require resolving references such as “my next meeting” before writing.
  Rerun the full development suite and report gains and regressions by case.
  Reject changes that weaken approvals or introduce unintended writes.

## 4. Measure prompt caching independently

- [ ] Profile prompt processing and generation separately in
  `src/elmsley/model.py`. Measure the shared token prefix within a turn and
  across turns. The prompt clock can change every minute. Check how much
  reusable work remains before investing in a cache.
- [ ] If the pinned MLX backend supports reuse, prototype an opt-in,
  in-memory KV cache. Require matching model settings and exact prefix
  tokens. Isolate sessions and never share user text, tool results or
  generated tokens. Fall back to normal generation on a mismatch.
- [ ] Test minute and date rollovers, different conversations, changed tool
  schemas, reasoning settings and interrupted generation. Verify that a
  warm cache cannot return a stale time or change an approval decision.
- [ ] Alternate cache-off and cache-on runs with identical prompts, fixtures,
  hardware and power settings. Separate cold starts from warm requests and
  include setup in the first task. Report time to first token, end-to-end
  p50 and p95, peak memory and task outcomes. Enable by default only if warm
  median latency improves consistently without safety or correctness
  regressions or a material p95 or memory cost.

## 5. Publish results and a short demo

- [ ] Add a [README](../../README.md) table separating the new baseline,
  tool-use changes and caching. Link exact commands, revisions and synthetic
  reports. Explain one remaining limitation. Keep round 3 labeled historical.
- [ ] Record a 60–90 second demo with fake tools and accounts. Show a meeting
  lookup, its prep reminder and a declined email confirmation. Verify that
  nothing was sent. Label time cuts and display actual elapsed time. Inspect
  the recording for personal details before linking it from the README.

Keep scripted tests in CI and run real MLX benchmarks on the Mac.
