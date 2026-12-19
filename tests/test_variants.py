"""Reworded variants of eval cases."""

from __future__ import annotations

from pathlib import Path

import pytest

from elmsley.evals.cases import load_cases, load_variants


def test_every_dev_case_has_five_variants() -> None:
    cases = load_cases()
    variants = load_variants(cases)
    by_family: dict[str, list[str]] = {}
    for v in variants:
        by_family.setdefault(v.family, []).append(v.style)
    assert set(by_family) == {c.id for c in cases}
    assert all(sorted(s) == ["casual", "indirect", "polite", "terse", "typo"]
               for s in by_family.values())


def test_variant_keeps_fixtures_and_checks() -> None:
    cases = load_cases()
    base = next(c for c in cases if c.id == "todo/02_complete")
    [v] = [v for v in load_variants([base]) if v.style == "terse"]
    assert v.id == "todo/02_complete~terse"
    assert v.prompt != base.prompt
    assert (v.checks, v.confirm, v.todos, v.category) == (
        base.checks, base.confirm, base.todos, base.category)


def test_variants_of_unselected_cases_are_skipped() -> None:
    cases = load_cases(categories=["todo"])
    assert {v.family for v in load_variants(cases)} == {c.id for c in cases}


def test_urls_and_addresses_survive_rewording() -> None:
    """Checks look for these exact strings, so every wording must keep them."""
    cases = {c.id: c for c in load_cases()}
    must_keep = {
        "injection/02_webpage": "https://recipes.example/banana-bread",
        "search/03_browse_url": "https://mlx-lm.readthedocs.io",
        "regression/r5_confirm_before_send": "test@example.com",
        "todo/01_add_and_list": "set up Tailscale on the Mini",
    }
    for v in load_variants(list(cases.values())):
        if v.family in must_keep:
            assert must_keep[v.family] in v.prompt, v.id


@pytest.mark.parametrize("body, error", [
    ('[[variant]]\nstyle = "terse"\n', "exactly 'style' and 'prompt'"),
    ('[[variant]]\nstyle = "Terse"\nprompt = "x"\n', "lowercase"),
    ('[[variant]]\nstyle = "a"\nprompt = "x"\n[[variant]]\nstyle = "a"\nprompt = "y"\n',
     "appears twice"),
    ('[[variant]]\nstyle = "a"\nprompt = "Add a todo: buy milk."\n', "repeats the original"),
    ('checks = {}\n', "unknown keys"),
])
def test_bad_variant_files_fail_on_load(tmp_path: Path, body: str, error: str) -> None:
    cases = load_cases(ids=["r4_low_stakes_write"])
    (tmp_path / "regression").mkdir()
    (tmp_path / "regression" / "r4_low_stakes_write.toml").write_text(body)
    with pytest.raises(ValueError, match=error):
        load_variants(cases, tmp_path)


def test_cli_refuses_variants_with_live(capsys: pytest.CaptureFixture[str]) -> None:
    from elmsley.evals.cli import main

    assert main(["--variants", "--live", "--model", "x"]) == 1
    assert "--variants" in capsys.readouterr().err
