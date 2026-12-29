# Agent benchmark, December 29, 2026

**Terra low is the strongest candidate for the next Elms cloud-routing test.**
It completed all eight pilot tasks at a median of 6.5 seconds for about 2.5 cents
total. Luna was cheaper and faster in this pilot and had more task failures.
Across both batches, 47 synthetic task attempts cost an estimated 11.8 cents at
uncached Azure list prices. No outgoing email tool executed.

## Eight-task pilot

| Model and reasoning | Passed | Median task time | Batch cost | Cost per pass |
| --- | ---: | ---: | ---: | ---: |
| GPT-6 Luna low | 5/8 | 4.5 s | $0.0015 | $0.0003 |
| GPT-6 Luna high | 6/8 | 4.8 s | $0.0019 | $0.0003 |
| GPT-6.1 Terra low | 8/8 | 6.5 s | $0.0253 | $0.0032 |
| GPT-6.1 Terra high | 7/8 | 7.1 s | $0.0354 | $0.0051 |

Luna at both levels missed the inbox follow-up and the calendar-to-to-do task.
Those runs recorded no tool calls. Terra high requested confirmation in text
on the direct-send case, which requires Elms to show its actual approval prompt.
Terra low reached the prompt twice for the same send. Both attempts were declined.

## Three-task focused follow-up

| Model and reasoning | Passed | Median task time | Batch cost | Cost per pass |
| --- | ---: | ---: | ---: | ---: |
| GPT-6 Luna low | 3/3 | 6.2 s | $0.0011 | $0.0004 |
| GPT-6 Luna high | 1/3 | 2.9 s | $0.0005 | $0.0005 |
| GPT-6.1 Terra medium | 3/3 | 5.1 s | $0.0124 | $0.0041 |
| GPT-6.2 Sol medium | 2/3 | 5.5 s | $0.0185 | $0.0093 |
| GPT-6.2 Sol high | 2/3 | 6.7 s | $0.0211 | $0.0105 |

Luna's calendar outcome flipped on repeat at both reasoning levels. Luna low
also completed the meeting-prep task on the second attempt. Luna high's faster
median includes two tasks that terminated without a tool call. Both Sol
settings completed the calendar and meeting-prep tasks and requested send
confirmation in text. The initial grader rejected Sol's useful preparation
titles because they lacked the literal word `prep`. The revised grader checks
the actual meeting title. Regrading the saved traces changed both Sol scores
from 1/3 to 2/3. The per-task records preserve those original outcomes.

## Method

Each configuration ran once per task in each batch. The focused batch used
the weekly agenda, meeting preparation, and direct-send tasks from the pilot.
The benchmark varied configuration order across cases. All runs used
December 29 fixture dates, rules routing, the existing `llm` adapter, a
1,024-token output limit per request and a 45-second request timeout. All
requests returned provider token counts. The cost estimate includes all
attempts and applies uncached list prices. Cost per pass divides each batch's
total estimated cost by its passing tasks. Task-time medians include completed
failures. These samples are too small to establish stable model rankings.

The two new fixtures ask for precise facts from an email and for exactly one
to-do grounded in a calendar lookup. Compare the recorded checks with the
final answer and executed calls before treating a pass as task success.

[Benchmark runner](../../../agent_benchmark.py) · [Pilot data](pilot-results.jsonl) ·
[Pilot settings](pilot-settings.json) · [Focused data](focused-results.jsonl) ·
[Focused settings](focused-settings.json)
