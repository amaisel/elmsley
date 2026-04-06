import asyncio
from typing import Any

from PIL import Image

from elmsley.config import load_config

_vision_cache: tuple[Any, Any] | None = None


def _load_vision_model(model_id: str) -> tuple[Any, Any]:
    global _vision_cache
    if _vision_cache is not None:
        return _vision_cache

    from mlx_vlm import load

    model, processor = load(model_id)
    _vision_cache = (model, processor)
    return model, processor


def _run_inference(model: Any, processor: Any, image: Image.Image, prompt: str) -> str:
    from mlx_vlm import generate

    return generate(model, processor, image, prompt, max_tokens=4096)


async def ocr_image(image: Image.Image) -> str | None:
    """Extract text from an image using the MLX vision model.

    Returns None if the vision model cannot be loaded.
    """
    config = load_config()
    try:
        model, processor = _load_vision_model(config.vision_model_id)
    except Exception:
        return None

    prompt = "Extract all text from this document page. Return only the text, no commentary."
    return await asyncio.to_thread(_run_inference, model, processor, image, prompt)
