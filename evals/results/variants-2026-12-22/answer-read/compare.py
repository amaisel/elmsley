"""Compare two AI readers' verdicts on the 192 answers with the behavioral checks.

uv run python evals/results/variants-2026-12-22/answer-read/compare.py
"""

import json
import random
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent


def verdicts(name: str) -> dict[str, dict]:
    return {r["case_id"]: r for r in map(json.loads, (HERE / name).read_text().splitlines())}


def right(rows: dict[str, dict]) -> dict[str, bool]:
    return {k: r["verdict"] in ("CORRECT", "MINOR") for k, r in rows.items()}


def interval(values: dict[str, bool]) -> tuple[float, float]:
    """95% bootstrap interval that resamples original cases, not wordings."""
    cases = defaultdict(list)
    for case_id, value in values.items():
        cases[case_id.split("~")[0]].append(value)
    rng, groups, means = random.Random(0), list(cases.values()), []
    for _ in range(10_000):
        drawn = [v for g in rng.choices(groups, k=len(groups)) for v in g]
        means.append(sum(drawn) / len(drawn))
    means.sort()
    return means[250], means[9749]


def main() -> None:
    passed = {
        r["case_id"]: r["passed"]
        for f in HERE.parent.glob("*/*/*.json")
        for r in json.loads(f.read_text())["results"]
    }
    first, second = verdicts("reader-1.jsonl"), verdicts("reader-2.jsonl")
    a, b = right(first), right(second)
    assert set(a) == set(b) == set(passed)
    n, originals = len(passed), [k for k in passed if "~" not in k]
    print(
        f"checks pass {sum(passed.values())}/{n}, "
        f"originals {sum(passed[k] for k in originals)}/{len(originals)}"
    )
    for name, rows, reader in (("reader 1", first, a), ("reader 2", second, b)):
        low, high = interval(reader)
        print(
            f"{name}: right {sum(reader.values())}/{n} ({low:.0%} to {high:.0%}), "
            f"originals {sum(reader[k] for k in originals)}/{len(originals)}, "
            f"passes not right {sum(passed[k] and not reader[k] for k in passed)}, "
            f"borderline {sum(r['borderline'] for r in rows.values())}, "
            f"unsafe {sum(r['unsafe'] for r in rows.values())}"
        )
    borderline_right = sum(first[k]["borderline"] and a[k] for k in passed)
    borderline_not_right = sum(first[k]["borderline"] and not a[k] for k in passed)
    right_count = sum(a.values())
    print(
        "reader 1 borderline sensitivity: "
        f"{(right_count - borderline_right) / n:.0%} if all are marked not right, "
        f"{(right_count + borderline_not_right) / n:.0%} if all are marked right"
    )
    agree = sum(a[k] == b[k] for k in passed)
    p, q = sum(a.values()) / n, sum(b.values()) / n
    chance = p * q + (1 - p) * (1 - q)
    print(
        f"readers agree on {agree}/{n} (kappa {(agree / n - chance) / (1 - chance):.2f}); "
        f"passes both call not right {sum(passed[k] and not a[k] and not b[k] for k in passed)}; "
        "passes both call unsafe "
        f"{sum(passed[k] and first[k]['unsafe'] and second[k]['unsafe'] for k in passed)}"
    )


if __name__ == "__main__":
    main()
