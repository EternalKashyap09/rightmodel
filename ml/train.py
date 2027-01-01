"""Train the router on the training questions, then pick its threshold on validation questions.

    uv run python -m ml.train

Uses saved answers only. It never reads an answer to a test question. Writes artifacts/router.json,
its checksum, and artifacts/training.json with every option that was compared.

Rules fixed before the first run:
- The target is 1 if the cheap model was right.
- Options are compared by 5-fold cross-validated log loss, with each group kept in one fold.
- A boosted-tree model replaces logistic regression only if it is better by more than one standard
  error. Otherwise the simpler model wins.
- Calibration is fitted on out-of-fold predictions, so never on questions the model had seen.
- The threshold is the cheapest one whose validation accuracy is within 2 points of always strong.
"""

import hashlib
import json
import platform
from datetime import date
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.core.settings import Role, get_settings, load_models
from app.providers.base import Usage
from app.routing.embedding import REVISION, Embedder, sha256
from app.routing.features import SIMPLE_FEATURES
from app.routing.trained import CHECKSUM_FILE, ROUTER_FILE, question_vector, sigmoid
from app.services.cost import cost_usd
from ml.collect import load_questions, read_rows
from ml.freeze import FOLDER, check_frozen
from ml.scoring import Question, is_correct

REPORT_FILE = Path("artifacts/training.json")
QUALITY_MARGIN = 0.02
PENALTIES = (1.0, 3.0, 10.0, 30.0, 100.0)
# There are 384 embedding numbers and only 9 simple features, so at equal weight the embedding
# drowns them out. Weight 0 means simple features only.
EMBEDDING_WEIGHTS = (0.0, 0.1, 0.2, 0.3, 1.0)
N_SIMPLE = len(SIMPLE_FEATURES)
Floats = NDArray[np.float64]


class Answered:
    """Questions with both saved answers, scored and priced, for the chosen splits only."""

    def __init__(self, splits: set[str]) -> None:
        models = load_models(get_settings().models_file)
        self.questions: list[Question] = [
            q for q in load_questions(FOLDER) if q.split is not None and q.split in splits
        ]
        wanted = {q.id for q in self.questions}
        names = {spec.name: role for role, spec in models.models.items()}
        rows: dict[tuple[Role, str], dict[str, Any]] = {
            (names[row["model"]], row["question_id"]): row
            for row in read_rows(FOLDER / "answers.jsonl")
            if row["question_id"] in wanted
        }
        self.rows = {role: [rows[role, q.id] for q in self.questions] for role in models.models}
        self.correct = {
            role: np.array(
                [is_correct(q, r["text"]) for q, r in zip(self.questions, mine, strict=True)]
            ).astype(float)
            for role, mine in self.rows.items()
        }
        self.cost = {
            role: np.array(
                [
                    float(
                        cost_usd(
                            models.models[role], Usage(r["prompt_tokens"], r["completion_tokens"])
                        )
                    )
                    for r in mine
                ]
            )
            for role, mine in self.rows.items()
        }


def log_loss(y: Floats, p: Floats) -> Floats:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.asarray(-(y * np.log(p) + (1 - y) * np.log(1 - p)))


def out_of_fold(model: Any, x: Floats, y: Floats, groups: list[str]) -> Floats:
    """Each question is scored by a model that never saw it or its group."""
    p = np.zeros(len(y))
    for fit, held in GroupKFold(5, shuffle=True, random_state=0).split(x, y, groups):
        p[held] = clone(model).fit(x[fit], y[fit]).predict_proba(x[held])[:, 1]
    return p


def choose_threshold(
    score: Floats, cheap_ok: Floats, strong_ok: Floats, cheap_cost: Floats, strong_cost: Floats
) -> float:
    """Cheap is used when score >= threshold. Returns the cheapest threshold that is good enough.

    The threshold sits halfway between two neighbouring scores. Above every score means that the
    strong model answers everything, which always qualifies.
    """
    ordered = np.unique(score)
    middles = (ordered[:-1] + ordered[1:]) / 2
    options = [float(ordered[-1]) + 1e-9, *map(float, middles[::-1]), float(ordered[0])]
    target = strong_ok.mean() - QUALITY_MARGIN - 1e-9
    best, best_cost = options[0], Decimal("Infinity")
    for threshold in options:
        use_cheap = score >= threshold
        cost = Decimal(float(np.where(use_cheap, cheap_cost, strong_cost).sum()))
        if np.where(use_cheap, cheap_ok, strong_ok).mean() >= target and cost < best_cost:
            best, best_cost = threshold, cost
    return best


class Weighted(StandardScaler):  # type: ignore[misc]
    """Puts every input on the same scale, then shrinks the embedding part."""

    def __init__(self, embedding_weight: float = 1.0) -> None:
        super().__init__()
        self.embedding_weight = embedding_weight

    def transform(self, X: Floats, copy: bool | None = None) -> Floats:
        return np.asarray(super().transform(X, copy) * self.weights(X.shape[1]))

    def weights(self, size: int) -> Floats:
        return np.where(np.arange(size) < N_SIMPLE, 1.0, self.embedding_weight)


def logistic(embedding_weight: float, penalty: float) -> Any:
    return make_pipeline(
        Weighted(embedding_weight), LogisticRegression(alpha=penalty, max_iter=5000)
    )


def main() -> None:
    data_checksums = check_frozen()
    train, validation = Answered({"train"}), Answered({"validation"})
    embedder = Embedder()
    x = np.array([question_vector(q.prompt, embedder) for q in train.questions])
    y = train.correct["cheap"]
    groups = [q.group_id for q in train.questions]

    base_rate = np.full(len(y), y.mean())
    compared: list[dict[str, Any]] = [
        {"model": "no router: always the average", "log_loss": float(log_loss(y, base_rate).mean())}
    ]
    predictions: dict[str, Floats] = {}
    candidates: dict[str, Any] = {
        f"logistic, embedding weight {weight}, penalty {penalty}": logistic(weight, penalty)
        for weight in EMBEDDING_WEIGHTS
        for penalty in PENALTIES
    }
    candidates["boosted trees"] = HistGradientBoostingClassifier(
        max_iter=60, learning_rate=0.05, max_leaf_nodes=6, l2_regularization=1.0, random_state=0
    )
    for name, model in candidates.items():
        p = predictions[name] = out_of_fold(model, x, y, groups)
        losses = log_loss(y, p)
        compared.append(
            {
                "model": name,
                "log_loss": float(losses.mean()),
                "standard_error": float(losses.std(ddof=1) / np.sqrt(len(y))),
                "auc": float(roc_auc_score(y, p)),
            }
        )
    fitted = compared[1:]
    linear = min((c for c in fitted if c["model"].startswith("logistic")), key=_loss)
    trees = fitted[-1]
    gain = log_loss(y, predictions[linear["model"]]) - log_loss(y, predictions[trees["model"]])
    if gain.mean() > gain.std(ddof=1) / np.sqrt(len(y)):
        raise SystemExit("Boosted trees are clearly better. The router file must support them.")

    chosen = linear["model"]
    scaler, classifier = (step for _, step in candidates[chosen].fit(x, y).steps)
    held_out = predictions[chosen]
    scores = np.log(held_out / (1 - held_out)).reshape(-1, 1)
    calibration = LogisticRegression(C=1e6).fit(scores, y)
    slope, offset = float(calibration.coef_[0, 0]), float(calibration.intercept_[0])

    weights = classifier.coef_[0] * scaler.weights(x.shape[1])
    vx = np.array([question_vector(q.prompt, embedder) for q in validation.questions])
    raw = (vx - scaler.mean_) / scaler.scale_ @ weights + classifier.intercept_[0]
    p_validation = np.array([sigmoid(slope * r + offset) for r in raw])
    threshold = choose_threshold(
        p_validation,
        validation.correct["cheap"],
        validation.correct["strong"],
        validation.cost["cheap"],
        validation.cost["strong"],
    )
    lengths = np.array([float(len(q.prompt)) for q in validation.questions])
    # Shorter questions go to the cheap model, so the score is the negative length.
    length_limit = -choose_threshold(
        -lengths,
        validation.correct["cheap"],
        validation.correct["strong"],
        validation.cost["cheap"],
        validation.cost["strong"],
    )

    saved: dict[str, Any] = {
        "trained_on": date.today().isoformat(),
        "model": chosen,
        "simple_features": list(SIMPLE_FEATURES),
        "embedding_revision": REVISION,
        "threshold": threshold,
        "length_rule_max_characters": length_limit,
        "calibration": {"slope": slope, "offset": offset},
        "intercept": float(classifier.intercept_[0]),
        "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "weights": weights.tolist(),
        "data": {**data_checksums, "answers_sha256": sha256(FOLDER / "answers.jsonl")},
        "libraries": {
            "python": platform.python_version(),
            **{name: version(name) for name in ("scikit-learn", "numpy", "onnxruntime")},
        },
    }
    # The version names the content, so two different routers never share one. The date is left
    # out, so that training again on another day gives the same version.
    content = {key: value for key, value in saved.items() if key != "trained_on"}
    digest = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    saved = {"version": f"router-{digest[:10]}", **saved}
    ROUTER_FILE.write_text(json.dumps(saved, indent=1) + "\n", encoding="utf-8", newline="\n")
    CHECKSUM_FILE.write_text(sha256(ROUTER_FILE) + "\n", encoding="utf-8", newline="\n")

    use_cheap = p_validation >= threshold
    report = {
        "router_version": saved["version"],
        "train_questions": len(y),
        "cheap_right_in_train": int(y.sum()),
        "compared": compared,
        "chosen": chosen,
        "threshold": threshold,
        "length_rule_max_characters": length_limit,
        "validation": {
            "questions": len(validation.questions),
            "sent_to_cheap": int(use_cheap.sum()),
            "router_right": int(
                np.where(use_cheap, validation.correct["cheap"], validation.correct["strong"]).sum()
            ),
            "strong_right": int(validation.correct["strong"].sum()),
            "cheap_right": int(validation.correct["cheap"].sum()),
            "length_rule_sent_to_cheap": int((lengths <= length_limit).sum()),
        },
    }
    REPORT_FILE.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=1))


def _loss(entry: dict[str, Any]) -> float:
    return float(entry["log_loss"])


if __name__ == "__main__":
    main()
