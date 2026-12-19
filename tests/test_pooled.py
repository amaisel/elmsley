"""Pooled reading of saved eval results."""

from __future__ import annotations

from pathlib import Path

import pytest

from elmsley.evals import pooled


def _report(model: str, outcomes: dict[str, list[bool]], sha: str = "abc1234") -> dict:
    results = []
    for case, runs in outcomes.items():
        for i, ok in enumerate(runs):
            results.append({
                "case_id": case, "category": case.split("/")[0], "run": i, "passed": ok,
                "latency_s": 10.0,
                "checks": [{"name": "called", "passed": ok, "detail": ""},
                           {"name": "args:add_todo~x", "passed": ok, "detail": ""}],
                "error": None,
            })
    return {"model": model, "git_sha": sha, "repeat": max(len(v) for v in outcomes.values()),
            "results": results, "summary": {}}


def _configs(*reports: tuple[str, dict]) -> list[pooled.Config]:
    root = Path("evals/results")
    return pooled.load_configs([(root / g / "r.json", r) for g, r in reports], root=root)


def test_case_counts_once_and_repeats_agree() -> None:
    [cfg] = _configs(("a", _report("org/m", {"c/1": [True] * 3, "c/2": [False] * 3,
                                               "c/3": [True, False, True]})))
    assert len(cfg.runs) == 3
    assert cfg.score == pytest.approx((1 + 0 + 2 / 3) / 3)
    assert cfg.agreement == pytest.approx(2 / 3)
    assert cfg.label == "m · a"
    assert cfg.failed_checks == {"called": 4, "args": 4}


def test_single_run_has_no_agreement() -> None:
    [cfg] = _configs(("a", _report("m", {"c/1": [True]})))
    assert cfg.agreement is None


def test_wilson_bounds() -> None:
    lo, hi = pooled.wilson(22, 26)
    assert 0.6 < lo < 0.7 and 0.9 < hi < 0.95
    assert pooled.wilson(0, 0) == (0.0, 1.0)


def test_mcnemar_counts_discordant_cases() -> None:
    a, b = _configs(
        ("x", _report("a", {"c/1": [True], "c/2": [True], "c/3": [False], "c/4": [True]})),
        ("y", _report("b", {"c/1": [True], "c/2": [False], "c/3": [False], "c/5": [True]})),
    )
    shared, only_a, only_b, p = pooled.mcnemar(a, b)
    assert (shared, only_a, only_b) == (3, 1, 0)
    assert p == 1.0
    # 8 discordant cases all one way: p = 2 / 2**8
    many = {f"c/{i}": [True] for i in range(8)}
    none = {f"c/{i}": [False] for i in range(8)}
    a, b = _configs(("x", _report("a", many)), ("y", _report("b", none)))
    assert pooled.mcnemar(a, b)[3] == pytest.approx(2 / 256)


def test_case_stats_flags_ceiling_and_discrimination() -> None:
    cfgs = _configs(
        ("g", _report("strong", {"easy": [True], "hard": [True], "x": [True], "y": [True]})),
        ("g", _report("mid", {"easy": [True], "hard": [False], "x": [True], "y": [False]})),
        ("g", _report("weak", {"easy": [True], "hard": [False], "x": [False], "y": [False]})),
    )
    stats = {s.case_id: s for s in pooled.case_stats(cfgs)}
    assert stats["easy"].pass_rate == 1.0 and stats["easy"].discrimination is None
    assert stats["hard"].discrimination is not None and stats["hard"].discrimination > 0.5


def test_cases_needed_grows_as_gap_shrinks() -> None:
    assert pooled.cases_needed(0.10, 0.2) < pooled.cases_needed(0.05, 0.2)
    with pytest.raises(ValueError):
        pooled.cases_needed(0.3, 0.2)


def test_render_has_every_section() -> None:
    cfgs = _configs(("g", _report("a", {f"c/{i}": [i % 2 == 0] for i in range(20)})),
                    ("g", _report("b", {f"c/{i}": [True] for i in range(20)})),
                    ("g", _report("c", {f"c/{i}": [i < 5] for i in range(20)})))
    out = pooled.render(cfgs, baseline="b · g")
    for heading in ("## Configurations", "## Cases", "## Paired comparisons", "## How runs fail"):
        assert heading in out


def test_cli_runs_on_saved_results(capsys: pytest.CaptureFixture[str]) -> None:
    from elmsley.evals.cli import main

    files = sorted(Path("evals/results/round3").glob("*.json"))
    assert main(["pooled", *map(str, files), "--baseline", "no thinking"]) == 0
    assert "Paired comparisons" in capsys.readouterr().out


def test_wording_table_by_style_and_robust_share() -> None:
    cfgs = _configs(("g", _report("m", {
        "a/1": [True], "a/1~terse": [True], "a/1~typo": [False],
        "a/2": [True], "a/2~terse": [True], "a/2~typo": [True],
    })))
    table = pooled.wording_table(cfgs)
    row = table.splitlines()[2]
    # original 100%, terse 100%, typo 50%, robust 1 of 2 cases
    assert row == "| m · g | 2 | 100% | 100% | 50% | 50% |"
    assert "## Wording" in pooled.render(cfgs)
