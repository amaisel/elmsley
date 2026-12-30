"""Exercise the worker launcher and shell runner with local fake executables."""

import json
import os
import sys
from pathlib import Path

import pytest

from evals import worker_fixtures

VM_ID = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/elms-test"
VM_ID += "/providers/Microsoft.Compute/virtualMachines/worker"
FAKE = """
import json
import os
import sys
import time
from pathlib import Path

program = Path(sys.argv[0]).name
args = sys.argv[1:]
root = Path(os.environ["ELMS_TEST_FAKE_DIR"])
mode = os.environ["ELMS_TEST_MODE"]
events = root / "commands.jsonl"
previous = events.read_text() if events.exists() else ""
with events.open("a") as file:
    file.write(json.dumps([program, *args]) + "\\n")

if program == "ssh":
    socket = Path(args[args.index("-S") + 1])
    if "-O" in args:
        assert socket.is_file()
        socket.unlink()
    else:
        assert "127.0.0.1:21434:127.0.0.1:11434" in args
        socket.touch()
elif program == "llm":
    profile = Path(os.environ["LLM_USER_PATH"])
    settings = json.loads((profile / "extra-openai-models.yaml").read_text())
    assert settings[0]["model_id"] == args[3] == "elms-fixture-worker"
    assert settings[0]["api_base"] == "http://127.0.0.1:21434/v1"
elif program == "uv":
    assert os.environ["TZ"] == "UTC"
    if args[4] == "report":
        print("fake combined table")
    else:
        assert args[args.index("--repeat") + 1] == "1"
        assert args[args.index("--fixture-date") + 1] == "2026-12-29"
        out = Path(args[args.index("--out") + 1])
        if mode == "timeout":
            time.sleep(30)
        (out / "fixture.json").write_text("{}")
        if mode == "fixture-failed" and out.name == "development":
            sys.exit(2)
elif program == "az":
    resource_id = args[args.index("--ids") + 1]
    assert resource_id == os.environ["ELMS_TEST_VM_ID"]
    if args[1] == "show":
        seen = '["az", "vm", "show"' in previous
        instance = "replaced" if mode == "vm-replaced" and seen else "id"
        print(json.dumps({
            "id": resource_id,
            "vmId": instance,
            "privateIps": "10.0.0.4",
            "tags": {} if mode == "untagged" else {"elms-eval-worker": "true"},
            "hardwareProfile": {"vmSize": "Standard_B8ms"},
        }))
    elif args[1] == "get-instance-view":
        print(json.dumps({"instanceView": {"statuses": [{"code": "PowerState/deallocated"}]}}))
    else:
        assert args[1] == "deallocate"
else:
    raise AssertionError(program)
"""


@pytest.fixture
def fake_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "bin"
    path.mkdir()
    program = path / "fake"
    program.write_text(f"#!{sys.executable}\n{FAKE}")
    program.chmod(0o755)
    for name in ("ssh", "llm", "uv", "az"):
        (path / name).symlink_to(program)
    monkeypatch.setenv("PATH", f"{path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ELMS_TEST_FAKE_DIR", str(tmp_path))
    monkeypatch.setenv("ELMS_TEST_VM_ID", VM_ID)
    monkeypatch.setenv("ELMS_TEST_MODE", "success")

    def ollama(port: int, endpoint: str) -> dict:
        assert port == 21434
        if endpoint == "/api/tags":
            return {"models": [{
                "name": "elms-qwen-fixtures:latest",
                "digest": "expected-sha",
                "details": {"quantization_level": "Q4_K_M"},
            }]}
        assert endpoint == "/api/version"
        return {"version": "0.13.0"}

    monkeypatch.setattr(worker_fixtures, "read_ollama", ollama)
    profile = tmp_path / "worker.toml"
    profile.write_text(
        'worker = "elms@10.0.0.4"\nfixture_date = 2026-12-29\nrepeat = 5\n'
        'digest = "expected-sha"\n'
    )
    return profile


def commands(path: Path) -> list[list[str]]:
    return [json.loads(line) for line in (path / "commands.jsonl").read_text().splitlines()]


@pytest.mark.parametrize(
    ("mode", "cleanup", "expected"),
    [("success", False, 0), ("fixture-failed", True, 2), ("vm-replaced", True, 1)],
)
def test_runs_and_keeps_reports(
    fake_worker: Path, monkeypatch: pytest.MonkeyPatch, mode: str, cleanup: bool, expected: int,
) -> None:
    root = fake_worker.parent
    monkeypatch.setenv("ELMS_TEST_MODE", mode)
    output = root / "result with spaces"
    args = ["--config", str(fake_worker), "--out", str(output), "--repeat", "1"]
    if cleanup:
        args += ["--azure-resource-id", VM_ID]
    assert worker_fixtures.main(args) == expected
    assert (output / "fixtures/development/fixture.json").is_file()
    assert (output / "fixtures/vm/fixture.json").is_file()
    assert "fake combined table" in (output / "fixtures/report.txt").read_text()
    settings = json.loads((output / "settings.json").read_text())
    assert settings["digest"] == "expected-sha"
    assert settings["repeat"] == 1

    ran = commands(root)
    tunnel, close = [item for item in ran if item[0] == "ssh"]
    assert "-O" in close
    assert not Path(tunnel[tunnel.index("-S") + 1]).exists()
    azure = [item[2] for item in ran if item[0] == "az"]
    if mode == "fixture-failed":
        assert azure == ["show", "show", "deallocate", "get-instance-view"]
        assert settings["vm_size"] == "Standard_B8ms"
        assert "PowerState/deallocated" in (output / "run.log").read_text()
    elif mode == "vm-replaced":
        assert azure == ["show", "show"]
        assert "instance changed" in (output / "run.log").read_text()
    else:
        assert not azure
        assert "vm_size" not in settings


@pytest.mark.parametrize("mode", ["untagged", "digest-mismatch", "timeout"])
def test_setup_and_timeout_diagnostics(
    fake_worker: Path, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    root = fake_worker.parent
    monkeypatch.setenv("ELMS_TEST_MODE", mode)
    output = root / "run"
    args = ["--config", str(fake_worker), "--out", str(output), "--repeat", "1",
            "--azure-resource-id", VM_ID]
    if mode == "digest-mismatch":
        args += ["--digest", "wrong-sha"]
    if mode == "timeout":
        args += ["--timeout-seconds", "1"]
    assert worker_fixtures.main(args) == 1
    diagnostics = (output / "run.log").read_text()
    ran = commands(root)
    if mode == "untagged":
        assert "elms-eval-worker=true" in diagnostics
        assert [entry[0] for entry in ran] == ["az"]
    else:
        expected = "expected wrong-sha" if mode == "digest-mismatch" else "timed out"
        assert expected in diagnostics
        assert "PowerState/deallocated" in diagnostics
        assert sum(entry[0] == "ssh" for entry in ran) == 2
        if mode == "digest-mismatch":
            assert not any(entry[0] == "uv" for entry in ran)
