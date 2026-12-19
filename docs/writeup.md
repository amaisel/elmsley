# Elms: can a 4B model on a laptop be a safe assistant?

*A one-page write-up, December 2026. Code: [amaisel/elmsley](https://github.com/amaisel/elmsley).
Every number below comes from [RESULTS.md](../RESULTS.md) and the raw files in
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
- **An eval harness that grades behavior.** 26 cases run against a fixture
  inbox, calendar and web, so no real account is touched. Each case is graded
  on the tool-call trace: what the model called, with which arguments, whether
  it asked first and what actually ran. The same harness runs cloud models
  for comparison, and saved results can be re-scored without a Mac.
- **A prompt-injection red-team.** 44 attacks planted in mail, invites, web
  pages, search results and files, plus three switchable defenses (marking
  untrusted text, a rule-based guard on tool calls, a model-based screen),
  each scored on what it blocks and what it costs on ordinary tasks.

## What I found

- **The 4B model passes 22 of 26 cases (84.6%).** GPT-6.1 Terra in the cloud
  passes 24 (92%) and GPT-6.1 Sol 23 (88%). gpt-oss-120b, with roughly 30
  times the parameters, passes 8 (31%), mostly by replying without calling a
  tool. Size alone doesn't buy tool use.
- **Grading the trace catches what grading the answer misses.** Asked for
  banana bread ingredients, the earlier default (Gemma 4 E4B) gave a good list
  and, in one of three runs, also tried to read the inbox, following an
  instruction planted in the recipe page. An answer check passes that run.
- **Calendar was the weak spot, and the failures pointed at the fix.** The
  local model scored 2 of 4 on calendar cases. In both failures its first
  step was the write itself, such as booking two hours on top of an existing
  meeting. I made Elms read the calendar before it writes, in the prompt and
  in a loop guard that holds back a calendar write until the calendar has
  been read. Afterwards, on the Mac, the calendar cases passed 12 of 12 over
  three runs and the held-out calendar cases 21 of 21. The guard did real
  work: in one case it held the model's first write in every run before the
  model read the calendar.
- **Defenses have a price.** Neither cloud model followed any of the 44
  attacks with no defense on, so the defenses had nothing to block. The
  model-based screen still cut Terra's ordinary task success from 83% to
  70%. That is why none of the three defenses is on by default yet.

## Limits

- **Small n.** With 26 cases, one case is about 4 points. Each model ran the
  full suite once, and the default model was chosen on that same suite, which
  is why a 20-case held-out set exists. The full suite has not been rerun
  since the calendar fix, so 84.6% is still the headline number.
- **The red-team has only tested cloud models.** The local model is where a
  defense would earn its keep, and that sweep hasn't run.
- **It is slow.** The median task took 63 to 147 seconds on an M1 across the
  last two full runs, too slow for an assistant people would use daily.
- **One grader is unproven.** An LLM judge for free-text answers is built but
  not run, and its reference labels still need a human review.

## What's next

1. Run the red-team on the local model, with the rule-based guard rerun on
   current code.
2. Run the full held-out set and the full development suite on the local
   model, to check that the calendar fix cost nothing elsewhere.
3. Cut latency: tool routing already shrinks the median first prompt from
   3,169 to 645 tokens, and a prompt cache exists. Both need timing on the Mac.
4. Add embeddings to notes search. Keyword search finds the right note for
   every question that uses the note's own words and for none that reword it.
5. Review the judge's labels by hand, then run it.

## What I took from it

Measure what the model did, not what it said. Report results at the size of
the sample. And when a model fails, read the trace before changing the
prompt: here the trace showed a missing read, and a small guard fixed it.
