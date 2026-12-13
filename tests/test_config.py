from elmsley.config import ElmsleyConfig, load_config, save_default_config


def test_load_config_defaults(tmp_config):
    config = load_config()
    assert config.model_id == "mlx-community/Qwen3.5-4B-4bit"
    assert config.enable_thinking is False
    assert config.autonomy_level == "medium"
    assert config.attachment_dir == "~/Downloads"
    assert config.max_iterations == 10
    assert config.generation_timeout_s == 300.0
    assert config.max_sessions == 256


def test_load_config_from_file(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text(
        'model_id = "custom-model"\n'
        'autonomy_level = "high"\n'
        'cloud_fallback = true\n'  # removed setting: old configs must still load
    )
    config = load_config()
    assert config.model_id == "custom-model"
    assert config.autonomy_level == "high"
    assert not hasattr(config, "cloud_fallback")


def test_load_config_ignores_unknown_keys(tmp_config):
    from elmsley.config import _normalize_config

    config_file = tmp_config / "config.toml"
    config_file.write_text('unknown_key = "value"\n')
    config = load_config()
    assert config == _normalize_config(ElmsleyConfig())


def test_load_config_invalid_autonomy_normalized(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text('autonomy_level = "nope"\n')
    config = load_config()
    assert config.autonomy_level == "medium"


def test_load_config_invalid_tool_routing_falls_back_to_all(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text('tool_routing = "sometimes"\n')
    config = load_config()
    assert config.tool_routing == "all"


def test_load_config_tool_routing_normalized(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text('tool_routing = " Rules "\n')
    config = load_config()
    assert config.tool_routing == "rules"


def test_load_config_clamps_max_iterations(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text("max_iterations = 500\n")
    config = load_config()
    assert config.max_iterations == 100


def test_save_default_config(tmp_config):
    save_default_config()
    config_file = tmp_config / "config.toml"
    assert config_file.exists()
    text = config_file.read_text()
    assert "model_id" in text
    assert "autonomy_level" in text


def test_save_default_config_does_not_overwrite(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text('model_id = "custom"\n')
    save_default_config()
    assert 'model_id = "custom"' in config_file.read_text()
