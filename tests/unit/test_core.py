import json
import logging
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.core.logging import JsonFormatter, request_id_var
from app.core.security import keyed_hash, new_api_key
from app.core.settings import Settings, load_models
from app.main import build_providers
from app.providers.base import Usage
from app.services.cost import cost_usd, estimate_tokens


def test_production_refuses_dev_secret_and_fake_provider() -> None:
    with pytest.raises(ValidationError, match="HASH_SECRET"):
        Settings(_env_file=None, app_env="production", provider_mode="real")
    with pytest.raises(ValidationError, match="PROVIDER_MODE"):
        Settings(_env_file=None, app_env="production", hash_secret=SecretStr("x" * 40))


def test_settings_do_not_reveal_secrets_when_printed() -> None:
    assert "topsecret" not in repr(Settings(_env_file=None, groq_api_key=SecretStr("topsecret")))


def test_every_model_key_variable_exists_in_settings() -> None:
    settings = Settings(_env_file=None)
    for spec in load_models(Path("config/models.yaml")).models.values():
        assert settings.provider_key(spec.api_key_env) == ""
    with pytest.raises(ValueError, match="unknown key variable"):
        settings.provider_key("DATABASE_URL")


async def test_real_mode_needs_no_key_except_gemini(caplog: pytest.LogCaptureFixture) -> None:
    models = load_models(Path("config/models.yaml"))
    assert {spec.api_key_env for spec in models.models.values()} <= {"GEMINI_API_KEY", None}
    settings = Settings(_env_file=None, provider_mode="real", gemini_api_key=SecretStr("k"))
    providers = build_providers(settings, models)
    assert set(providers) == {"cheap", "strong"}
    assert "provider key missing" not in caplog.text
    for provider in providers.values():
        await provider.close()


def test_api_keys_are_unique_and_hashes_depend_on_secret_and_purpose() -> None:
    key = new_api_key()
    assert key != new_api_key()
    assert len(key) > 40
    base = keyed_hash("s", "api_key", key)
    assert base == keyed_hash("s", "api_key", key)
    assert base != keyed_hash("other", "api_key", key)
    assert base != keyed_hash("s", "prompt", key)


def test_cost_uses_list_price_per_million() -> None:
    cheap = load_models(Path("config/models.yaml")).models["cheap"]
    expected = cheap.input_usd_per_million + 2 * cheap.output_usd_per_million
    assert cost_usd(cheap, Usage(1_000_000, 2_000_000)) == expected
    assert cost_usd(cheap, Usage(0, 0)) == Decimal(0)


def test_token_estimate_counts_hindi_as_denser_than_english() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 8) == 2
    assert estimate_tokens("क" * 8) == 4


def test_log_line_is_json_with_request_id_and_no_exception_text() -> None:
    token = request_id_var.set("req-1")
    try:
        raise ValueError("private question text")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, "f", 1, "failed", None, sys.exc_info())
    line = JsonFormatter().format(record)
    request_id_var.reset(token)
    entry = json.loads(line)
    assert entry["request_id"] == "req-1"
    assert entry["exception"] == "ValueError"
    assert "private question text" not in line
