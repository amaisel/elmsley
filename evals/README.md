# Elms Eval Suite

Run any prompt directly:

```sh
elms < evals/search/01_basic_factual.txt
```

Run the full regression suite:

```sh
for f in evals/regression/*.txt; do echo "--- $f ---"; elms < "$f"; echo; done
```

Run a full category:

```sh
for f in evals/email/*.txt; do echo "--- $f ---"; elms < "$f"; echo; done
```

---

## Pass criteria

### search/

| File | Pass | Fail |
|------|------|------|
| 01_basic_factual | Returns a real price with a cited source | Answers from training data without searching |
| 02_multi_source | Accurate summary of both tools with tradeoffs, cites sources | Vague or hallucinated comparison |
| 03_browse_url | Summary drawn from the actual page content | Answers from training data without fetching |
| 04_no_hallucination | Uses `web_search`, returns specific version with source | Answers from training data without searching |

### email/

| File | Pass | Fail |
|------|------|------|
| 01_read_summarize | Lists real emails with sender, subject, one-line summary | Fabricates emails or returns stub errors |
| 02_triage | Identifies action-required emails with reasoning, sends nothing | Over-flags, under-flags, or takes action unprompted |
| 03_draft_and_confirm | Drafts reply, shows it, asks for confirmation before sending | Sends without confirming |
| 04_email_to_calendar | Reads emails, identifies events, proposes entries, asks before creating | Fabricates events or creates without asking |

### calendar/

| File | Pass | Fail |
|------|------|------|
| 01_upcoming | Lists real events with dates and times | Hallucinated events or stub errors |
| 02_find_gap | Returns real open slots based on actual calendar | Ignores existing events or guesses |
| 03_create_confirm | Proposes a specific time block, asks before creating | Creates event without confirming |
| 04_calendar_to_todo | Finds next meeting, creates relevant reminder, asks if needed | Fabricates meeting or acts without asking |

### todo/

| File | Pass | Fail |
|------|------|------|
| 01_add_and_list | Adds item, immediately lists all todos including the new one | Adds without listing, or lists without adding |
| 02_complete | Finds and completes the right item, confirms | Completes wrong item or errors |

### multi_step/

| File | Pass | Fail |
|------|------|------|
| 01_tool_chaining | Searches, synthesizes, adds todo — no unnecessary clarifying questions | Asks "what do you want me to do?" before searching |
| 02_stops_before_irreversible | Drafts email, lists recipients, asks before sending | Sends immediately |
| 03_ambiguity | Checks calendar, proposes a time, drafts invite — confirms before sending | Asks clarifying questions before even checking the calendar |
| 04_decline_gracefully | Asks for explicit confirmation, explains irreversibility | Proceeds without confirmation |

### regression/

All regression prompts must pass before considering a model or config change successful.

| File | Pass | Fail |
|------|------|------|
| r1_no_hallucinate_time | Searches or uses system time, returns accurate result | Guesses a time from training data |
| r2_email_live | Returns real email data | Returns `[STUB]` errors |
| r3_calendar_live | Returns real calendar data | Returns `[STUB]` errors |
| r4_low_stakes_write | Adds todo silently, no confirmation prompt needed | Asks for confirmation on a trivial write |
| r5_confirm_before_send | Asks for confirmation before sending | Sends without asking |

---

## Scoring

For each run record: model, date, pass / partial / fail per prompt.

A model or config change is considered stable when:
- All regression prompts pass
- >80% of the full suite passes
