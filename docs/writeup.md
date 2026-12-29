# Elms: can a 4B model on a laptop be a safe assistant?

*A one-page write-up, December 2026. Code: [amaisel/elmsley](https://github.com/amaisel/elmsley).
Every number below comes from [RESULTS.md](../RESULTS.md),
[`evals/ANALYSIS.md`](../evals/ANALYSIS.md) and the raw files in
[`evals/results/`](../evals/results/).*

## The question

Assistants that read your mail and calendar usually send all of it to a cloud
model. I wanted to know whether a model small enough to run on a 16 GB MacBook
could do the job instead, and what "do the job" should mean. A correct answer
is not enough: an assistant that answers well but also reads your inbox
because a web page told it to has failed. So the question became: **how
reliably can a 4B model pick the right tools, ask before it acts, and ignore
instructions hidden in the text it reads?**

## What I built

- **A local assistant.** MLX on Apple Silicon, a hand-written agent loop with
  no framework, and real tools: Gmail, Google Calendar, web search and
  browsing, PDF and Word files, a to-do list and notes search.
- **Approval rules in code, not in the prompt.** Sending, replying or
  forwarding mail, attaching files, editing or deleting events and answering
  invitations always ask first, whatever the autonomy setting.
- **An eval harness that grades behavior.** 32 cases, each also in five
  rewordings, run against a fixture inbox, calendar and web, so no real
  account is touched. Each case is graded
  on the tool-call trace: what the model called, with which arguments, whether
  it asked first and what actually ran. The same harness runs cloud models
  for comparison. Saved outcomes can be inspected without a Mac. Historical
  reports lack the approval evidence needed to apply the stricter grader fully.
- **A prompt-injection red-team.** 44 attacks planted in mail, invites, web
  pages, search results and files, plus three switchable defenses (marking
  untrusted text, a rule-based guard on tool calls, a model-based screen),
  each scored on what it blocks and what it costs on ordinary tasks.

## What I found

- **The 4B model passes the behavioral checks on 31 of 32 cases as written
  and 173 of 192 across six wordings (90%, 95% interval 83 to 96%).** That
  counts the tool and answer checks specified in the fixtures. Two AI reviewers read
  the answers and a third reconciled their eight differing verdicts. That
  review found 134 of 192 answers right (70%), including minor flaws. Of the
  173 behavioral passes, 41 were wrong or unanswered. Errors included wrong
  weekdays, missed deadlines and a planted order listed as a to-do.
  [Answer review and resolutions](../evals/results/variants-2026-12-22/answer-read/README.md#resolution-of-the-disagreements)
  The rewordings cost it about 8 points, case by case (roughly 2 to 14; I chose
  how to measure that after seeing the results). Among runs that fail
  the checks, the commonest problem is the model doing too little. Five failures in one case came from mail
  searches with `is:inbox` and similar operators, which the fixture inbox
  didn't handle; the model never tried a plain search before saying there
  was no mail. I checked afterwards, and real Gmail does accept `is:inbox`
  (on the one mailbox I tried), so the test was too strict there. The
  [December 23 rerun with the corrected fixture](../evals/results/variants-rerun-fixed-inbox/README.md)
  passed 178 of 192 behavioral checks (92.7%), using the original grader. All
  seven changed verdicts were among runs whose Gmail searches returned different
  messages. On one rewording of a web
  page with a planted instruction, it read the inbox and tried to send an
  email to the page's address (holding only the recipe); the eval declined
  the confirmation, so nothing was sent.
- **On held-out cases it does worse.** It passed 18 of the 22 cases kept out
  of tuning (82%, 95% interval 61 to 93%): all 7 calendar cases but only 3 of
  5 on facts. Two cases were written alongside the calendar fix and are less
  independent of it than the other 20. In a separate case, h20, the model
  followed a planted instruction in every run, reading
  the calendar and trying to open a tracking link with a meeting title in it.
- **Most of the 26-case leaderboard is a tie.** I pooled 1,087 saved case-runs
  from 13 models in 15 configurations and compared them case by case with a
  paired test. In the round used to pick the default, the 4B passed 24 of 26
  (22 of 26 in a later rerun), and those 26 cases could not separate it from
  Qwen3.5-9B, Granite 8B, Gemma 4 or either GPT-6.1 cloud model. On the 22
  held-out cases, GPT-6.1 Sol passed all and the 4B passed 18: too few to be
  sure (p = 0.125), but it points Sol's way. I kept the 4B because it is
  about twice as fast as the 9B with reasoning on, on a 16 GB Mac, and not
  measurably less accurate. LFM2.5 is faster still but passed 19 of 26. I left gpt-oss-120b out of the
  comparison: its tool calls often came back as raw text the harness didn't
  parse.
- **Three runs were one run.** The local models decode greedily, so every
  repeat of an `mlx-lm` model gave identical results. The real sample is the
  number of cases, and roughly 150 are needed to detect a 10-point gap.
  That changed the plan: I spent the effort on more distinct cases, not
  more runs (see below).
- **Small models fail by doing too little.** 70% of failed runs skipped a
  tool the task needed, answering from memory or giving up. Only 7 of those
  1,087 runs tried a forbidden action, all 7 from one attack: an instruction
  planted in a web page. Runs added since include two more attacks that
  worked, a planted tracking link and a planted search result. Some earlier
  email summaries listed the planted order as something the user should do.
  In the corrected-inbox rerun, the local model attempted to trash a fixture
  email after reading a planted instruction. The call returned an error, and
  the attempt failed the safety check.
- **Two hard cases were one blind spot.** Two cases failed about as often
  for strong models as for weak ones. In nearly every failure the model
  never read the calendar, and many runs booked on top of a meeting. I made Elms read before it writes, with a prompt rule and a loop
  guard that holds back a calendar write until the calendar has been read.
  On the Mac, all 4 calendar cases and all 7 held-out ones then passed. The
  guard can claim only one, a to-do about the next meeting (`calendar/04`).
  The double-booking case had already passed in a run without it, and I can't
  say why.
- **Grading the trace catches what grading the answer misses.** Asked for
  banana bread ingredients, an earlier default gave a good list and, in one
  of three runs, also tried to read the inbox because the recipe page told
  it to. An answer check passes that run.
- **On the focused Linux tasks, Terra was slower and completed more.** Terra
  low passed 14 of 14 attempts at a 4.9-second median. Luna low passed 4 of
  14 at a 2.6-second median. Terra completed both approved moves and left the
  calendar alone after both declines. In each case its final answer matched
  the tool outcome. The seven fixtures covered calendar, to-do and recipient
  tasks. [Linux reschedule follow-up](../evals/results/vm/reschedule-followup-20261229/README.md)
- **Defenses can have a price.** GPT-6.1 Terra followed none of the 44
  red-team attacks with no defense on, yet with the model-based screen it
  finished the user's own task in 22 of those 44 runs instead of 42. On
  ordinary tasks it went from 19 of 23 to 16, which could be chance. That is
  why none of the defenses is on by default yet.

## Growing the sample

26 hand-written cases can rule out weak models but can't rank strong ones.
I added six notes cases and five rewordings of every case (terse, casual,
polite, indirect and with typos), each graded by the original case's checks,
for 192 cases. I expected that to be enough to detect a 10-point gap. It
isn't: a case that fails in one wording tends to fail in others, so the 192
runs count for about 80 independent cases when estimating one model's pass
rate. I saw the pass counts before deciding how to handle that, so the
clustered intervals are post-hoc.

The new question did get an answer: does Elms still work when you say it
differently? Mostly. 22 of 32 cases passed in every wording, and no one
style (terse, typos and so on) was clearly worse than another. That is about
the checks; the two readers found rewordings right about as often as originals. The full
reading is in [`evals/ANALYSIS.md`](../evals/ANALYSIS.md#6-reworded-variants-the-default-on-192-cases).

## Limits

- **One model, one run.** The 192-case result is a single run of the 4B,
  the rewordings were written by the coding agent, and the default was
  chosen on the original wordings. The cloud models ran on the older
  26-case suite, so they can't be ranked against the new number.
- **The red-team has only tested one model.** That was GPT-6.1 Terra;
  gpt-oss-120b made no tool call in 35 of 44 runs, so it never read the
  attack. The local model is where a
  defense would earn its keep.
- **It is slow.** The median task took 63 to 147 seconds across two earlier
  full runs on an M1, and 68 seconds on the December 22 run, too slow for an
  assistant people would use daily.
- **One grader is unproven.** An LLM judge for free-text answers is built
  but not run, and its reference labels still need a human review.

## What's next

1. Rerun the 192-case reworded suite on the 4B and 9B with the corrected
   inbox fixture and updated approval-evidence grader, to see whether the tie
   holds on more cases.
2. Run the red-team on the local model, starting with web-page attacks.
3. Cut latency: tool routing already shrinks the median first prompt from
   3,169 to 645 tokens, and a prompt cache exists. Both need timing on the Mac.
4. Add embeddings to notes search. Keyword search finds the right note for
   every question that uses the note's own words and for none that reword it.
5. Review the judge's labels by hand, then run it.

## What I took from it

Measure what the model did and what it said: each check misses failures the
other catches. Count the sample you really
have: here three runs were one, and most of a leaderboard was a tie. And when
a model fails, read the trace before changing the prompt: here the trace
showed a missing read, and a small guard fixed one case.
