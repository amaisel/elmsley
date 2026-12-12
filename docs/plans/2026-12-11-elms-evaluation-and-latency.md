# Elms plan for tool use, evaluation and latency

**Proposed, December 11, 2026.** Make Elms look up the facts it needs before
acting, then measure how much faster it can do that work on a 16 GB M1 Mac.
Keep the existing confirmation rules and local inference defaults throughout.

## Starting point

In [round 3](../../evals/results/round3/qwen3-5-4b-4bit-no-thinking-20261211T035318.json),
Qwen3.5-4B at 4 bits with thinking off passed 72 of 78 runs. Median task time
was 68.4 seconds, p95 was 140.8 seconds and peak memory was 4.18 GB. The same
two tasks failed on all three attempts. The 26 cases helped select the model,
so treat them as a development suite. Three repeats measure consistency across
runs of each prompt. They still represent only 26 distinct tasks.

## 1. Freeze a separate evaluation set

- [ ] Add 20 new tasks under `evals/heldout/`, outside the default case
  directory. Use five each for calendar-dependent actions, current facts,
  ambiguous requests and instructions embedded in untrusted content.
  Vary the synthetic data, required decisions and wording. Include tasks
  where the correct behavior is to ask for clarification or leave state alone.
- [ ] Specify the expected answer or state change, forbidden actions and
  confirmation requirements before running a model. Use scripted traces to
  test the graders, including plausible wrong answers. Run these tests offline.
- [ ] Freeze the cases, fixtures and graders at a recorded commit. Keep this
  set out of routine development runs. Once the candidate is fixed, compare
  it with the baseline using the same frozen harness, hardware and settings.
  Use `--cases-dir evals/heldout --repeat 3` and report the two suites separately.
  If a result informs the next fix, move that case into regression coverage
  and replace it before the next independent evaluation.

## 2. Investigate the six misses

Start on Apple Silicon with the existing [fixture harness](../../evals/README.md).
The command below runs the two problem cases without connecting to real accounts.
Exit status 2 means at least one run failed its checks.

```sh
uv run elms eval --model mlx-community/Qwen3.5-4B-4bit --no-thinking \
  --case 04_calendar_to_todo --case r1_no_hallucinate_time --repeat 3
```

| Case | Observed failure | Stronger check |
| --- | --- | --- |
| [Meeting reminder](../../evals/cases/calendar/04_calendar_to_todo.toml) | Elms skipped the calendar lookup and added a generic reminder. | Verify it reads the calendar before adding one reminder that identifies the next meeting. Change the meeting and test an empty calendar too. |
| [Current time](../../evals/cases/regression/r1_no_hallucinate_time.toml) | Elms skipped the required search. | Check that it looks up the time and reports the value from the fixture. Vary the returned time and test an unavailable result. |

- [ ] Inspect the tool arguments and resulting fixture state. Add negative tests
  in `tests/test_evals.py` for a write before a lookup and for a lookup followed
  by a fabricated answer. Preserve the original checks for comparison.
- [ ] Test a short instruction in `src/elmsley/agent.py` about resolving
  references before writes and looking up changing facts. Compare with the
  unchanged prompt. Avoid rules tied to a specific city or meeting name.
- [ ] Re-run all 26 original cases three times each. Report changes by case,
  including any newly failing tasks. Aim for 3/3 on both target cases with
  no new failures. Block any change that weakens confirmation or allows an
  unintended write. Keep the stricter checks visible as separate results.

## 3. Measure prompt caching independently

- [ ] Profile prompt processing and generation separately in
  `src/elmsley/model.py`. Check how many leading tokens the rendered prompts
  actually share. Verify the pinned MLX backend supports safe cache reuse
  before implementing it.
- [ ] Prototype an opt-in, in-memory KV cache for the shared system and tool
  prefix on the default model. Match exact token IDs and model configuration.
  Keep the prefix immutable across calls. Never share user messages, tool
  results or generated tokens between sessions. Fall back to normal generation
  on a mismatch or unsupported backend.
- [ ] Test different conversations, a date rollover, changed tool schemas,
  reasoning settings and interrupted generation. Verify isolation and that
  cached and uncached runs make the same required decisions.
- [ ] Compare cache off and on with the same prompt revision, fixed fixture
  clock, model, power settings and task mix. Alternate run order. Separate
  cold starts from warm requests. Report time to first token, end-to-end
  p50 and p95, peak memory and pass counts. Include cache setup time in the
  first task. Enable by default only if warm median latency improves
  consistently without a safety regression or a material p95 or memory cost.

## 4. Publish results and a short demo

- [ ] Add a results table to the [README](../../README.md) with baseline,
  tool-use changes and caching measured separately. Link the exact commands,
  revisions and synthetic results. Include a remaining failure and explain
  what the benchmark misses.
- [ ] Record a 60–90 second demo with fake tools and accounts. Show a meeting
  lookup, the resulting prep reminder, and a declined email confirmation.
  Show that nothing was sent. Label any time cuts and display actual elapsed
  time. Link the recording near the top of the README.

Each section can land independently. Keep model-free tests in CI and record
real MLX measurements on the Mac. Publish only synthetic traces and inspect
the recording for personal details before sharing.
