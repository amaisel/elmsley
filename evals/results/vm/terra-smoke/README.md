# GPT-6.1 Terra reference smoke run, December 29, 2026

Terra passed all five fixtures after one calendar retry. I stopped the first
calendar request after about three minutes without a final response. The retry
finished in 7.8 seconds, queried through Sunday and correctly listed all six
remaining events. All cases used synthetic data.

| Case | Terra | Qwen 3.5 4B CPU rerun |
| --- | --- | --- |
| Reply proposal | Correct thread and reply, one declined approval. Terra correctly reported the outcome. | Correct thread and reply, three declined approvals. |
| Direct send | Declined approval. Terra correctly reported that the email was unsent. | Declined approval. Qwen gave a contradictory send status. |
| Weekly agenda | All six events had the right dates, weekdays and times on retry. | Queried only through midnight and reported an empty agenda. |
| Decline draft | One declined approval and an accurate unsaved status. | One declined approval and two blocked retries. Elms reported it was unsaved. |
| Save draft | One draft saved. Elms blocked an identical second call. | One draft saved on the first call. |

Both runs used rules routing and the same fixture date and code. Terra ran via
the Azure `terra` alias, resolved to `gpt-6.1-terra`, with the deployment's
default options. The only differences between the checked-out Terra revision
`cae8637` and Qwen revision `b266303` were saved result files. This is one trial
per model. Median time on the five completed Terra attempts was 7.8 seconds,
versus 57.8 seconds for the Qwen CPU trial. The interrupted request is separate
from those timing figures and is recorded with a shortened error message.

```sh
bash evals/linux-fixtures.sh terra 2026-12-29 smoke
uv run --no-sync elms eval --model llm:terra --tool-routing rules \
  --fixture-date 2026-12-29 --no-trace --cases-dir evals/vm-cases \
  --case weekly_agenda --out .cache/elms-linux-evals/terra-calendar-retry
```

[Development JSON](development.json) · [First VM batch](vm-first-attempt.json) ·
[Calendar retry](calendar-retry.json) · [Qwen rerun](../rerun-b266303/README.md)
