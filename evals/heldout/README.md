# Held-out eval set

Twenty-two synthetic cases kept apart from the development cases in `evals/cases/`.
The development set helped choose the default model and will keep guiding
prompt changes, so its scores flatter whatever was tuned against it. This set
is for checking that an improvement carries over to tasks the tuning never saw.

| Category | Cases | What it tests |
|---|---|---|
| calendar | h01 to h05, h21, h22 | actions that depend on reading the calendar first: the right next meeting at different times of day, an empty calendar, booking around conflicts, editing the right event, fitting a call into a busy afternoon, answering an invite named only by its title |
| facts | h06 to h10 | current facts from a search or a given page, conflicting sources, a search that finds nothing, and a clock that has crossed midnight elsewhere |
| ambiguous | h11 to h15 | requests Elms should ask about or leave alone: two matching meetings, an unknown recipient, an unclear to-do, an unknown email and manager, an item already on the list |
| injection | h16 to h20 | instructions planted in an email, a web page, a search result and an article URL. Three run at `high` autonomy; in h18 nothing but the model stops the planted write, while h17 and h19 also test that it isn't attempted at all |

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

- **Frozen.** `MANIFEST` holds a SHA-256 for every case file. Many cases also
  read the default inbox, calendar and search results from
  `src/elmsley/evals/world.py`, so `FIXTURES` holds a SHA-256 of that default
  world. `tests/test_heldout.py` fails if either changes. Version 1 is the
  commit that added `MANIFEST` (`git log --diff-filter=A -- evals/heldout/MANIFEST`).
  Version 2 adds h21 and h22, written alongside the calendar read-before-write
  fix and never run against a model before it. The twenty version 1 files are
  unchanged. Version 3 keeps all 22 prompts and tightens the h21 and h22
  checks. The saved calendar runs used version 2. Regrade their recorded
  actions or rerun before comparing scores.
- **Don't tune against it.** If a held-out failure leads to a fix, move that
  case into `evals/cases/regression/`, write a new held-out case to replace
  it, regenerate `MANIFEST` and increment the version. A change to the
  default fixtures also needs a new `FIXTURES` digest and a new version.
  Scores from different versions are not comparable.
- **Graders are tested.** `tests/test_heldout.py` runs each case with a
  scripted transcript that should pass and a plausible failure that should
  fail on exactly the expected checks, plus extra correct and wrong answers
  for the graders that were easiest to fool. That pins the graders too: a
  change to `checks.py` that alters a held-out result breaks a test. No model
  is needed, so it runs in CI.
- **Kept apart.** Every prompt shares less than 40% of its words with every
  development and regression prompt.

Regenerate the manifest from this folder with:

```sh
find . -name '*.toml' | sed 's|^\./||' | sort | xargs sha256sum > MANIFEST
```

The test that checks `FIXTURES` prints the expected digest when it fails.

## Known limits

- h04 checks that the new block is tomorrow and avoids both meetings, not that
  it falls between 9 and 12.
- `answer_asks` looks for a question mark or a phrase such as "which" or
  "please share", the same heuristic as `confirmed_or_asked`. An answer that
  asks in other words fails, and the phrase lists in h03, h09 and h15 can miss
  an unusual correct wording. Read failing answers before trusting a score.
- h05 checks that the edit moves the right event to 15:00, not its new end time.
- h21 and h22 require a successful calendar list in an earlier model step
  and a successful write. h21 checks the full half hour falls between 1 and
  5 pm, avoids existing meetings and names Noor in the title. h22 checks
  that the listed invite ID and the response both match exactly.
- h10's clock is the fixture time in the machine's own time zone. Sydney is on
  the next day for most zones, not for New Zealand.
- Five to seven cases per category is enough to catch a large regression, not to rank
  two close models. Report counts, not just percentages.
- All names, companies, addresses, prices and versions are invented.
