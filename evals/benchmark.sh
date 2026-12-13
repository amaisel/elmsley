#!/usr/bin/env bash
# Run from the repo root. Use a fresh output directory for each comparison.
set -euo pipefail
export TZ=UTC
mkdir -p evals/results
out=$(mktemp -d evals/results/benchmark.XXXXXXXX)
echo "Writing reports to $out"
grades=0

run_variant() {
    local route=$1 cache=$2 status=0
    local dest="$out/$route-$cache"
    uv run --locked elms eval --model mlx-community/Qwen3.5-4B-4bit --no-thinking \
        --fixture-date 2026-12-11 --repeat 3 --tool-routing "$route" \
        "--$cache" --out "$dest" || status=$?
    # argparse also exits 2, but only a completed eval writes a report.
    if (( status == 2 )) && compgen -G "$dest/*.json" > /dev/null; then
        grades=2
    elif (( status != 0 )); then
        exit "$status"
    fi
}

run_variant all no-prompt-cache
run_variant rules prompt-cache
run_variant rules no-prompt-cache
run_variant all prompt-cache
uv run --locked elms eval report "$out"/*/*.json --cases
exit "$grades"
