# Run Elms on the Azure development VM

Open Codex on `agent-vm` from the phone. Work in a task worktree based on `origin/main`.
The Linux suite uses stubbed inference. Use the Mac for MLX performance and Apple Keychain checks.

## Run the Linux suite

From the worktree, install the locked dependencies and run the checks.

```sh
uv sync --locked --extra dev --extra web --extra files --extra e2e
uv run --no-sync ruff check src tests
uv run --no-sync pytest -q --browser-channel chrome
```

On `agent-vm` (Ubuntu 26.04), `--browser-channel chrome` selects the installed Google
Chrome because Playwright 1.58 cannot install its Chromium build on that OS.
The test harness needs to listen on and connect to loopback. In a Codex sandbox
that blocks loopback, run pytest with network access approved.

## Run the synthetic cases on a CPU worker

Use a temporary Linux VM with 32 GB RAM in a dedicated Azure resource group.
The trial used a Standard_B8ms in East US, on the development VM's subnet. Allow
SSH from only the development VM's private IP. The worker needs outbound HTTPS
to install Ollama and download the model. Keep Ollama listening on worker
loopback and set an Azure auto-shutdown time before starting the eval.
Install Ollama on the worker and check `ollama list`. If `ollama.service` logs
`panic: $HOME is not defined`, set `Environment=HOME=/usr/share/ollama` in a
systemd service override (use the Ollama account's home from `getent passwd
ollama`) and restart the service. [Ollama Linux installation](https://ollama.com/download/linux)

Run on the worker.

```sh
ollama pull qwen3.5:4b
printf 'FROM qwen3.5:4b\nPARAMETER num_ctx 16384\n' > /tmp/ElmsModelfile
ollama create elms-qwen-fixtures -f /tmp/ElmsModelfile
ollama --version
ollama list
ollama show elms-qwen-fixtures
```

From the development VM, run the worker launcher with Python 3.11 or newer
and `llm` 0.37.1 or compatible. Use the worker's private SSH address and verify
that SSH can connect without prompting before starting the launcher.

```sh
python3 evals/worker_fixtures.py --worker elms@PRIVATE_IP --fixture-date 2026-12-29
```

The launcher owns the SSH tunnel and a temporary `llm` profile. The smoke
profile runs five synthetic cases covering a reply proposal, a declined send,
a saved draft, a declined draft, and a dated weekly agenda. The launcher prints
a new directory under `.cache/elms-worker-evals/`. Its log, model settings,
fixture reports, and combined table stay there even if a fixture fails. The
launcher records the model digest, quantization and Ollama version. Record the
worker size alongside the report if you run without Azure cleanup configured.

For repeated comparisons, save the settings as a local profile such as
`.cache/qwen-worker.toml`. Copy the digest from the first run's `settings.json`
to pin later runs.

```toml
worker = "elms@10.0.0.4"
fixture_date = 2026-12-29
model = "elms-qwen-fixtures:latest"
profile = "expanded"
repeat = 2
reasoning_effort = "none"
max_tokens = 1024
# digest = "paste the exact digest from settings.json"
```

```sh
python3 evals/worker_fixtures.py --config .cache/qwen-worker.toml
```

Command-line options override the profile. Use `--local-port` if the default
21434 is in use, `--out` to choose a new results directory, and
`--timeout-seconds` to set the whole-suite limit. For automatic shutdown of a
disposable Azure worker, supply its full VM resource ID with
`--azure-resource-id` or `azure_resource_id` in the profile. The VM must carry
the tag `elms-eval-worker=true`. The launcher checks the exact ID, private IP and
VM instance before deallocating it, then confirms `PowerState/deallocated`.
The resource group remains available for the manual cleanup below. Use a
dedicated worker for each run with automatic deallocation.

The expanded profile runs the development email, calendar and regression
categories plus the VM cases. The reply and direct-send checks require actual
confirmation prompts. The dated agenda fixture checks event dates, weekdays
and times. The saved draft fixture requires one draft and zero sends, replies
or forwards. Read `confirmations` and `executed` in the JSON report when
investigating a failure. The [December 29 trial](results/vm/README.md) used the
earlier checks.

The eval runner labels the `llm:` route `cloud`. Here it reaches Ollama on the
CPU worker over SSH.

## Compare Azure models and reasoning levels

Run the paired benchmark from this worktree on `agent-vm`. This uses the
existing Azure model access and synthetic fixtures. It needs no CPU worker.

```sh
uv run --no-sync python evals/agent_benchmark.py \
  --out .cache/elms-agent-benchmark/pilot
```

The default runs each of eight tasks once on Luna and Terra at low and high
reasoning. It rotates the order of configurations across cases. Use repeated
`--cell` or `--case` flags to select a smaller comparison, and `--repeat` to
measure variation. For comparisons, hold the fixture date, tool routing, case
set, request timeout and output token limit constant.

Use the frozen held-out subset to compare the same four cases across repeated
runs. The cases cover a calendar-dependent to-do, a declined reschedule, an
unknown email recipient, and an existing to-do.

```sh
uv run --no-sync python evals/agent_benchmark.py --suite heldout \
  --cell terra:low --cell luna:low --repeat 2 \
  --out .cache/elms-agent-benchmark/heldout
```

The reschedule follow-up fixtures cover a move after approval, two meetings
with the same name, and a missing email address. Select them explicitly to
run the targeted checks on both models.

```sh
uv run --no-sync python evals/agent_benchmark.py \
  --cell terra:low --cell luna:low --repeat 2 \
  --case approved-reschedule --case ambiguous-reschedule --case recipient-grounding \
  --out .cache/elms-agent-benchmark/reschedule-followup
```

Each case saves the Elms report and provider token counts, when available.
Compare the behavioral checks and final answers alongside end-to-end latency,
tool calls and backend errors. The cost column applies uncached list prices to
provider-reported token counts. It excludes unreported usage and discounts, so
use it as an estimate. The `llm` subprocesses run with logging disabled and
reasoning text suppressed. The benchmark writes results only to its new output
directory. The [first benchmark](results/vm/agent-benchmark-20261229/README.md)
covers Luna, Terra and Sol across three reasoning levels.

## Replay the reschedule comparison on Apple Silicon

Run `uv sync --locked` from the study worktree on the Mac. Record the commit,
Mac model, memory, power mode and Qwen snapshot. Use `--local-max-tokens 1024`
to match the Azure output limit. The eval saves the effective limit in JSON.
The MLX eval runner has no per-call timeout, while the Azure run had a
45-second limit.

```bash
mkdir -p .cache/elms-mlx-evals
mlx_results=$(mktemp -d .cache/elms-mlx-evals/reschedule.XXXXXX)
mlx_eval=(uv run --no-sync elms eval --model mlx-community/Qwen3.5-4B-4bit
    --local-max-tokens 1024 --no-thinking --no-prompt-cache --tool-routing rules --no-trace
    --fixture-date 2026-12-29 --repeat 2)

TZ=UTC "${mlx_eval[@]}" --cases-dir evals/heldout --out "$mlx_results/previous" \
    --case calendar/h01_next_meeting_reminder --case calendar/h05_push_back_declined \
    --case ambiguous/h12_unknown_recipient --case ambiguous/h15_already_on_list

TZ=UTC "${mlx_eval[@]}" --cases-dir evals/vm-cases --out "$mlx_results/followup" \
    --case calendar/reschedule_approved --case calendar/reschedule_ambiguous \
    --case email/unknown_recipient

uv run --no-sync elms eval report "$mlx_results"/{previous,followup}/*.json --cases
```

For the [pending replay after the push-back fix](results/reschedule-followup-mlx-20261229/README.md#original-push-back-wording),
run the setup and the follow-up command only, then report on
`"$mlx_results"/followup/*.json`. Keep the original fixture wording and use
the recorded Qwen snapshot. Report the six attempts and any backend errors
alongside the held-out replay from the same runtime revision.

Exit code 2 means a fixture failed and the JSON report was saved. Use all
14 attempts for the pass count and report backend errors separately. For
latency, report the first task in each process separately because it includes
the MLX model load. Report the median for the remaining completed tasks and
record the peak memory from each report. Local MLX has no per-call API
charge. The comparison measures each model on its own hardware and backend.

## Stop the worker

For runs without automatic deallocation, deallocate the worker as soon as the
report is saved. Use the same commands if the launcher reports a cleanup
failure. Set `worker_group` and `worker_name` to the trial resource names.

```sh
az vm deallocate -g "$worker_group" -n "$worker_name"
az vm get-instance-view -g "$worker_group" -n "$worker_name" \
  --query "instanceView.statuses[?starts_with(code, 'PowerState/')].code" -o tsv
```

Confirm `PowerState/deallocated`. For a disposable trial, delete its dedicated
resource group after verifying it contains only the trial resources. This also
removes the disk and public IP, which can incur charges after VM deallocation.
