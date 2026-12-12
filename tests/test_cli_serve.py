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


def _served_app(host: str, monkeypatch):
    import uvicorn

    from elmsley import cli
    from elmsley.config import ElmsleyConfig

    captured: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: captured.update(app=app, **kw))
    cli._run_server(host, 8080, ElmsleyConfig())
    return captured["app"]


def test_loopback_server_rejects_foreign_host_header(monkeypatch):
    """A DNS-rebound page sends its own Host header; the local server must refuse it."""
    from fastapi.testclient import TestClient

    served = _served_app("127.0.0.1", monkeypatch)
    assert TestClient(served, base_url="http://evil.example").get("/").status_code == 400
    assert TestClient(served, base_url="http://127.0.0.1:8080").get("/").status_code == 200


def test_ipv6_loopback_server_accepts_bracketed_host(monkeypatch):
    from fastapi.testclient import TestClient

    served = _served_app("::1", monkeypatch)
    assert TestClient(served, base_url="http://[::1]:8080").get("/").status_code == 200
    assert TestClient(served, base_url="http://evil.example").get("/").status_code == 400


def test_non_loopback_server_warns_no_login(monkeypatch, capsys):
    _served_app("0.0.0.0", monkeypatch)
    assert "no login" in capsys.readouterr().out
