import uuid
from decimal import Decimal
from pathlib import Path

import fakeredis
import pytest
from pydantic import SecretStr, ValidationError

from app.core.metrics import Metrics
from app.core.settings import Settings, load_models
from app.providers.base import Usage
from app.services.cache import AnswerCache
from app.services.cost import cost_usd, worst_case_usd
from app.services.limits import to_units


def test_worst_case_covers_both_models_and_any_script() -> None:
    models = load_models(Path("config/models.yaml"))
    text = "भारत " * 100
    worst = worst_case_usd(models, [{"role": "user", "content": text}], 500)
    # Even one token for each letter, and the longest answer, must fit.
    real = sum(cost_usd(spec, Usage(len(text), 500)) for spec in models.models.values())
    assert worst > real


def test_amounts_round_up_so_small_costs_are_never_free() -> None:
    assert to_units(Decimal("0.000000001")) == 1
    assert to_units(Decimal(1)) == 100_000_000


def test_cache_name_changes_with_everything_that_matters() -> None:
    cache = AnswerCache(fakeredis.FakeAsyncRedis(), "secret", 60)
    key = uuid.uuid4()
    hi = [{"role": "user", "content": "hi"}]
    base = cache.name(key, "auto", hi, 100, ["m1", "r1"])
    assert base == cache.name(key, "auto", list(hi), 100, ["m1", "r1"])
    others = {
        cache.name(uuid.uuid4(), "auto", hi, 100, ["m1", "r1"]),
        cache.name(key, "strong", hi, 100, ["m1", "r1"]),
        cache.name(key, "auto", [{"role": "user", "content": "ho"}], 100, ["m1", "r1"]),
        cache.name(key, "auto", [{"role": "system", "content": "hi"}], 100, ["m1", "r1"]),
        cache.name(key, "auto", hi, 101, ["m1", "r1"]),
        cache.name(key, "auto", hi, 100, ["m2", "r1"]),
        cache.name(key, "auto", hi, 100, ["m1", "r2"]),
    }
    assert len(others) == 7
    assert base not in others


def test_metrics_use_the_prometheus_text_format() -> None:
    metrics = Metrics()
    metrics.add("rightmodel_requests_total", route="cheap", status="ok")
    metrics.add("rightmodel_requests_total", route="cheap", status="ok")
    metrics.observe_latency(0.07)
    metrics.observe_latency(9999)
    text = metrics.render()
    assert 'rightmodel_requests_total{route="cheap",status="ok"} 2' in text
    assert 'rightmodel_latency_seconds_bucket{le="0.05"} 0' in text
    assert 'rightmodel_latency_seconds_bucket{le="0.1"} 1' in text
    assert 'rightmodel_latency_seconds_bucket{le="+Inf"} 2' in text


def test_production_refuses_a_short_admin_key() -> None:
    with pytest.raises(ValidationError, match="ADMIN_KEY"):
        Settings(
            _env_file=None,
            app_env="production",
            provider_mode="real",
            hash_secret=SecretStr("x" * 40),
            admin_key=SecretStr("short"),
        )
