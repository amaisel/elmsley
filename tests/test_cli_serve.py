def test_serve_subcommand_help():
    """Verify serve subcommand is wired up."""
    import subprocess
    import sys
    result = subprocess.run(
        [sys.executable, "-m", "elmsley", "serve", "--help"],
        capture_output=True,
        text=True,
        cwd="/Users/alexmaisel/git/elmsley/.worktrees/web-ui",
    )
    assert result.returncode == 0
    assert "--port" in result.stdout
    assert "--host" in result.stdout
