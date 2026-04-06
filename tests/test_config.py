from elmsley.config import ElmsleyConfig, load_config, save_default_config


def test_load_config_defaults(tmp_config):
    config = load_config()
    assert config.model_id == "mlx-community/Qwen3-8B-4bit"
    assert config.autonomy_level == "medium"
    assert config.cloud_fallback is False
    assert config.max_iterations == 10


def test_load_config_from_file(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text(
        'model_id = "custom-model"\n'
        'autonomy_level = "high"\n'
        'cloud_fallback = true\n'
    )
    config = load_config()
    assert config.model_id == "custom-model"
    assert config.autonomy_level == "high"
    assert config.cloud_fallback is True


def test_load_config_ignores_unknown_keys(tmp_config):
    config_file = tmp_config / "config.toml"
    config_file.write_text('unknown_key = "value"\n')
    config = load_config()
    assert config == ElmsleyConfig()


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


class TestVisionModelConfig:
    def test_default_vision_model_id(self) -> None:
        from elmsley.config import ElmsleyConfig

        config = ElmsleyConfig()
        assert config.vision_model_id == "mlx-community/moondream2"
