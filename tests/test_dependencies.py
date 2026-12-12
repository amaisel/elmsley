"""Dependency choices that matter for licensing and install size."""

import sys
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

PYPROJECT = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())


def _names(reqs: list[str]) -> set[str]:
    return {r.split(">")[0].split("=")[0].split("[")[0].strip().lower() for r in reqs}


def test_no_agpl_pdf_library() -> None:
    every = list(PYPROJECT["project"]["dependencies"])
    for extra in PYPROJECT["project"]["optional-dependencies"].values():
        every += extra
    assert "pymupdf" not in _names(every)


def test_mlx_vlm_is_only_needed_for_gemma() -> None:
    assert "mlx-vlm" not in _names(PYPROJECT["project"]["dependencies"])
    assert "mlx-vlm" in _names(PYPROJECT["project"]["optional-dependencies"]["gemma"])


def test_loading_gemma_without_the_extra_says_how_to_install_it() -> None:
    from elmsley import model

    with patch.dict(sys.modules, {"mlx_vlm": None}):
        with pytest.raises(ImportError, match="--extra gemma"):
            model._load_model("mlx-community/gemma-4-e4b-it-4bit")
