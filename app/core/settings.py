"""Settings from environment variables, and the model list from config/models.yaml."""

from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_HASH_SECRET = "dev-only-change-me"  # noqa: S105 - placeholder, refused in production

Role = Literal["cheap", "strong"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "production"] = "development"
    log_level: str = "INFO"
    provider_mode: Literal["fake", "real"] = "fake"
    gemini_api_key: SecretStr = SecretStr("")
    groq_api_key: SecretStr = SecretStr("")  # Optional: no model in models.yaml uses it now.
    hash_secret: SecretStr = SecretStr(DEV_HASH_SECRET)
    database_url: str = "postgresql+asyncpg://rightmodel:rightmodel@localhost:5432/rightmodel"
    redis_url: str = "redis://localhost:6379/0"
    models_file: Path = Path("config/models.yaml")

    @model_validator(mode="after")
    def refuse_unsafe_production(self) -> Self:
        if self.app_env == "production":
            secret = self.hash_secret.get_secret_value()
            if secret == DEV_HASH_SECRET or len(secret) < 32:
                raise ValueError("HASH_SECRET must be a random value of 32+ characters")
            if self.provider_mode == "fake":
                raise ValueError("PROVIDER_MODE must be 'real' in production")
        return self

    def provider_key(self, env_name: str | None) -> str:
        """Return the provider key held in the variable that models.yaml names."""
        if env_name is None:
            return ""
        value = getattr(self, env_name.lower(), None)
        if not isinstance(value, SecretStr):
            raise ValueError(f"models.yaml names an unknown key variable: {env_name}")
        return value.get_secret_value()


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    base_url: str
    api_key_env: str | None  # None for a local server that needs no key.
    input_usd_per_million: Decimal = Field(ge=0)
    output_usd_per_million: Decimal = Field(ge=0)
    price_source: str
    price_checked_on: date
    free_requests_per_minute: int | None = Field(default=None, gt=0)
    free_tokens_per_minute: int | None = Field(default=None, gt=0)
    free_requests_per_day: int | None = Field(default=None, gt=0)
    parallel_calls: int = Field(default=3, gt=0)
    timeout_seconds: float = Field(gt=0)
    max_tokens_field: Literal["max_tokens", "max_completion_tokens"]
    extra_params: dict[str, str] = {}


class ModelsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    models: dict[Role, ModelSpec]

    @model_validator(mode="after")
    def need_both_roles(self) -> Self:
        if set(self.models) != {"cheap", "strong"}:
            raise ValueError("models.yaml must define exactly one cheap and one strong model")
        return self


def load_models(path: Path) -> ModelsConfig:
    return ModelsConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


@lru_cache
def get_settings() -> Settings:
    return Settings()
