# Were the 192 answers right?

Two AI reviewers (fresh Claude Opus sessions, not the model under test) each read all
192 saved answers against the fixtures, on December 23, 2026, using
[`rubric.md`](rubric.md). The rubric was written before any answer was read.
Neither reader was given pass flags. Reader 1 read the
answers grouped by case; reader 2's file was shuffled. **No person has checked these verdicts.**

| | Reader 1 | Reader 2 |
|---|---|---|
| Answer right (`CORRECT` or `MINOR`) | 137 of 192 (71%) | 134 of 192 (70%) |
| 95% interval, clustered by case | 61 to 81% | 58 to 80% |
| 32 original wordings | 23 | 23 |
| Behavioral passes that weren't right | 37 of 173 | 41 of 173 |

They agree on 185 of 192 (kappa 0.91). That shows the rubric is applied
consistently, not that it is right: both readers are the same kind of model and
could share blind spots. Reader 1 had been told the published totals and that some
passes were contested, but not which. The case files both used show the checks,
so some pass flags could be guessed.

Each reader marked close calls as borderline. Failing all of Reader 1's borderline passes
gives 66%, and forgiving its borderline failures gives 78%.

`python compare.py` prints these figures from `reader-1.jsonl` and `reader-2.jsonl`.
