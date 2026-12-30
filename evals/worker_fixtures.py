#!/usr/bin/env python3
"""Run synthetic Elms fixtures on a preconfigured Ollama worker."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from types import FrameType
from typing import Any, TextIO
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent.parent
ALIAS = "elms-fixture-worker"
TAG = "elms-eval-worker"
PROFILES = ("smoke", "expanded")
REASONING = ("none", "low", "medium", "high")
AZURE_ID = re.compile(
    r"/subscriptions/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
    r"/resourceGroups/[a-z0-9_.()\-]+/providers/Microsoft\.Compute"
    r"/virtualMachines/[a-z0-9_.\-]+", re.IGNORECASE,
)


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    preliminary = argparse.ArgumentParser(add_help=False)
    preliminary.add_argument("--config", type=Path, help="Read defaults from a flat TOML file.")
    initial, _ = preliminary.parse_known_args(argv)
    parser = argparse.ArgumentParser(description=__doc__, parents=[preliminary])
    parser.add_argument("--worker", help="SSH destination, as user@host.")
    parser.add_argument(
        "--fixture-date", type=date.fromisoformat, help="Synthetic date, YYYY-MM-DD."
    )
    parser.add_argument("--profile", choices=PROFILES, default="smoke")
    parser.add_argument("--repeat", type=positive, default=1)
    parser.add_argument("--model", default="elms-qwen-fixtures:latest", help="Worker's Ollama tag.")
    parser.add_argument("--digest", help="Expected Ollama model digest. A mismatch stops the run.")
    parser.add_argument("--reasoning-effort", choices=REASONING, default="none")
    parser.add_argument("--max-tokens", type=positive, default=1024)
    parser.add_argument("--local-port", type=positive, default=21434)
    parser.add_argument("--timeout-seconds", type=positive, default=5400, help="Whole-suite limit.")
    parser.add_argument("--out", type=Path, help="New result directory, relative to the caller.")
    parser.add_argument(
        "--azure-resource-id",
        help=f"Deallocate this exact disposable VM after the run. Requires tag {TAG}=true.",
    )
    if initial.config is not None:
        try:
            with initial.config.open("rb") as file:
                config = tomllib.load(file)
            allowed = {
                "worker", "fixture_date", "profile", "repeat", "model", "digest",
                "reasoning_effort", "max_tokens", "local_port", "timeout_seconds",
                "out", "azure_resource_id",
            }
            if unknown := config.keys() - allowed:
                parser.error(f"unknown config keys: {', '.join(sorted(unknown))}")
            for name, value in config.items():
                if type(value) not in (str, int, date):
                    parser.error(f"invalid config value for {name}")
            parser.set_defaults(**{name: str(value) for name, value in config.items()})
        except (OSError, tomllib.TOMLDecodeError) as exc:
            parser.error(f"cannot read config: {exc}")

    args = parser.parse_args(argv)
    if not args.worker or not re.fullmatch(
        r"[a-zA-Z_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", args.worker
    ):
        parser.error("supply --worker as user@host")
    if args.fixture_date is None:
        parser.error("supply --fixture-date as YYYY-MM-DD")
    if args.profile not in PROFILES or args.reasoning_effort not in REASONING:
        parser.error("invalid profile or reasoning_effort")
    if not args.model.strip() or args.local_port > 65535:
        parser.error("supply a model tag and a local port between 1 and 65535")
    if args.azure_resource_id and not AZURE_ID.fullmatch(args.azure_resource_id):
        parser.error("supply a full Azure VM resource ID")
    return args


def az_json(*args: str) -> Any:
    result = subprocess.run(
        ["az", *args, "--output", "json", "--only-show-errors"], check=True,
        capture_output=True, text=True, timeout=90,
    )
    return json.loads(result.stdout)


def verify_vm(resource_id: str, worker: str) -> tuple[str, str | None]:
    host = worker.rsplit("@", 1)[1]
    try:
        address = ipaddress.IPv4Address(host)
        if not address.is_private:
            raise ValueError(host)
    except ValueError as exc:
        raise ValueError("Azure cleanup requires the worker's exact private IPv4 address") from exc

    vm = az_json("vm", "show", "--show-details", "--ids", resource_id)
    private_ips = {item.strip() for item in (vm.get("privateIps") or "").split(",")}
    if (
        vm.get("id", "").casefold() != resource_id.casefold()
        or (vm.get("tags") or {}).get(TAG) != "true"
        or host not in private_ips
        or not isinstance(vm.get("vmId"), str)
        or not vm["vmId"]
    ):
        raise ValueError(f"Azure VM does not match the worker IP, resource ID and {TAG}=true tag")
    return vm["vmId"], (vm.get("hardwareProfile") or {}).get("vmSize")


def deallocate(resource_id: str, worker: str, expected_vm_id: str, log: TextIO) -> None:
    vm_id, _ = verify_vm(resource_id, worker)
    if vm_id != expected_vm_id:
        raise ValueError("the Azure VM instance changed during the run")
    subprocess.run(
        ["az", "vm", "deallocate", "--ids", resource_id, "--only-show-errors"],
        check=True, stdout=log, stderr=subprocess.STDOUT, timeout=300,
    )
    statuses = az_json("vm", "get-instance-view", "--ids", resource_id).get("instanceView", {})
    if not any(status.get("code") == "PowerState/deallocated"
               for status in statuses.get("statuses", [])):
        raise RuntimeError("Azure did not report PowerState/deallocated")
    print("Azure worker: PowerState/deallocated", file=log, flush=True)


def tunnel_command(worker: str, socket: Path, port: int) -> list[str]:
    return [
        "ssh", "-fNT", "-M", "-S", str(socket), "-o", "ControlPersist=no",
        "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=15",
        "-L", f"127.0.0.1:{port}:127.0.0.1:11434", worker,
    ]


def read_ollama(port: int, endpoint: str) -> Any:
    opener = build_opener(ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}{endpoint}", timeout=10) as response:
        return json.load(response)


def record_run(args: argparse.Namespace, out: Path, vm_size: str | None) -> None:
    installed = read_ollama(args.local_port, "/api/tags")["models"]
    model = next((item for item in installed if item.get("name") == args.model), None)
    if model is None or not model.get("digest"):
        raise ValueError(f"worker does not advertise a digest for {args.model}")
    if args.digest and model["digest"] != args.digest:
        raise ValueError(f"{args.model} digest is {model['digest']}, expected {args.digest}")
    record = {
        "fixture_date": args.fixture_date.isoformat(),
        "profile": args.profile,
        "repeat": args.repeat,
        "reasoning_effort": args.reasoning_effort,
        "max_tokens": args.max_tokens,
        "timeout_seconds": args.timeout_seconds,
        "timezone": "UTC",
        "ollama_version": read_ollama(args.local_port, "/api/version")["version"],
        "model": args.model,
        "digest": model["digest"],
        "quantization": (model.get("details") or {}).get("quantization_level"),
    }
    if vm_size is not None:
        record["vm_size"] = vm_size
    (out / "settings.json").write_text(json.dumps(record, indent=2) + "\n")


def run_suite(args: argparse.Namespace, out: Path, profile: Path, log: TextIO) -> int:
    # JSON is valid YAML. Serialize the tag instead of interpolating it into a YAML template.
    (profile / "extra-openai-models.yaml").write_text(json.dumps([{
        "model_id": ALIAS,
        "model_name": args.model,
        "api_base": f"http://127.0.0.1:{args.local_port}/v1",
        "reasoning": True,
    }]))
    env = dict(os.environ, LLM_USER_PATH=str(profile), TZ="UTC")
    for variable in ("NO_PROXY", "no_proxy"):
        env[variable] = ",".join(filter(None, [env.get(variable), "127.0.0.1"]))
    for name, value in (
        ("reasoning_effort", args.reasoning_effort), ("max_tokens", str(args.max_tokens)),
    ):
        subprocess.run(
            ["llm", "models", "options", "set", ALIAS, name, value], env=env,
            check=True, stdout=log, stderr=subprocess.STDOUT, timeout=30,
        )
    command = [
        "bash", str(ROOT / "evals/linux-fixtures.sh"), ALIAS, args.fixture_date.isoformat(),
        args.profile, str(args.repeat), str(out / "fixtures"),
    ]
    with subprocess.Popen(
        command, env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
    ) as process:
        try:
            return process.wait(timeout=args.timeout_seconds)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            raise


def interrupt(_signum: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.out is None:
            parent = ROOT / ".cache/elms-worker-evals"
            parent.mkdir(parents=True, exist_ok=True)
            out = Path(tempfile.mkdtemp(prefix=f"{args.profile}.", dir=parent))
        else:
            out = args.out.resolve()
            out.mkdir(parents=True)
    except OSError as exc:
        print(f"Could not create a new result directory: {exc}", file=sys.stderr)
        return 1

    print(f"Results: {out}", flush=True)
    with (
        tempfile.TemporaryDirectory(prefix="elms-worker-") as temp,
        (out / "run.log").open("w") as log,
    ):
        profile = Path(temp)
        socket = profile / "ssh"
        vm_id = None
        vm_size = None
        status = 1
        try:
            if args.azure_resource_id:
                vm_id, vm_size = verify_vm(args.azure_resource_id, args.worker)
            subprocess.run(
                tunnel_command(args.worker, socket, args.local_port), check=True,
                stdout=log, stderr=subprocess.STDOUT, timeout=30,
            )
            record_run(args, out, vm_size)
            status = run_suite(args, out, profile, log)
        except KeyboardInterrupt:
            status = 130
            print("Interrupted", file=log, flush=True)
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"Run failed: {exc}", file=log, flush=True)
        finally:
            try:
                if socket.exists():
                    subprocess.run(
                        ["ssh", "-S", str(socket), "-O", "exit", args.worker], check=True,
                        stdout=log, stderr=subprocess.STDOUT, timeout=15,
                    )
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"SSH cleanup failed: {exc}", file=log, flush=True)
                status = status or 1
            finally:
                if vm_id is not None:
                    try:
                        deallocate(args.azure_resource_id, args.worker, vm_id, log)
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                        print(f"Azure cleanup failed: {exc}", file=log, flush=True)
                        status = status or 1
    if status:
        print(f"Worker eval or cleanup failed. See {out / 'run.log'}", file=sys.stderr)
    return status


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    sys.exit(main())
