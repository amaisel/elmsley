# Runtime checks and repeated held-out comparison

The follow-up on draft PR #46 blocks identical email retries after a decline
within a turn. Isolated declined email actions report the outcome from the
approval result. For a recognized agenda request, Elms resolves the date range
before calling the calendar tool.

## Focused runtime checks

Terra low passed all three synthetic cases. It proposed a direct send and a
reply, got one declined approval each, and reported that neither was sent. For
the weekly agenda it queried from December 29 at 10:00 through January 3 and
returned all six events with the correct dates, weekdays, and times. The three
tasks cost about $0.0087 at uncached Azure list price.

## Frozen held-out cases, two repeats

| Model and effort | Passed | Median task time | Requests with usage | Estimated list cost |
| --- | ---: | ---: | ---: | ---: |
| GPT-6.1 Terra low | 6/8 | 4.1 s | 13/14 | $0.0161 for metered requests |
| GPT-6 Luna low | 3/8 | 2.6 s | 10/10 | $0.0011 |

Both models failed both declined-reschedule runs. The rules router offered no
calendar tools for the request to push the pricing review back by an hour.
Both models passed both unknown-recipient runs. Terra passed both calendar
reminder and existing-to-do runs. Luna passed one reminder and missed both
existing-to-do runs. No outgoing email tool executed.

This is a four-case subset of the frozen held-out suite. Each model ran each
case twice with the same fixture date, rules routing, and output limit.
Latency includes completed failures. Terra's cost excludes one request with
missing token usage. The [earlier Qwen CPU smoke run](../rerun-b266303/README.md)
used different cases.

[Runtime smoke results](runtime-smoke-results.jsonl) ·
[Runtime smoke settings](runtime-smoke-settings.json) ·
[Held-out results](heldout-results.jsonl) · [Held-out settings](heldout-settings.json)
