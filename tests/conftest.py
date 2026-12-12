
import socket

import pytest

from elmsley.config import ElmsleyConfig
from elmsley.types import Message, Role


@pytest.fixture
def config():
    return ElmsleyConfig()


@pytest.fixture
def mock_generate(monkeypatch):
    """Returns a function to set the next model response(s)."""
    responses: list[Message] = []

    async def _generate(messages, tools, model_id=None, max_tokens=8192, on_token=None, **kwargs):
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


_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _is_local(address) -> bool:
    if isinstance(address, (str, bytes)):  # unix socket path
        return True
    return isinstance(address, tuple) and str(address[0]) in _LOCAL_HOSTS


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Unit tests must not reach the internet: fail loudly on any non-local connection."""
    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def _connect(self, address):
        if not _is_local(address):
            raise RuntimeError(f"Network access to {address!r} is disabled in tests; stub it.")
        return real_connect(self, address)

    def _create_connection(address, *args, **kwargs):
        if not _is_local(address):
            raise RuntimeError(f"Network access to {address!r} is disabled in tests; stub it.")
        return real_create(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket, "create_connection", _create_connection)
