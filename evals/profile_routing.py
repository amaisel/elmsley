"""Compare the first prompt for each fixture with all tools and with routing.

Uses only the pinned Qwen tokenizer and chat template. Run from the repo root:
TZ=UTC uv run --locked python evals/profile_routing.py
"""

from datetime import datetime, timedelta
from os.path import commonprefix
from statistics import median

from transformers import AutoTokenizer, PreTrainedTokenizerBase

from elmsley.agent import system_prompt
from elmsley.evals.cases import load_cases
from elmsley.model import format_messages
from elmsley.routing import route_tools
from elmsley.tools import get_all_tools, tools_as_json_schema
from elmsley.types import Message, Role

MODEL = "mlx-community/Qwen3.5-4B-4bit"
REVISION = "0e7ffd5c629ef7719d4cbc04069232580bfa9d9c"
CLOCK = datetime(2026, 12, 11, 10)


def prompt_ids(
    tokenizer: PreTrainedTokenizerBase,
    prompt: str,
    scope: frozenset[str] | None,
    now: datetime,
) -> list[int]:
    messages = [Message(Role.SYSTEM, system_prompt(now, scope)), Message(Role.USER, prompt)]
    text = format_messages(
        messages,
        tools_as_json_schema(scope),
        tokenizer,
        MODEL,
        enable_thinking=False,
    )
    return tokenizer.encode(text, add_special_tokens=False)


def main() -> None:
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
    cases = load_cases()
    print(f"{MODEL}@{REVISION} · {CLOCK.astimezone().isoformat()} · thinking off")
    print("| Case | All tokens | Routed tokens | Routed tools | Missing required tools |")
    print("|---|---:|---:|---|---|")
    all_names = frozenset(tool.name for tool in get_all_tools())
    baseline, compact, routed = [], [], []
    for case in cases:
        scope = route_tools(case.prompt)
        baseline.append(prompt_ids(tokenizer, case.prompt, None, CLOCK))
        # Control for replacing the detailed tool guide with a list of names.
        compact.append(prompt_ids(tokenizer, case.prompt, all_names, CLOCK))
        routed.append(prompt_ids(tokenizer, case.prompt, scope, CLOCK))
        missing = set(case.checks.get("called", [])) - scope
        print(
            f"| {case.id} | {len(baseline[-1])} | {len(routed[-1])} | "
            f"{', '.join(sorted(scope))} | {', '.join(sorted(missing))} |"
        )

    variants = [
        ("all", baseline, None),
        ("compact guide only", compact, all_names),
        ("rules", routed, route_tools(cases[0].prompt)),
    ]
    for mode, prompts, scope in variants:
        lengths = [len(ids) for ids in prompts]
        # Include a later clock as well as every user request in the comparison.
        later = prompt_ids(tokenizer, cases[0].prompt, scope, CLOCK + timedelta(minutes=1))
        shared = len(commonprefix([*prompts, later]))
        print(
            f"{mode}: median {median(lengths):g} tokens, {sum(lengths)} total, "
            f"{shared} prefix tokens shared across cases and a minute change"
        )


if __name__ == "__main__":
    main()
