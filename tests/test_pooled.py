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


def test_merge_joins_one_model_split_across_files() -> None:
    cfgs = _configs(
        ("run/a", _report("m", {"a/1": [True], "a/1~terse": [False]}, sha="1111111")),
        ("run/b", _report("m", {"b/1": [True], "b/1~terse": [True]}, sha="2222222")),
        ("run/b", _report("other", {"b/1": [False]})),
    )
    merged = {c.model: c for c in pooled.merge_configs(cfgs)}
    m = merged["m"]
    assert set(m.runs) == {"a/1", "a/1~terse", "b/1", "b/1~terse"}
    assert m.group == "run" and m.label == "m · run" and m.git_sha == "several"
    assert m.failed_checks == {"called": 1, "args": 1}
    assert set(merged) == {"m", "other"}


def test_merge_refuses_to_count_a_case_twice() -> None:
    cfgs = _configs(("a", _report("m", {"c/1": [True]})), ("b", _report("m", {"c/1": [False]})))
    with pytest.raises(ValueError, match="c/1"):
        pooled.merge_configs(cfgs)


def test_cluster_interval_resamples_whole_cases() -> None:
    # 10 cases, 6 wordings each: 8 always pass, 2 always fail. Counted as 60
    # independent ids the interval would be far narrower than over 10 cases.
    clusters = [[1.0] * 6] * 8 + [[0.0] * 6] * 2
    lo, hi = pooled.cluster_interval(clusters)
    naive_lo, naive_hi = pooled.wilson(48, 60)
    assert lo <= 0.8 <= hi
    assert hi - lo > naive_hi - naive_lo
    assert pooled.cluster_interval(clusters) == (lo, hi)  # fixed seed
    assert pooled.cluster_interval([[1.0, 1.0]] * 5) == pooled.wilson(5, 5)
    assert pooled.cluster_interval([]) == (0.0, 1.0)


def test_wording_effect_is_paired_by_case() -> None:
    cfgs = _configs(("g", _report("m", {
        "a/1": [True], "a/1~terse": [False], "a/1~typo": [True],
        "a/2": [True], "a/2~terse": [True], "a/2~typo": [True],
        "a/3": [False], "a/3~terse": [False], "a/3~typo": [False],
    })))
    row = pooled.wording_effect_table(cfgs).splitlines()[2]
    # d per case: 1 - 0.5, 1 - 1, 0 - 0 -> mean +16.7 points; reworded (50+100+0)/3
    assert row.startswith("| m · g | 3 | 67% | 50% | +16.7 points | ")
    lo, hi = (float(x.split()[0]) for x in row.split("|")[6].split(" to "))
    assert lo <= 16.7 <= hi
    assert "Original against reworded" in pooled.render(cfgs)


def test_wording_effect_shows_no_interval_without_spread() -> None:
    # Every case passes in every wording: d is 0 everywhere, and a Wilson
    # fallback meant for pass rates would wrongly rule out negative effects.
    cfgs = _configs(("g", _report("m", {
        "a/1": [True], "a/1~terse": [True], "a/2": [True], "a/2~terse": [True],
    })))
    row = pooled.wording_effect_table(cfgs).splitlines()[2]
    assert row == "| m · g | 2 | 100% | 100% | +0.0 points | – |"


def test_configs_table_clusters_variants_and_ignores_file_order() -> None:
    outcomes = {}
    for i in range(10):
        outcomes[f"a/{i}"] = [True]
        outcomes[f"a/{i}~terse"] = [i < 7]
        outcomes[f"a/{i}~typo"] = [i < 8]
    reordered = dict(reversed(list(outcomes.items())))
    row = pooled.configs_table(_configs(("g", _report("m", outcomes)))).splitlines()[2]
    assert "| 30 (10 cases) |" in row
    assert row == pooled.configs_table(_configs(("g", _report("m", reordered)))).splitlines()[2]
    # wider than a Wilson interval that treats the 30 ids as independent
    lo, hi = (int(x.rstrip("%")) for x in row.split("|")[6].strip().split("–"))
    naive_lo, naive_hi = pooled.wilson(25, 30)
    assert hi - lo > round(naive_hi * 100) - round(naive_lo * 100)


def test_merge_falls_back_to_several_without_a_shared_folder() -> None:
    cfgs = _configs(("x", _report("m", {"a/1": [True]})), ("y", _report("m", {"b/1": [True]})))
    [m] = pooled.merge_configs(cfgs)
    assert m.group == "several" and m.git_sha == "abc1234"


def test_render_skips_an_empty_cases_section() -> None:
    out = pooled.render(_configs(("g", _report("m", {"a/1": [True], "a/1~terse": [False]}))))
    assert "## Cases" not in out and "## Wording" in out


def test_cli_merge_pools_per_case_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from elmsley.evals.cli import main

    paths = []
    for name, outcomes in {"x": {"a/1": [True], "a/1~terse": [False]},
                           "y": {"b/1": [True], "b/1~terse": [True]}}.items():
        path = tmp_path / "run" / name / "r.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(_report("org/m", outcomes)))
        paths.append(str(path))
    assert main(["pooled", "--merge", "--root", str(tmp_path), *paths]) == 0
    out = capsys.readouterr().out
    assert "| m · run | abc1234 | 4 (2 cases) |" in out
    assert main(["pooled", "--merge", "--root", str(tmp_path), paths[0], paths[0]]) == 1
