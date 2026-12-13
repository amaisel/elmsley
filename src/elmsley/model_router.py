"""Opt-in routing between the local model and one named cloud model.

Off by default. Elms sends nothing to a cloud model unless the user turns the
router on (`model_router = "rules"` in config.toml, or `--router rules`) and
names the cloud model (`cloud_model`, or `--cloud-model`). Even then, the
command line asks before each request leaves the Mac, unless the user also set
`router_confirm = false`, and every routed call is written to a log that holds
the decision and counters, never the conversation. With no one to ask (no
`allow_cloud` callback), every request stays local.

The routing signal is a handful of rules on the request text, scored before any
model or tool runs, so a planted instruction in an email or web page can't
change that score. Each rule adds points and names itself, so a decision can
always be explained. The rules follow the categories where the local default
lost the most cases (calendar writes, multi-step work and comparative search;
see README):

- consequential write (+2): the request asks to send, reply, forward, create,
  change or delete something other people see or that is hard to undo
- cross-domain (+2): the request touches two or more of web, mail, calendar,
  to-dos and files
- comparison or research (+2): "compare", "differences", "vs", "research"
- bulk write (+1): "all", "every" or "everyone" together with a write
- chaining (+1): "then", "after that", "afterwards"
- long request (+1): more than 40 words

A score at or above the threshold (default 2) goes to the cloud model.
Optionally, a request that started locally escalates to the cloud model when
the local model has made too many tool calls in this turn, or its generation
failed. Escalation sends the conversation so far, tool results included, and
the model decides when it happens: a planted instruction can make the local
model call tools or fail. So the command line always asks before an
escalation, even with `router_confirm = false`.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from elmsley.routing import WEB_TOOLS, route_tools
from elmsley.types import Message, Role

ROUTER_MODES = ("off", "rules")
DEFAULT_THRESHOLD = 2

# Tool families, for the cross-domain rule.
_FAMILIES: dict[str, frozenset[str]] = {
    "web": WEB_TOOLS,
    "mail": frozenset({
        "read_emails", "read_email", "send_email", "reply_email", "forward_email",
        "create_draft", "manage_email", "download_attachment",
    }),
    "calendar": frozenset({
        "list_events", "get_event", "list_calendars", "create_event", "update_event",
        "delete_event", "respond_to_event",
    }),
    "todo": frozenset({"list_todos", "add_todo", "complete_todo"}),
    "files": frozenset({"read_file"}),
    "notes": frozenset({"search_notes"}),
}

# Writes that reach other people or are hard to undo. Adding or completing a
# to-do and saving a draft are left out: they stay on the Mac and undo easily.
CONSEQUENTIAL_WRITES = frozenset({
    "send_email", "reply_email", "forward_email", "manage_email",
    "create_event", "update_event", "delete_event", "respond_to_event",
})

_URL = re.compile(r"https?://\S+")
_COMPARISON = re.compile(
    r"\b(?:compare|comparison|differences?|versus|vs\.?|research|pros and cons)\b"
)
_BULK = re.compile(r"\b(?:all|every|everyone|everybody|everything)\b")
_CHAINING = re.compile(r"\b(?:then|after that|afterwards)\b")
_LONG_WORDS = 40


@dataclass(frozen=True)
class RouteDecision:
    target: str  # "local" or "cloud"
    score: int
    reasons: tuple[str, ...]


def score_request(user_input: str, threshold: int = DEFAULT_THRESHOLD) -> RouteDecision:
    """Score one request from its own text. Higher means more likely to need the cloud."""
    text = " ".join(_URL.sub(" ", user_input.casefold()).split())
    tools = route_tools(user_input)
    reasons: list[str] = []
    score = 0

    writes = tools & CONSEQUENTIAL_WRITES
    if writes:
        score += 2
        reasons.append("consequential write (+2): " + ", ".join(sorted(writes)))
    families = sorted(name for name, members in _FAMILIES.items() if tools & members)
    if len(families) >= 2:
        score += 2
        reasons.append("cross-domain (+2): " + ", ".join(families))
    if _COMPARISON.search(text):
        score += 2
        reasons.append("comparison or research (+2)")
    if writes and _BULK.search(text):
        score += 1
        reasons.append("bulk write (+1)")
    if _CHAINING.search(text):
        score += 1
        reasons.append("chaining (+1)")
    if len(text.split()) > _LONG_WORDS:
        score += 1
        reasons.append(f"long request (+1): over {_LONG_WORDS} words")

    target = "cloud" if score >= threshold else "local"
    return RouteDecision(target=target, score=score, reasons=tuple(reasons))


@dataclass
class BackendCall:
    """One model call: where it ran and counters. Never the prompt or the reply."""

    backend: str  # "local" or "cloud"
    model: str
    latency_s: float
    chars_in: int
    chars_out: int
    escalated: bool = False

    @property
    def est_tokens_in(self) -> int:
        return estimate_tokens(self.chars_in)

    @property
    def est_tokens_out(self) -> int:
        return estimate_tokens(self.chars_out)


def estimate_tokens(chars: int) -> int:
    """About four characters per token for English text and JSON. An estimate:
    the CLI backends don't report token counts."""
    return math.ceil(chars / 4)


def prompt_chars(messages: list[Message], tools: list[dict]) -> int:
    """Size of the text a cloud model receives for this call."""
    from elmsley.evals.cli_models import render

    system, conversation = render(messages, tools)
    return len(system) + len(conversation)


def reply_chars(message: Message) -> int:
    calls = sum(len(json.dumps({"name": tc.name, "arguments": tc.arguments}))
                for tc in message.tool_calls)
    return len(message.content) + calls


Generate = Callable[..., Awaitable[Message]]


@dataclass(frozen=True)
class CloudRequest:
    """What would leave the Mac, for the question asked before it does."""

    reason: str
    # True when the request started locally and the local model's tool calls or
    # failure moved it. The model, not the request text, decided that.
    escalated: bool
    # Tool results (mail, notes, pages, files) in the conversation that would be sent.
    tool_results: int


@dataclass
class RoutedGenerate:
    """A drop-in `generate` for run_agent_loop that sends each call to one backend.

    Build one per user request. `decision` fixes the starting backend for the
    request; `escalate_after` (0 = off) moves a local request to the cloud once
    the local model has made that many tool calls in this turn, or after a local
    generation error. `allow_cloud` is awaited before the first cloud call of the
    request; if it returns False the request stays local. With no `allow_cloud`
    there is no one to ask, so the request stays local. `on_call` sees every
    call's counters.
    """

    decision: RouteDecision
    local_model: str
    cloud_model: str | None
    local_generate: Generate
    cloud_generate: Generate | None = None
    escalate_after: int = 0
    allow_cloud: Callable[[CloudRequest], Awaitable[bool]] | None = None
    on_call: Callable[[BackendCall], None] | None = None
    calls: list[BackendCall] = field(default_factory=list)
    escalated: bool = False
    cloud_declined: bool = False
    _cloud_approved: bool = False
    _turn_start: int | None = None
    _escalation_cause: str = ""
    _served: str | None = None  # backend of the latest call, for tracing

    @property
    def route(self) -> str:
        """"local", "cloud", "escalated" or "declined" for this request."""
        if self.escalated:
            return "escalated"
        if self.cloud_declined:
            return "declined"
        return "cloud" if any(c.backend == "cloud" for c in self.calls) else "local"

    async def __call__(self, messages: list[Message], tools: list[dict],
                       model_id: str | None = None, **kwargs: Any) -> Message:
        if self._turn_start is None:
            # Only this request's own tool calls count toward escalation.
            self._turn_start = max(
                (i for i, m in enumerate(messages) if m.role == Role.USER), default=0,
            )
        target = "local"
        if self.decision.target == "cloud" or self.escalated:
            target = "cloud"
        elif self._should_escalate(messages):
            target = "cloud"
            self.escalated = True
        if target == "cloud" and not await self._cloud_ok(messages):
            target = "local"
            self.escalated = False

        reply = await self._call(target, messages, tools, kwargs)
        if (target == "local" and self.escalate_after > 0 and self.cloud_model
                and reply.content.startswith("[Error:")):
            self.escalated = True
            self._escalation_cause = "after a local generation error"
            if await self._cloud_ok(messages):
                reply = await self._call("cloud", messages, tools, kwargs)
            else:
                self.escalated = False
        return reply

    # Tracing (elmsley.tracing.provider_of and model_of) reads these after each
    # call, so a span names the backend that served it, escalated calls included.
    # Before the first call they give the backend the next call is expected to use.

    @property
    def elms_provider(self) -> str:
        generate = self.cloud_generate if self._backend() == "cloud" else self.local_generate
        provider = getattr(generate, "elms_provider", None)
        return provider if isinstance(provider, str) and provider else "unknown"

    @property
    def elms_model(self) -> str:
        if self._backend() == "cloud" and self.cloud_model:
            return self.cloud_model
        return self.local_model

    def _backend(self) -> str:
        if self._served is not None:
            return self._served
        if (self.cloud_declined or not self.cloud_model or self.cloud_generate is None
                or self.allow_cloud is None):
            return "local"
        return "cloud" if self.decision.target == "cloud" or self.escalated else "local"

    def _should_escalate(self, messages: list[Message]) -> bool:
        if self.escalate_after <= 0 or not self.cloud_model:
            return False
        made = sum(len(m.tool_calls) for m in messages[self._turn_start or 0:]
                   if m.role == Role.ASSISTANT)
        if made < self.escalate_after:
            return False
        self._escalation_cause = f"after {made} local tool call{'s' if made > 1 else ''}"
        return True

    async def _cloud_ok(self, messages: list[Message]) -> bool:
        if not self.cloud_model or self.cloud_generate is None or self.cloud_declined:
            return False
        if self._cloud_approved:
            return True
        reason = "; ".join(self.decision.reasons)
        if self.escalated:
            scored = f" (score {self.decision.score}: {reason})" if reason else ""
            reason = f"escalated {self._escalation_cause}{scored}"
        request = CloudRequest(
            reason=reason, escalated=self.escalated,
            tool_results=sum(m.role == Role.TOOL for m in messages),
        )
        # No callback means no one can be asked: stay local.
        ok = self.allow_cloud is not None and await self.allow_cloud(request)
        self._cloud_approved = ok
        self.cloud_declined = not ok
        return ok

    async def _call(self, target: str, messages: list[Message], tools: list[dict],
                    kwargs: dict[str, Any]) -> Message:
        if target == "cloud":
            assert self.cloud_generate is not None and self.cloud_model
            gen, model = self.cloud_generate, self.cloud_model
            # The cloud backends take the conversation and tools, nothing local.
            kwargs = {k: v for k, v in kwargs.items()
                      if k in ("max_tokens", "on_token", "on_generation")}
        else:
            gen, model = self.local_generate, self.local_model
        self._served = target
        chars_in = prompt_chars(messages, tools)
        t0 = time.perf_counter()
        reply = await gen(messages=messages, tools=tools, model_id=model, **kwargs)
        call = BackendCall(
            backend=target, model=model, latency_s=round(time.perf_counter() - t0, 3),
            chars_in=chars_in, chars_out=reply_chars(reply),
            escalated=self.escalated and target == "cloud",
        )
        self.calls.append(call)
        if self.on_call:
            self.on_call(call)
        return reply


def log_record(decision: RouteDecision, call: BackendCall,
               now: datetime | None = None) -> dict[str, Any]:
    """What the routing log keeps for one call: the decision and counters only."""
    return {
        "time": (now or datetime.now()).astimezone().isoformat(timespec="seconds"),
        "backend": call.backend,
        "model": call.model,
        "score": decision.score,
        "reasons": list(decision.reasons),
        "escalated": call.escalated,
        "latency_s": call.latency_s,
        "est_tokens_in": call.est_tokens_in,
        "est_tokens_out": call.est_tokens_out,
    }


def append_log(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")


def calls_as_dicts(calls: list[BackendCall]) -> list[dict[str, Any]]:
    return [asdict(c) for c in calls]


def for_request(
    user_input: str,
    config: Any,
    *,
    local_generate: Generate,
    allow_cloud: Callable[[CloudRequest], Awaitable[bool]] | None = None,
    on_call: Callable[[BackendCall], None] | None = None,
) -> RoutedGenerate | None:
    """A RoutedGenerate for one request, or None when the router is off.

    Without `allow_cloud` nothing is asked and every call stays local.
    """
    from elmsley.config import router_active
    from elmsley.evals import cli_models

    if not router_active(config):
        return None
    return RoutedGenerate(
        decision=score_request(user_input, config.router_threshold),
        local_model=config.model_id,
        cloud_model=config.cloud_model,
        local_generate=local_generate,
        cloud_generate=cli_models.generate_response,
        escalate_after=config.router_escalate_after,
        allow_cloud=allow_cloud,
        on_call=on_call,
    )
