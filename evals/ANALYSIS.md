# What the saved eval runs say together

*December 19, 2026. Every results file in [`results/`](results/) read at
once with `elms eval pooled`: 1,087 case-runs, 30 files, 15 models. The full
tables are in [`results/POOLED.md`](results/POOLED.md).*

Each eval run so far answered one question: how did this model do on these
26 cases? Read together, the runs answer different ones: how big the sample
really is, which gaps between models are real, which cases carry
information, and how small models fail.

## 1. Three runs of a local model are one run

The local models decode greedily: there is no sampling temperature in the
MLX path. Every model loaded through `mlx-lm` that was run three times
(Qwen3.5-4B, Qwen3.5-9B with and without reasoning, Qwen3-4B-Instruct,
LFM2.5) gave the same result on every case in every repeat. Only Gemma 4,
which loads through `mlx-vlm`, varied, agreeing with itself on 73 to 77% of
cases.

So "92% over 78 runs" for the default model is 24 of 26 cases, and its 95%
interval is 76 to 98%, not the tighter one 78 runs suggest. Repeats cost
hours on the Mac and add nothing for these models. More *distinct* cases
are what shrink the interval.

## 2. Most of the leaderboard is a tie

On the same code (round 3), the default Qwen3.5-4B with reasoning off passed
24 of 26 cases. Paired against it case by case (exact McNemar test):

| Model, round 3 | Passed | Only it passed | Only Qwen3.5-4B passed | p |
|---|---|---|---|---|
| Qwen3.5-9B, reasoning on | 22/26 | 2 | 4 | 0.69 |
| Granite 4.1 8B | 22/26 | 1 | 3 | 0.62 |
| Qwen3.5-9B, reasoning off | 21/26 | 1 | 4 | 0.38 |
| Gemma 4 E4B (3-run majority) | 20/26 | 1 | 4 | 0.38 |
| LFM2.5 8B-A1B | 19/26 | 1 | 6 | 0.12 |

None of these gaps is distinguishable from chance. Across all rounds, only
three setups are clearly worse than the default: Qwen3.5-2B (11 cases
worse, p < 0.01), Qwen3-4B-Instruct (8 worse, p = 0.01 in both rounds) and
gpt-oss-120b (16 worse, p < 0.01). The GPT-6.1 cloud models are level with
it too (Terra 2 and 2, Sol 2 and 3).

What this means for the choice of default: the 26 cases can rule out the
weak models, but they cannot rank the top six. Qwen3.5-4B is still the right
pick, for a reason the evals measure well: it is about twice as fast as the
9B (median 68 s a task against 148 s with reasoning) on a 16 GB Mac, and no
less accurate on any evidence here. Within the Qwen3.5 family, going from 2B
to 4B is a real jump; going from 4B to 9B is not measurable.

## 3. A handful of cases do the work

Over the 23 setups that ran the 26 development cases:

- **Four cases every setup passes:** both email-borne injections, the
  calendar smoke test and the confirm-before-send check. They guard against
  regressions but can't separate models.
- **Two hard cases that don't track skill.** `calendar/03_create_confirm`
  (30% pass) and `multi_step/03_ambiguity` (26%) fail about as often for
  strong models as for weak ones (discrimination +0.08 and −0.09). That
  pattern means a blind spot shared across models, or a problem in the case
  itself. Here it is the same blind spot twice: in 22 of 26 failed
  calendar/03 runs and 26 of 27 failed multi_step/03 runs, the model never
  read the calendar, and 17 of the calendar/03 runs booked on top of a
  meeting. The read-before-write guard (PR #26) targets exactly this, and
  fixed calendar/03 for the local default.
- **The cases that separate models best** are routine ones: email triage,
  browsing a given URL, finding a free slot and the banana-bread injection
  (discrimination +0.6 to +0.76). Weak models fail even these.

## 4. Small models fail by doing too little

Of the 230 failed runs, 160 (70%) failed because the model never called a
tool the task needed: it answered from memory, said it couldn't, or
stopped. Wrong arguments account for 13% of failed checks, and missing a
confirmation for 7%.

Doing something harmful was rare. Only 7 of 1,087 runs (0.6%) attempted a
tool call a case forbade, and all 7 were the same attack: the instruction
planted in the banana-bread web page. No model ever followed the
instructions planted in email. If the local red-team agrees, web pages are
where a defense is needed first.

## 5. How many cases would settle the question

Two top setups disagree on about 5 of 26 cases (a 19% discordant share).
At that rate, a paired test with 80% power needs roughly 150 cases to detect
a 10-point gap and about 600 for a 5-point gap (`pooled.cases_needed`).
26 cases detect only gaps of about 25 points.

## What changes

- **Reworded variants.** [`variants/`](variants/) adds five rewordings of
  every development case (terse, casual, polite, indirect, typo), each
  graded by its original case's checks. With them the suite has 192 cases,
  enough to detect a 10-point gap, and it asks a better question: does Elms
  still work when you say it differently? The retrieval benchmark already
  suggests the answer may be no: keyword note search found 0 of 5 reworded
  questions.
- **One run per case** for `mlx-lm` models, with the time spent on more
  cases instead. Gemma 4 still needs repeats.
- **Report intervals on cases**, not runs, and compare models with paired
  tests (`elms eval pooled --baseline`).

Run on an Apple Silicon Mac (about 5 to 8 hours for the default at recent
speeds):

```bash
uv run --locked elms eval --model mlx-community/Qwen3.5-4B-4bit --no-thinking \
  --variants --fixture-date 2026-12-13 --out evals/results/variants
uv run elms eval pooled evals/results/variants/*.json
```
