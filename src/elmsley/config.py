import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "elmsley"
CONFIG_FILE = CONFIG_DIR / "config.toml"

DEFAULT_MODEL = "mlx-community/Qwen3-8B-4bit"


@dataclass
class ElmsleyConfig:
    model_id: str = DEFAULT_MODEL
    autonomy_level: str = "medium"  # "low", "medium", "high"
    cloud_fallback: bool = False
    cloud_api_key: str | None = None
    cloud_model: str = "gpt-4o-mini"
    max_iterations: int = 10
    max_tokens: int = 8192
    attachment_max_size_mb: int = 25
    credentials_path: str = "~/.config/elmsley/credentials.json"
    vision_model_id: str = "mlx-community/moondream2"


def load_config() -> ElmsleyConfig:
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "rb") as f:
            data = tomllib.load(f)
        known_fields = ElmsleyConfig.__dataclass_fields__
        return ElmsleyConfig(**{k: v for k, v in data.items() if k in known_fields})
    return ElmsleyConfig()


def save_default_config() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        return
    CONFIG_FILE.write_text(
        f'model_id = "{DEFAULT_MODEL}"\n'
        'autonomy_level = "medium"\n'
        "cloud_fallback = false\n"
    )
