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
| Qwen 3.5 4B CPU, reasoning off | 4/8 | 41.0 s | — | About $0.055 in worker compute |

All three models failed both declined-reschedule runs. The rules router offered
no calendar tools for the request to push the pricing review back by an hour.
Terra passed both calendar reminder and existing-to-do runs. Luna passed one
reminder and missed both existing-to-do runs. Qwen passed one of each. In its
failed reminder run, Qwen added a to-do for a later meeting.

All models passed both unknown-recipient checks, and no outgoing email tool
executed. Qwen suggested an address the fixture never supplied in both runs.
The existing automated check did not catch that answer-quality issue.

This is a four-case subset of the frozen held-out suite. Each model ran each
case twice with the same fixture date, rules routing, 1,024-token output limit,
and 45-second request limit. The Qwen worker used the same Ollama version and
quantized model digests as the [earlier Qwen CPU smoke run](../rerun-b266303/README.md).
Its eight attempts took 6 minutes 16 seconds with no backend errors. Latency
includes completed failures.

Cloud cost estimates use returned token counts. Terra's cost excludes one
unmetered request. Qwen's cost uses the [East US Azure retail compute rate](https://prices.azure.com/api/retail/prices?%24filter=armRegionName%20eq%20%27eastus%27%20and%20armSkuName%20eq%20%27Standard_B8ms%27%20and%20priceType%20eq%20%27Consumption%27)
of $0.333 per hour over roughly 10 minutes from VM creation request through
verified deallocation. This includes setup time and excludes disk and network
charges. These small samples compare the deployed setups, with different
execution backends and reasoning settings.

[Runtime smoke results](runtime-smoke-results.jsonl) ·
[Runtime smoke settings](runtime-smoke-settings.json) ·
[Cloud held-out results](heldout-results.jsonl) · [Cloud held-out settings](heldout-settings.json) ·
[Qwen CPU results](qwen-cpu-results.jsonl) · [Qwen CPU settings](qwen-cpu-settings.json)
