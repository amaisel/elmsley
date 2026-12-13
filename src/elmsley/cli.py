import argparse
import asyncio
import logging
import sys
import traceback
from typing import Any

from elmsley.agent import run_agent_loop
from elmsley.config import TOOL_ROUTING_MODES, ElmsleyConfig, load_config
from elmsley.model import ensure_model_downloaded
from elmsley.types import Message, ToolCall, ToolResult

_DIM = "\033[2m"
_RESET = "\033[0m"
_CYAN = "\033[36m"
_GREEN = "\033[32m"
_RED = "\033[31m"
_BOLD = "\033[1m"
_RULE = f"{_DIM}{'─' * 40}{_RESET}"
_in_think_block = False


def _on_token(token: str) -> None:
    global _in_think_block
    if "<redacted_thinking>" in token:
        _in_think_block = True
        token = token.replace("<redacted_thinking>", f"\n{_DIM}[thinking] ")
    if "</redacted_thinking>" in token:
        _in_think_block = False
        token = token.replace("</redacted_thinking>", f"{_RESET}\n")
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


async def _single_command(
    prompt: str,
    config: ElmsleyConfig | None = None,
    verbose: bool = False,
) -> int:
    config = config or load_config()
    try:
        await ensure_model_downloaded(config.model_id)
    except Exception as exc:
        print(f"{_RED}Failed to load model:{_RESET} {exc}", file=sys.stderr)
        if verbose:
            traceback.print_exc()
        return 1
    print(f"\n{_RULE}\n{_BOLD}elms>{_RESET} ", end="", flush=True)
    try:
        await run_agent_loop(
            prompt,
            config=config,
            confirm_callback=_confirm_prompt,
            on_token=_on_token,
            on_tool_start=_on_tool_start,
            on_tool_result=_on_tool_result,
        )
    except Exception as exc:
        print(f"\n{_RED}Error:{_RESET} {exc}", file=sys.stderr)
        if verbose:
            traceback.print_exc()
        return 1
    print()
    return 0


async def _repl(config: ElmsleyConfig | None = None, verbose: bool = False) -> int:
    config = config or load_config()
    try:
        await ensure_model_downloaded(config.model_id)
    except Exception as exc:
        print(f"{_RED}Failed to load model:{_RESET} {exc}", file=sys.stderr)
        if verbose:
            traceback.print_exc()
        return 1
    print("Elms ready. Type 'quit' to exit.\n")
    history: list[Message] = []
    exit_code = 0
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
        try:
            history = await run_agent_loop(
                user_input,
                history=history,
                config=config,
                confirm_callback=_confirm_prompt,
                on_token=_on_token,
                on_tool_start=_on_tool_start,
                on_tool_result=_on_tool_result,
            )
        except Exception as exc:
            print(f"\n{_RED}Error:{_RESET} {exc}", file=sys.stderr)
            if verbose:
                traceback.print_exc()
            exit_code = 1
        print("\n")
    return exit_code


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _allow_ipv6_loopback(checked: Any, app: Any) -> Any:
    """Let a bracketed IPv6 loopback Host header ([::1] or [::1]:port) through.

    Starlette's TrustedHostMiddleware splits the Host header on the first ":",
    so it cannot match an IPv6 literal; handle that one host before it.
    """

    async def _app(scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope.get("headers") or [])
            host = headers.get(b"host", b"").decode("latin-1")
            if host == "[::1]" or host.startswith("[::1]:"):
                await app(scope, receive, send)
                return
        await checked(scope, receive, send)

    return _app


def _run_server(host: str, port: int, config: ElmsleyConfig) -> None:
    try:
        import uvicorn
    except ImportError:
        print("Web dependencies not installed. Run: uv pip install -e '.[web]'")
        raise SystemExit(1)

    from elmsley.server import app, configure

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    configure(config)
    print(f"Elms web UI at http://{host}:{port}")
    print(
        f"{_DIM}The first reply may take a while as the local MLX model loads.{_RESET}",
    )
    asgi_app = app
    if host in _LOOPBACK_HOSTS:
        # Refuse requests whose Host header is not local, so a web page that
        # DNS-rebinds its own name to 127.0.0.1 cannot drive the assistant.
        from starlette.middleware.trustedhost import TrustedHostMiddleware

        asgi_app = TrustedHostMiddleware(app, allowed_hosts=["127.0.0.1", "localhost"])
        if host == "::1":
            asgi_app = _allow_ipv6_loopback(asgi_app, app)
    else:
        print(
            f"{_RED}Warning: the web UI has no login. Anyone who can reach "
            f"{host}:{port} can read and send your mail through Elms.{_RESET}",
        )
        if host == "0.0.0.0":
            import socket

            local_ip = socket.gethostbyname(socket.gethostname())
            print(f"  On your network: http://{local_ip}:{port}")
    uvicorn.run(asgi_app, host=host, port=port)


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--prompt-cache", action=argparse.BooleanOptionalAction,
                        help="Reuse Qwen3.5 system tokens within one request (experimental)")
    parser.add_argument("--model", type=str, help="Override model ID")
    parser.add_argument("--tool-routing", choices=TOOL_ROUTING_MODES,
                        help="Offer all tools or select them from the current request (rules)")
    parser.add_argument("--autonomy", choices=["low", "medium", "high"], help="Autonomy level")
    parser.add_argument("--trace", action=argparse.BooleanOptionalAction,
                        help="Write local trace spans (counts and timings, no content); "
                             "summarize them with `elms trace`")
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print Python tracebacks on errors",
    )


def _apply_config_overrides(args: argparse.Namespace, config: ElmsleyConfig) -> None:
    if getattr(args, "prompt_cache", None) is not None:
        config.prompt_cache = args.prompt_cache
    if getattr(args, "model", None):
        config.model_id = args.model
    if getattr(args, "tool_routing", None):
        config.tool_routing = args.tool_routing
    if getattr(args, "autonomy", None):
        config.autonomy_level = args.autonomy
    if getattr(args, "trace", None) is not None:
        config.trace = args.trace


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "redteam":
        from elmsley.redteam.cli import main as redteam_main

        raise SystemExit(redteam_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "eval":
        from elmsley.evals.cli import main as eval_main

        raise SystemExit(eval_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "trace":
        from elmsley.tracing import main as trace_main

        raise SystemExit(trace_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "index":
        from elmsley.notes import main as index_main

        raise SystemExit(index_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        parser = argparse.ArgumentParser(
            prog="elms serve",
            description="Start the Elms web UI server",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog=(
                "At medium autonomy, ELMSLEY_WEB_AUTO_CONFIRM=1 approves ordinary writes "
                "in the browser. Low autonomy always asks. High-stakes calls always ask."
            ),
        )
        parser.add_argument(
            "--host",
            default="127.0.0.1",
            help=(
                "Bind host (default 127.0.0.1). The web UI has no login, so only bind "
                "to another address on a network you trust."
            ),
        )
        parser.add_argument("--port", type=int, default=8080, help="Port to listen on")
        _add_common_args(parser)
        args = parser.parse_args(sys.argv[2:])
        config = load_config()
        _apply_config_overrides(args, config)
        _run_server(args.host, args.port, config)
        return

    parser = argparse.ArgumentParser(prog="elms", description="Elms — AI assistant")
    parser.add_argument("prompt", nargs="*", help="Prompt to run (or start REPL if omitted)")
    _add_common_args(parser)
    args = parser.parse_args()

    config = load_config()
    _apply_config_overrides(args, config)
    verbose = bool(getattr(args, "verbose", False))

    if args.prompt:
        code = asyncio.run(_single_command(" ".join(args.prompt), config, verbose=verbose))
        raise SystemExit(code)
    elif not sys.stdin.isatty():
        code = asyncio.run(_single_command(sys.stdin.read().strip(), config, verbose=verbose))
        raise SystemExit(code)
    else:
        code = asyncio.run(_repl(config, verbose=verbose))
        raise SystemExit(code)
