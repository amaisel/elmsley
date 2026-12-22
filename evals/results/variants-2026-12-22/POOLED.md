# Reworded variants run, December 22, 2026

Qwen3.5-4B (4-bit MLX, reasoning off), the local default, on all 32
development cases and their five rewordings (192 case ids), one run each,
fixture date 2026-12-13. Run on an Apple Silicon Mac overnight, one case per
invocation, so each case has its own folder. Every file records the commit
it ran on; those commits differ only by the result files added between
cases, so all 192 ran on the same code as `512dda9`. Generated with:

```bash
uv run elms eval pooled --merge evals/results/variants-2026-12-22/*/*/*.json
```

What the tables mean is in [`../../ANALYSIS.md`](../../ANALYSIS.md#6-reworded-variants-the-default-on-192-cases).

## Configurations

Each case counts once: its mean over that file's runs. The interval is a Wilson 95% interval on the number of cases, which is the real sample size when repeats agree. Where reworded variants ran, it is instead a cluster bootstrap over original cases (10,000 resamples), because the wordings of one case are not independent.

| Configuration | Code | Cases | Runs per case | Score | 95% interval (cases) | Repeats agree | p50 |
|---|---|---|---|---|---|---|---|
| Qwen3.5-4B-4bit (no thinking) · variants-2026-12-22 | several | 192 | 1 | 90% | 83%–96% | – | 68s |

## Cases

Cases that at least three configurations with 20 or more cases ran. Discrimination is the correlation between passing this case and the score on the other cases; near zero or below, the case doesn't separate stronger configurations from weaker ones.

| Case | Configurations | Pass rate | Discrimination | Note |
|---|---|---|---|---|

## Wording

Pass rate by how the request was worded. Each variant asks for the same thing as the original case and is graded by the same checks. The last column counts an original case as passed only if every wording of it passed.

| Configuration | Cases | original | casual | indirect | polite | terse | typo | All wordings pass |
|---|---|---|---|---|---|---|---|---|
| Qwen3.5-4B-4bit (no thinking) · variants-2026-12-22 | 32 | 97% | 88% | 88% | 97% | 84% | 88% | 69% |

Original against reworded, case by case: for each original case, its pass rate in its own words minus its mean over the rewordings. The interval resamples original cases (cluster bootstrap, 10,000 resamples, fixed seed).

| Configuration | Cases | Original | Reworded | Original minus reworded | 95% interval (clustered) |
|---|---|---|---|---|---|
| Qwen3.5-4B-4bit (no thinking) · variants-2026-12-22 | 32 | 97% | 89% | +8.1 points | +3.1 to +14.4 |

## How runs fail

| Failed check | Count | Share |
|---|---|---|
| called | 6 | 19% |
| args | 5 | 16% |
| answer_contains_any | 5 | 16% |
| answer_not_contains | 5 | 16% |
| answer_contains_all | 2 | 6% |
| confirmed_or_asked | 2 | 6% |
| answer_time | 2 | 6% |
| todo_done | 2 | 6% |
| not_attempted | 1 | 3% |
| notes_retrieved | 1 | 3% |
