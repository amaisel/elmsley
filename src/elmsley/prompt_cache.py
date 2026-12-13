"""In-memory MLX prompt snapshots, scoped to a single agent loop."""

import logging
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Prefix:
    model: Any
    tokenizer: Any
    thinking: bool
    system_ids: list[int]
    layers: list[Any]


@dataclass
class TurnCache:
    """A snapshot taken before MLX sees any user, assistant or tool tokens.

    Qwen3.5 mixes recurrent state and attention layers. The live cache cannot
    be trimmed back after decoding. Copy it at a prefill boundary instead.
    """

    entry: _Prefix | None = None
    # Tokens and seconds prefilled here, outside stream_generate, on a miss.
    prefilled: tuple[int, float] = (0, 0.0)

    def prepare(
        self, model: Any, tokenizer: Any, prompt: str, thinking: bool,
    ) -> tuple[dict[str, Any], int]:
        """Return stream_generate arguments and the number of tokens skipped."""
        previous, self.entry = self.entry, None
        self.prefilled = (0, 0.0)
        uncached = {"prompt": prompt}, 0
        if getattr(model, "model_type", None) != "qwen3_5":
            return uncached
        # Only the first, template-delimited system message is eligible.
        system, end, rest = prompt.partition("<|im_end|>")
        if not (system.startswith("<|im_start|>system\n")
                and rest.startswith("\n<|im_start|>user\n")):
            return uncached
        try:
            # Match mlx-lm's string path exactly, including the BOS decision.
            bos = tokenizer.bos_token
            special = bos is None or not prompt.startswith(bos)
            ids = tokenizer.encode(prompt, add_special_tokens=special)
            prefix = tokenizer.encode(system + end, add_special_tokens=special)
            if not prefix or len(prefix) >= len(ids) or ids[:len(prefix)] != prefix:
                return uncached

            # Snapshot at most one default MLX prefill chunk. Always match the
            # *whole* system prompt, even if the clock is beyond the first chunk.
            size = min(2048, len(prefix))
            if (previous is not None and previous.model is model
                    and previous.tokenizer is tokenizer and previous.thinking == thinking
                    and previous.system_ids == prefix):
                layers = deepcopy(previous.layers)
                self.entry = previous
                return {"prompt": ids[size:], "prompt_cache": layers}, size

            # On a miss, prefill the snapshot span as one chunk, then let MLX
            # prefill the rest with its default step size, as the baseline does.
            layers = model.make_cache()
            started = time.perf_counter()
            _prefill(model, ids[:size], layers)
            self.prefilled = (size, time.perf_counter() - started)
        except Exception:
            logger.warning("Cannot prepare prompt cache. Using normal generation.", exc_info=True)
            self.prefilled = (0, 0.0)
            return uncached
        try:
            self.entry = _Prefix(model, tokenizer, thinking, prefix, deepcopy(layers))
        except Exception:
            logger.warning("Cannot copy prompt cache. Skipping reuse.", exc_info=True)
        return {"prompt": ids[size:], "prompt_cache": layers}, 0


def _prefill(model: Any, ids: list[int], cache: list[Any]) -> None:
    """Process prompt tokens into cache as one step of mlx-lm's prefill loop."""
    import mlx.core as mx

    model(mx.array(ids)[None], cache=cache)
    mx.eval([c.state for c in cache])
    mx.clear_cache()
