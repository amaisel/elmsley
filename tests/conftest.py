import pytest
from pathlib import Path
from unittest.mock import AsyncMock

from elmsley.config import ElmsleyConfig
from elmsley.types import Message, Role


@pytest.fixture
def config():
    return ElmsleyConfig()


@pytest.fixture
def mock_generate(monkeypatch):
    """Returns a function to set the next model response(s)."""
    responses: list[Message] = []

    async def _generate(messages, tools, model_id=None, max_tokens=8192, on_token=None):
        if responses:
            return responses.pop(0)
        return Message(role=Role.ASSISTANT, content="Hello!")

    def set_responses(*msgs: Message):
        responses.clear()
        responses.extend(msgs)

    monkeypatch.setattr("elmsley.agent.generate_response", _generate)
    return set_responses


@pytest.fixture
def tmp_config(tmp_path, monkeypatch):
    """Point config at a temporary directory."""
    config_dir = tmp_path / ".config" / "elmsley"
    config_dir.mkdir(parents=True)
    monkeypatch.setattr("elmsley.config.CONFIG_DIR", config_dir)
    monkeypatch.setattr("elmsley.config.CONFIG_FILE", config_dir / "config.toml")
    return config_dir
