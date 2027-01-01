"""The trained router: predicts how likely the cheap model is to answer correctly.

`ml/train.py` writes the router as plain numbers in JSON. Loading it runs no stored code, unlike
a pickle file, and the live app does not need scikit-learn.
"""

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from app.routing.embedding import REVISION, Embedder, Vector, sha256
from app.routing.features import SIMPLE_FEATURES, simple_features
from app.routing.policy import Decision

ROUTER_FILE = Path("artifacts/router.json")
CHECKSUM_FILE = Path("artifacts/router.sha256")


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-max(-500.0, min(500.0, x))))


class TrainedRouter:
    def __init__(self, saved: dict[str, Any], embedder: Embedder) -> None:
        if tuple(saved["simple_features"]) != SIMPLE_FEATURES:
            raise ValueError("the router was trained with different features")
        if saved["embedding_revision"] != REVISION:
            raise ValueError("the router was trained with a different embedding model")
        self.version: str = saved["version"]
        self.threshold: float = saved["threshold"]
        self._mean = np.array(saved["mean"])
        self._scale = np.array(saved["scale"])
        self._weights = np.array(saved["weights"])
        self._intercept: float = saved["intercept"]
        self._slope: float = saved["calibration"]["slope"]
        self._offset: float = saved["calibration"]["offset"]
        self._embedder = embedder

    def probability(self, question: str) -> float:
        """The calibrated probability that the cheap model answers correctly."""
        x = question_vector(question, self._embedder)
        score = float((x - self._mean) / self._scale @ self._weights) + self._intercept
        return sigmoid(self._slope * score + self._offset)

    def decide(self, question: str) -> Decision:
        p = self.probability(question)
        if p >= self.threshold:
            return Decision("cheap", "router_cheap_likely_ok", p)
        return Decision("strong", "router_cheap_may_fail", p)


def question_vector(question: str, embedder: Embedder) -> Vector:
    return np.concatenate([simple_features(question), embedder.embed(question)])


def load_router(
    file: Path = ROUTER_FILE, checksum_file: Path = CHECKSUM_FILE, embedder: Embedder | None = None
) -> TrainedRouter:
    expected = checksum_file.read_text(encoding="utf-8").strip()
    if sha256(file) != expected:
        raise ValueError("the router file does not match its checksum")
    return TrainedRouter(json.loads(file.read_text(encoding="utf-8")), embedder or Embedder())
