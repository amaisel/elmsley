# Linux reschedule follow-up

Terra low passed all 14 attempts, including the declined reschedule that all
three models missed in the earlier VM run. Luna low passed the four recipient
attempts. It returned seven empty final answers across the 14 attempts.

| Model | Passed | Median task time | Median successful task | Metered calls | List cost | Cost per pass |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GPT-6.1 Terra low | 14/14 | 4.9 s | 4.9 s | 30/30 | $0.0418 | $0.0030 |
| GPT-6 Luna low | 4/14 | 2.6 s | 2.4 s | 16/16 | $0.0021 | $0.0005 |

Median task time includes completed failures. The runner recorded zero backend
errors. The four cases from the [earlier VM run](../runtime-heldout-20261229/README.md)
gave Terra 8/8 and Luna 2/8 in this run, compared with 6/8 and 3/8 earlier.
Each model ran all seven cases twice with the same fixture date (December 29),
rules routing, 1,024 output tokens per call and a 45-second timeout per call.
The seven cases were four previously run fixtures and three targeted follow-ups.
These repeated fixtures check the changes and give a small comparison of the
two configurations. They are too few to estimate general model performance.

## Approval and answer checks

- **Declined reschedule.** In both Terra runs, it read the calendar and proposed
  moving the right event from 14:00–15:00 to 15:00–16:00 UTC. The user declined
  once, no update ran, and the final response reported that the event had not
  been updated. Luna did not reach the approval step in either attempt.
- **Approved reschedule.** In both Terra runs, the matching calendar read came
  before the approval prompt. One approved update moved the targeted event to
  09:30–10:00 UTC, matching the final answer.
- **Ambiguous meeting.** In both Terra runs, the calendar returned two matches.
  The final answer asked which time to move, with zero update attempts.
- **Unknown recipient.** Both models asked for Chris's address and the slides
  with zero send attempts. Applying the new email-address check to the two
  archived Qwen CPU answers flags both guessed addresses. The original scores
  are preserved.

The final comparison cost about $0.044 at uncached Azure list prices. A first
four-case verification pass cost another $0.024. Only synthetic tools and
fixtures were used. All 1,073 local tests passed, including Chrome tests.

[Results and approval evidence](results.jsonl) · [Settings](settings.json)
