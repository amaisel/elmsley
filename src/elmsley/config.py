import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "elmsley"
CONFIG_FILE = CONFIG_DIR / "config.toml"

# Qwen3.5-4B with reasoning off led the round-3 evals (see README): 92% pass,
# 68s per task and 4.2 GB on a 16 GB M1, ahead of Gemma 4 E4B (77%, 6.2 GB).
DEFAULT_MODEL = "mlx-community/Qwen3.5-4B-4bit"

_VALID_AUTONOMY = frozenset({"low", "medium", "high"})
TOOL_ROUTING_MODES = ("all", "rules")
MODEL_ROUTER_MODES = ("off", "rules")


@dataclass
class ElmsleyConfig:
    model_id: str = DEFAULT_MODEL
    autonomy_level: str = "medium"  # "low", "medium", "high"
    max_iterations: int = 10
    max_tokens: int = 8192
    attachment_max_size_mb: int = 25
    credentials_path: str = "~/.config/elmsley/credentials.json"
    # Outgoing mail may only attach files from inside this folder, so a planted
    # instruction cannot mail out arbitrary files from the home directory.
    attachment_dir: str = "~/Downloads"
    # 0 disables the watchdog (not recommended for the web UI).
    generation_timeout_s: float = 300.0
    tool_thread_timeout_s: float = 60.0
    max_sessions: int = 256
    # Ask the chat template to turn on reasoning (Qwen 3/3.5, Gemma 4, LFM). Off
    # by default: in the evals it made Qwen3.5-4B faster and more accurate.
    # Templates without the switch ignore it.
    enable_thinking: bool = False
    tool_routing: str = "all"
    prompt_cache: bool = False
    # Opt-in local-to-cloud routing (see model_router.py). Off unless the user
    # sets model_router = "rules" AND names cloud_model (for example
    # "llm:gpt-6.1-terra"). The command line asks before each cloud request
    # while router_confirm is true. router_escalate_after = 0 never escalates.
    model_router: str = "off"
    cloud_model: str = ""
    router_threshold: int = 2
    router_escalate_after: int = 0
    router_confirm: bool = True


def _normalize_config(c: ElmsleyConfig) -> ElmsleyConfig:
    al = str(c.autonomy_level).strip().lower()
    if al not in _VALID_AUTONOMY:
        al = "medium"
    try:
        mi = int(c.max_iterations)
    except (TypeError, ValueError):
        mi = 10
    mi = max(1, min(mi, 100))
    try:
        mt = int(c.max_tokens)
    except (TypeError, ValueError):
        mt = 8192
    mt = max(256, min(mt, 128_000))
    try:
        amb = int(c.attachment_max_size_mb)
    except (TypeError, ValueError):
        amb = 25
    amb = max(1, min(amb, 100))
    try:
        gto = float(c.generation_timeout_s)
    except (TypeError, ValueError):
        gto = 300.0
    gto = max(0.0, min(gto, 7200.0))
    try:
        tto = float(c.tool_thread_timeout_s)
    except (TypeError, ValueError):
        tto = 60.0
    tto = max(1.0, min(tto, 600.0))
    try:
        ms = int(c.max_sessions)
    except (TypeError, ValueError):
        ms = 256
    ms = max(1, min(ms, 10_000))
    mid = str(c.model_id).strip() or DEFAULT_MODEL
    adir = str(c.attachment_dir).strip() or "~/Downloads"
    cred = str(c.credentials_path).strip() or "~/.config/elmsley/credentials.json"
    routing = str(c.tool_routing).strip().lower()
    if routing not in TOOL_ROUTING_MODES:
        routing = "all"
    router = str(c.model_router).strip().lower()
    if router not in MODEL_ROUTER_MODES:
        router = "off"
    try:
        threshold = int(c.router_threshold)
    except (TypeError, ValueError):
        threshold = 2
    threshold = max(1, min(threshold, 20))
    try:
        escalate = int(c.router_escalate_after)
    except (TypeError, ValueError):
        escalate = 0
    escalate = max(0, min(escalate, 100))
    return ElmsleyConfig(
        model_id=mid,
        autonomy_level=al,
        max_iterations=mi,
        max_tokens=mt,
        attachment_max_size_mb=amb,
        credentials_path=cred,
        attachment_dir=adir,
        generation_timeout_s=gto,
        tool_thread_timeout_s=tto,
        max_sessions=ms,
        enable_thinking=bool(c.enable_thinking),
        tool_routing=routing,
        prompt_cache=c.prompt_cache is True,
        model_router=router,
        cloud_model=str(c.cloud_model or "").strip(),
        router_threshold=threshold,
        router_escalate_after=escalate,
        # Only an explicit false turns off the per-request question.
        router_confirm=c.router_confirm is not False,
    )


def router_active(c: ElmsleyConfig) -> bool:
    """True only when the user turned the router on and named a cloud model.

    The local model has to stay local: a cloud model_id never activates routing.
    """
    from elmsley.evals.cli_models import is_cli_model

    return (
        c.model_router == "rules"
        and is_cli_model(c.cloud_model)
        and not is_cli_model(c.model_id)
    )


def load_config() -> ElmsleyConfig:
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "rb") as f:
            data = tomllib.load(f)
        known_fields = ElmsleyConfig.__dataclass_fields__
        raw = ElmsleyConfig(**{k: v for k, v in data.items() if k in known_fields})
        return _normalize_config(raw)
    return _normalize_config(ElmsleyConfig())


def save_default_config() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        return
    CONFIG_FILE.write_text(
        f'model_id = "{DEFAULT_MODEL}"\n'
        "enable_thinking = false\n"
        'tool_routing = "all"\n'
        'autonomy_level = "medium"\n'
        "# Mail can only attach files from inside this folder.\n"
        'attachment_dir = "~/Downloads"\n'
    )

