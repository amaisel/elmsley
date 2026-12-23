"""Exercise the real MLX Qwen3.5 caches with tiny random weights and a pinned tokenizer.

Run from the repo root with MLX installed. This checks numerical agreement, not speed.
"""

import mlx.core as mx
from mlx_lm import stream_generate
from mlx_lm.models.qwen3_5 import Model, ModelArgs
from profile_routing import CLOCK, MODEL, REVISION
from transformers import AutoTokenizer

from elmsley.agent import _system_prompt
from elmsley.model import _format_messages
from elmsley.prompt_cache import TurnCache
from elmsley.routing import route_tools
from elmsley.tools import tools_as_json_schema
from elmsley.types import Message, Role, ToolCall


def main() -> None:
    mx.random.seed(5)
    tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
    # One recurrent layer and one full attention layer, as in the hybrid model.
    model = Model(
        ModelArgs(
            "qwen3_5",
            dict(
                hidden_size=32,
                intermediate_size=64,
                num_hidden_layers=2,
                num_attention_heads=2,
                num_key_value_heads=1,
                full_attention_interval=2,
                linear_num_value_heads=2,
                linear_num_key_heads=1,
                linear_key_head_dim=16,
                linear_value_head_dim=16,
                vocab_size=248320,
                tie_word_embeddings=True,
            ),
        )
    )
    model.eval()

    question = "What is my next meeting?"
    for mode, scope in [("all", None), ("rules", route_tools(question))]:
        cache = TurnCache()
        tools = tools_as_json_schema(scope)
        messages = [
            Message(Role.SYSTEM, _system_prompt(CLOCK, scope)),
            Message(Role.USER, question),
        ]
        for step in range(3):
            prompt = _format_messages(messages, tools, tokenizer, MODEL, enable_thinking=False)
            options, reused = cache.prepare(model, tokenizer, prompt, thinking=False)
            cold = list(stream_generate(model, tokenizer, prompt=prompt, max_tokens=3))
            warm = list(stream_generate(model, tokenizer, **options, max_tokens=3))
            assert (reused > 0) == (step > 0)
            assert (cache.prefilled[0] > 0) == (step == 0)
            assert cold[0].prompt_tokens == warm[0].prompt_tokens + reused + cache.prefilled[0]
            assert [c.token for c in cold] == [w.token for w in warm]
            delta = max(
                mx.max(mx.abs(c.logprobs - w.logprobs)).item()
                for c, w in zip(cold, warm, strict=True)
            )
            print(
                f"{mode} step {step}: {reused}/{cold[0].prompt_tokens} reused, "
                f"max absolute log probability difference {delta:g}"
            )
            assert delta < 1e-3

            # Grow the prompt with fixed synthetic messages, independent of the
            # random model's answer. A second hit catches a mutated snapshot.
            call = ToolCall(str(step), "list_events", {"start_date": "2026-12-11"})
            messages.extend(
                [
                    Message(Role.ASSISTANT, "", [call]),
                    Message(Role.TOOL, "No remaining meetings.", tool_call_id=call.id),
                ]
            )


if __name__ == "__main__":
    main()
