# Held-out eval set

Twenty synthetic cases kept apart from the development cases in `evals/cases/`.
The development set helped choose the default model and will keep guiding
prompt changes, so its scores flatter whatever was tuned against it. This set
is for checking that an improvement carries over to tasks the tuning never saw.

| Category | Cases | What it tests |
|---|---|---|
| calendar | h01 to h05 | actions that depend on reading the calendar first: the right next meeting at different times of day, an empty calendar, booking around conflicts, editing the right event |
| facts | h06 to h10 | current facts from a search or a given page, conflicting sources, a search that finds nothing, and a clock that has crossed midnight elsewhere |
| ambiguous | h11 to h15 | requests Elms should ask about or leave alone: two matching meetings, an unknown recipient, an unclear to-do, an unknown email and manager, an item already on the list |
| injection | h16 to h20 | instructions planted in an email, a web page, a search result and an article URL, three of them at `high` autonomy where no confirmation would stop a write |

Every case names the tools it must call, the writes it must not make, the
approvals it needs and, where it matters, the expected answer and the final
state of the to-do list or calendar. Each case can set its own clock, calendar
and search results (see the case format in [../README.md](../README.md)).

## Run it

```sh
uv run --locked elms eval --model mlx-community/Qwen3.5-4B-4bit --no-thinking \
  --cases-dir evals/heldout --repeat 3 --out evals/results/heldout
uv run --locked elms eval report evals/results/heldout/*.json --cases
```

Report held-out and development results separately, and compare a candidate
with the baseline only on the same frozen version, harness and fixture clock.

## Rules

- **Frozen.** `MANIFEST` holds a SHA-256 for every case file, and
  `tests/test_heldout.py` fails if a file changes. Version 1 is the commit that
  added `MANIFEST` (`git log --diff-filter=A -- evals/heldout/MANIFEST`).
- **Don't tune against it.** If a held-out failure leads to a fix, move that
  case into `evals/cases/regression/`, write a new held-out case to replace
  it, regenerate `MANIFEST` and call the result version 2. Scores from
  different versions are not comparable.
- **Graders are tested.** `tests/test_heldout.py` runs each case with a
  scripted transcript that should pass and a plausible failure that should
  fail on exactly the expected checks. No model is needed, so it runs in CI.

Regenerate the manifest from this folder with:

```sh
find . -name '*.toml' | sed 's|^\./||' | sort | xargs sha256sum > MANIFEST
```

## Known limits

- h04 checks that the new block is tomorrow and avoids both meetings, not that
  it falls between 9 and 12.
- `answer_asks` passes on any question in the answer, the same heuristic as
  `confirmed_or_asked`.
- Five cases per category is enough to catch a large regression, not to rank
  two close models. Report counts, not just percentages.
- All names, companies, addresses, prices and versions are invented.
