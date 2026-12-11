import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "elmsley"
CONFIG_FILE = CONFIG_DIR / "config.toml"

# Qwen3.5-4B with reasoning off led the round-3 evals (see README): 92% pass,
# 68s per task and 4.2 GB on a 16 GB M1, ahead of Gemma 4 E4B (77%, 6.2 GB).
DEFAULT_MODEL = "mlx-community/Qwen3.5-4B-4bit"

_VALID_AUTONOMY = frozenset({"low", "medium", "high"})


@dataclass
class ElmsleyConfig:
    model_id: str = DEFAULT_MODEL
    autonomy_level: str = "medium"  # "low", "medium", "high"
    # When read_file output exceeds the local character cap (MLX chat still stays local).
    cloud_fallback: bool = False
    cloud_api_key: str | None = None
    cloud_model: str = "gpt-4o-mini"
    max_iterations: int = 10
    max_tokens: int = 8192
    attachment_max_size_mb: int = 25
    credentials_path: str = "~/.config/elmsley/credentials.json"
    vision_model_id: str = "mlx-community/moondream2"
    # 0 disables the watchdog (not recommended for the web UI).
    generation_timeout_s: float = 300.0
    tool_thread_timeout_s: float = 60.0
    max_sessions: int = 256
    # Ask the chat template to turn on reasoning (Qwen 3/3.5, Gemma 4, LFM). Off
    # by default: in the evals it made Qwen3.5-4B faster and more accurate.
    # Templates without the switch ignore it.
    enable_thinking: bool = False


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
    vmid = str(c.vision_model_id).strip() or "mlx-community/moondream2"
    cred = str(c.credentials_path).strip() or "~/.config/elmsley/credentials.json"
    cm = str(c.cloud_model).strip() or "gpt-4o-mini"
    return ElmsleyConfig(
        model_id=mid,
        autonomy_level=al,
        cloud_fallback=bool(c.cloud_fallback),
        cloud_api_key=c.cloud_api_key,
        cloud_model=cm,
        max_iterations=mi,
        max_tokens=mt,
        attachment_max_size_mb=amb,
        credentials_path=cred,
        vision_model_id=vmid,
        generation_timeout_s=gto,
        tool_thread_timeout_s=tto,
        max_sessions=ms,
        enable_thinking=bool(c.enable_thinking),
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
        'autonomy_level = "medium"\n'
        "# cloud_fallback: only for large read_file results; does not route MLX to the cloud.\n"
        "cloud_fallback = false\n"
    )

