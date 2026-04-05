import argparse
import asyncio

from elmsley.agent import run_agent_loop
from elmsley.config import ElmsleyConfig, load_config
from elmsley.model import ensure_model_downloaded
from elmsley.types import Message, ToolCall, ToolResult

_DIM   = "\033[2m"
_RESET = "\033[0m"
_CYAN  = "\033[36m"
_GREEN = "\033[32m"
_RED   = "\033[31m"
_BOLD  = "\033[1m"
_RULE  = f"{_DIM}{'─' * 40}{_RESET}"
_in_think_block = False


def _on_token(token: str) -> None:
    global _in_think_block
    if "<think>" in token:
        _in_think_block = True
        token = token.replace("<think>", f"\n{_DIM}[thinking] ")
    if "</think>" in token:
        _in_think_block = False
        token = token.replace("</think>", f"{_RESET}\n")
    print(token, end="", flush=True)


def _on_tool_start(tc: ToolCall) -> None:
    args_str = ", ".join(f"{k}={v!r}" for k, v in tc.arguments.items())
    print(f"\n{_CYAN}→ {tc.name}({args_str}){_RESET}", flush=True)


def _on_tool_result(tc: ToolCall, result: ToolResult) -> None:
    preview = result.content[:200] + ("..." if len(result.content) > 200 else "")
    if result.is_error:
        print(f"  {_RED}↳ [error] {preview}{_RESET}", flush=True)
    else:
        print(f"  {_GREEN}↳ {preview}{_RESET}", flush=True)


async def _confirm_prompt(tc: ToolCall) -> tuple[bool, str | None]:
    args_str = ", ".join(f"{k}={v!r}" for k, v in tc.arguments.items())
    response = input(f"\nElms wants to call {tc.name}({args_str}). Allow? [y/N] ").strip().lower()
    if response in ("y", "yes"):
        return True, None
    fallback = input("What would you like Elms to do instead? ").strip()
    return False, fallback or None


async def _single_command(prompt: str, config: ElmsleyConfig | None = None) -> None:
    config = config or load_config()
    await ensure_model_downloaded(config.model_id)
    print(f"\n{_RULE}\n{_BOLD}elms>{_RESET} ", end="", flush=True)
    await run_agent_loop(
        prompt,
        config=config,
        confirm_callback=_confirm_prompt,
        on_token=_on_token,
        on_tool_start=_on_tool_start,
        on_tool_result=_on_tool_result,
    )
    print()  # newline after streamed response


async def _repl(config: ElmsleyConfig | None = None) -> None:
    config = config or load_config()
    await ensure_model_downloaded(config.model_id)
    print("Elms ready. Type 'quit' to exit.\n")
    history: list[Message] = []
    while True:
        try:
            user_input = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if user_input.lower() in ("quit", "exit"):
            break
        if not user_input:
            continue
        print(f"\n{_RULE}\n{_BOLD}elms>{_RESET} ", end="", flush=True)
        history = await run_agent_loop(
            user_input,
            history=history,
            config=config,
            confirm_callback=_confirm_prompt,
            on_token=_on_token,
            on_tool_start=_on_tool_start,
            on_tool_result=_on_tool_result,
        )
        print("\n")



def main() -> None:
    parser = argparse.ArgumentParser(prog="elms", description="Elms — AI assistant")
    parser.add_argument("prompt", nargs="*", help="Single command to run")
    parser.add_argument("--model", type=str, help="Override model ID")
    parser.add_argument("--autonomy", choices=["low", "medium", "high"], help="Autonomy level")
    args = parser.parse_args()

    config = load_config()
    if args.model:
        config.model_id = args.model
    if args.autonomy:
        config.autonomy_level = args.autonomy

    import sys
    if args.prompt:
        asyncio.run(_single_command(" ".join(args.prompt), config))
    elif not sys.stdin.isatty():
        asyncio.run(_single_command(sys.stdin.read().strip(), config))
    else:
        asyncio.run(_repl(config))
