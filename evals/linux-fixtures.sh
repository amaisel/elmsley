#!/usr/bin/env bash
set -euo pipefail

if (( $# < 2 || $# > 5 )); then
    printf 'Usage: bash evals/linux-fixtures.sh LLM_ALIAS YYYY-MM-DD [smoke|expanded] [REPEAT] [OUT_DIR]\n' >&2
    exit 1
fi

model=$1
fixture_date=$2
profile=${3:-smoke}
repeat=${4:-1}
if [[ -z $model || ! $fixture_date =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ || ! $repeat =~ ^[1-9][0-9]*$ ]]; then
    printf 'Supply an llm alias, a fixture date (YYYY-MM-DD), and a positive repeat count.\n' >&2
    exit 1
fi
case "$profile" in
    smoke) selection=(--case 03_draft_and_confirm --case r5_confirm_before_send) ;;
    expanded) selection=(--category email --category calendar --category regression) ;;
    *) printf 'Unknown fixture profile: %s\n' "$profile" >&2; exit 1 ;;
esac

if (( $# == 5 )); then
    mkdir -- "$5"
    results=$(cd -- "$5" && pwd)
fi
cd -- "$(dirname -- "$0")/.."
if (( $# < 5 )); then
    mkdir -p .cache/elms-linux-evals
    results=$(mktemp -d "$PWD/.cache/elms-linux-evals/$profile.XXXXXX")
fi
printf 'Results: %s\n' "$results"
git rev-parse HEAD > "$results/revision.txt"
common=(uv run --no-sync elms eval --model "llm:$model" --tool-routing rules
    --fixture-date "$fixture_date" --repeat "$repeat" --no-trace)

status=0
run_fixtures() {
    local suite=$1 result
    shift
    local output="$results/$suite"
    mkdir -p "$output"
    printf '%q ' "${common[@]}" --out "$output" "$@" >> "$results/commands.txt"
    printf '\n' >> "$results/commands.txt"
    TIMEFORMAT='Eval wall clock: %3Rs'
    if { time "${common[@]}" --out "$output" "$@"; } 2>&1 | tee "$output/run.txt"; then
        return
    else
        result=$?
        if (( result != 2 || status == 0 )); then
            status=$result
        fi
    fi
}

run_fixtures development "${selection[@]}"
run_fixtures vm --cases-dir evals/vm-cases

shopt -s nullglob
reports=("$results"/*/*.json)
if (( ${#reports[@]} )); then
    uv run --no-sync elms eval report "${reports[@]}" --cases | tee "$results/report.txt"
fi
exit "$status"
