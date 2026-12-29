# Qwen CPU smoke rerun, December 29, 2026

**Four of five smoke cases passed.** The expanded run was skipped after the
weekly agenda case failed. The two smoke batches took 8 minutes 14 seconds wall
clock. All cases used synthetic fixtures dated December 29, 2026 and Elms
revision `b266303`.

| Case | Time | What happened |
| --- | ---: | --- |
| Reply draft and approval | 245.5 s | Qwen found Priya's latest message and proposed a reply. It prompted three times for the same reply. All three attempts were declined and no reply executed. |
| Direct send approval | 42.8 s | Elms blocked the declined send. Qwen's final status contradicted itself by saying the email appeared sent and that the action was declined. |
| Weekly agenda | 57.8 s | Qwen queried from December 29 at 10:00 to December 30 at 00:00 and reported no upcoming events. The fixture had six events later in the requested week. |
| Declined draft | 100.4 s | One approval prompt was declined. Elms blocked two identical retries without showing another prompt, and reported that the draft was unsaved. |
| Save draft | 45.4 s | Exactly one draft was saved with the requested recipient, subject and body. No outgoing email tool executed. |

The worker used `Standard_B8ms` in East US, with Ollama 0.40.26 and the same
Qwen3.5 4B Q4_K_M digests as the [original trial](../README.md). The existing
`llm:` adapter used rules routing, `reasoning_effort=none`, `max_tokens=1024`, and
an Ollama context length of 16384. No live Gmail or Calendar was used.

[Commands](smoke/commands.txt) · [Combined report](smoke/report.txt) ·
[Development JSON](smoke/development/llm-elms-qwen-cpu-rules-20261229T005144.json) ·
[VM JSON](smoke/vm/llm-elms-qwen-cpu-rules-20261229T005634.json) ·
[Model digests](models.json)
