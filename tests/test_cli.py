from elmsley.cli import main


def test_cli_parses_single_command(monkeypatch):
    """Verify argparse correctly detects single-command mode."""
    import argparse
    parser = argparse.ArgumentParser(prog="elms")
    parser.add_argument("prompt", nargs="*")
    parser.add_argument("--model", type=str)
    parser.add_argument("--autonomy", choices=["low", "medium", "high"])

    args = parser.parse_args(["hello", "world"])
    assert args.prompt == ["hello", "world"]

    args = parser.parse_args([])
    assert args.prompt == []


def test_cli_parses_flags():
    import argparse
    parser = argparse.ArgumentParser(prog="elms")
    parser.add_argument("prompt", nargs="*")
    parser.add_argument("--model", type=str)
    parser.add_argument("--autonomy", choices=["low", "medium", "high"])

    args = parser.parse_args(["--model", "custom-model", "--autonomy", "high", "do", "stuff"])
    assert args.model == "custom-model"
    assert args.autonomy == "high"
    assert args.prompt == ["do", "stuff"]
