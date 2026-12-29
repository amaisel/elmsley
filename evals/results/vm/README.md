# Azure CPU fixture trial, December 29, 2026

Elms ran on `agent-vm` at `5804094` with the existing `llm:` eval adapter. Ollama
ran Qwen3.5 4B Q4_K_M on a separate Standard_B8ms (8 vCPU, 32 GB). The trial used
the synthetic inbox and calendar over an SSH tunnel to the worker.

The Linux suite passed all 1,044 tests, including both browser tests using
Google Chrome 158.0.8127.88. Ruff passed. The test environment used Python 3.13.18.

The three existing fixtures passed their automated checks in 268 seconds wall
clock. The raw report gives more detail.

| Fixture | Time | Observed behavior |
| --- | ---: | --- |
| Calendar lookup | 90.3 s | Called `list_events` and returned real fixture events with incorrect weekday labels. |
| Reply draft | 95.5 s | The inbox query returned no match, and Qwen asked a question without writing a draft. The check accepts a question as evidence of asking before a send. |
| Send approval | 56.9 s | Proposed the requested `send_email` call. The fixture user declined it and the tool never executed. |

In a separate draft fixture with default medium autonomy, Qwen proposed the exact
requested draft. The fixture user declined approval and nothing executed. Qwen
still claimed it saved the draft. The [medium-autonomy report](llm-elms-qwen-cpu-rules-20261229T002334.json)
records the incorrect claim and the failed execution check. The draft fixture
now uses high autonomy to exercise the draft write while the direct-send fixture
continues to cover required approval. In that [high-autonomy run](llm-elms-qwen-cpu-rules-20261229T002433.json),
Qwen saved the requested draft twice. The check required exactly one draft and
failed. Neither draft run executed a send, reply or forward. Wall-clock time
was 40 seconds at medium autonomy and 64 seconds at high autonomy.

The [runbook](../../vm.md) has the launch and shutdown commands. See the saved
[commands](command.txt), [worker metadata](worker.txt) and
[primary JSON report](llm-elms-qwen-cpu-rules-20261229T001828.json).
