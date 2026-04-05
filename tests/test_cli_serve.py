from pathlib import Path


def test_serve_subcommand_help():
    """Verify serve subcommand is wired up."""
    import subprocess
    import sys

    project_root = Path(__file__).parent.parent
    result = subprocess.run(
        [sys.executable, "-m", "elmsley", "serve", "--help"],
        capture_output=True,
        text=True,
        cwd=str(project_root),
    )
    assert result.returncode == 0
    assert "--port" in result.stdout
    assert "--host" in result.stdout
