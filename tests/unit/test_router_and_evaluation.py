"""The trained router, threshold choice and evaluation arithmetic. No model download is needed."""

import json
from pathlib import Path
from typing import cast

import numpy as np
import pytest

from app.routing.embedding import REVISION, Embedder, Vector
from app.routing.features import SIMPLE_FEATURES, count_options, simple_features
from app.routing.trained import CHECKSUM_FILE, ROUTER_FILE, TrainedRouter, load_router
from ml.evaluate import System, estimate, measure, resample
from ml.train import Answered, choose_threshold


class FakeEmbedder:
    def embed(self, text: str) -> Vector:
        return np.full(384, 0.05)


FAKE = cast(Embedder, FakeEmbedder())


def test_saved_router_loads_and_gives_a_probability() -> None:
    router = load_router(embedder=FAKE)
    decision = router.decide("What is the capital of India?")
    assert decision.p_cheap_ok is not None and 0 < decision.p_cheap_ok < 1
    assert (decision.route == "cheap") == (decision.p_cheap_ok >= router.threshold)


def test_changed_router_file_is_refused(tmp_path: Path) -> None:
    changed = tmp_path / "router.json"
    changed.write_text(ROUTER_FILE.read_text(encoding="utf-8").replace("0.", "1.", 1), "utf-8")
    with pytest.raises(ValueError, match="checksum"):
        load_router(changed, CHECKSUM_FILE, FAKE)


@pytest.mark.parametrize("field", ["simple_features", "embedding_revision"])
def test_router_made_for_other_inputs_is_refused(field: str) -> None:
    saved = json.loads(ROUTER_FILE.read_text(encoding="utf-8"))
    assert saved["embedding_revision"] == REVISION
    with pytest.raises(ValueError, match="different"):
        TrainedRouter({**saved, field: ["other"]}, FAKE)


def test_simple_features() -> None:
    text = "Kitna hoga 12 + 30 ka total?\nA) 42\nB) 43"
    found = dict(zip(SIMPLE_FEATURES, simple_features(text), strict=True))
    assert found["has_options"] == found["asks_for_quantity"] == found["is_hinglish"] == 1
    assert found["wants_json"] == found["is_hindi"] == 0
    assert count_options(text) == 2
    assert len(simple_features("")) == len(SIMPLE_FEATURES)


def test_threshold_is_the_cheapest_that_keeps_quality() -> None:
    score = np.array([0.9, 0.8, 0.7, 0.6])
    strong_ok, strong_cost = np.ones(4), np.full(4, 10.0)
    cheap_cost = np.ones(4)
    cheap_ok = np.array([1.0, 1.0, 0.0, 1.0])
    # Sending the third question to the cheap model would cost quality, so it stops before it.
    threshold = choose_threshold(score, cheap_ok, strong_ok, cheap_cost, strong_cost)
    assert threshold == pytest.approx(0.75)
    # If even the best-looking question fails, nothing goes to the cheap model.
    threshold = choose_threshold(score, np.zeros(4), strong_ok, cheap_cost, strong_cost)
    assert not (score >= threshold).any()
    # If the cheap model is always right, everything does.
    threshold = choose_threshold(score, np.ones(4), strong_ok, cheap_cost, strong_cost)
    assert (score >= threshold).all()


def test_cost_counts_both_calls_after_an_escalation() -> None:
    from ml.evaluate import make_system

    data = Answered.__new__(Answered)
    data.rows = {"cheap": [{"latency_ms": 100}] * 3, "strong": [{"latency_ms": 1000}] * 3}
    data.correct = {"cheap": np.array([1.0, 0.0, 0.0]), "strong": np.ones(3)}
    data.cost = {"cheap": np.ones(3), "strong": np.full(3, 10.0)}
    system = make_system(data, "x", np.array([0.0, 0.0, 1.0]), np.array([False, True, False]))
    assert system.cost.tolist() == [1, 11, 10]
    assert system.correct.tolist() == [1, 1, 1]
    assert system.wait_ms.tolist() == [100, 1100, 1000]
    everyone = make_system(data, "strong", np.ones(3))
    found = measure(system, everyone, resample(["a", "b", "c"], 200))
    assert found["saving_vs_always_strong"]["value"] == pytest.approx(1 - 22 / 30, abs=1e-4)
    assert found["share_answered_by_strong"] == pytest.approx(2 / 3, abs=1e-4)


def test_resampling_keeps_groups_together() -> None:
    weights = resample(["a", "a", "b", "c"], 500)
    assert (weights[:, 0] == weights[:, 1]).all()
    assert (weights[:, 0] + weights[:, 2] + weights[:, 3] == 3).all()


def test_interval_surrounds_the_mean() -> None:
    values = np.random.default_rng(1).normal(5, 1, 400)
    weights = resample([str(i) for i in range(400)], 1000)
    found = estimate(float(values.mean()), weights @ values / 400)
    assert found["ci95"][0] < found["value"] < found["ci95"][1]
    assert found["ci95"][1] - found["ci95"][0] == pytest.approx(4 * 1 / 20, rel=0.2)


def test_same_system_never_differs_from_itself() -> None:
    values = np.array([1.0, 0.0, 1.0])
    system = System("x", np.ones(3), np.zeros(3, bool), values, values + 1, values)
    found = measure(system, system, resample(["a", "b", "c"], 100))
    assert found["accuracy_minus_always_strong"] == {"value": 0, "ci95": [0, 0]}
