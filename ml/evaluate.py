"""Compare the frozen router with simpler options, using saved answers. Calls no model.

    uv run python -m ml.evaluate --split validation    # a rehearsal: prints, saves nothing
    uv run python -m ml.evaluate                       # the test set: writes artifacts/results.json

Nothing may be tuned after the test run. So if results.json was made with another router or other
answers, this program stops instead of quietly replacing it.
"""

import argparse
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import roc_auc_score

from app.core.settings import get_settings, load_models
from app.routing.checker import find_problem
from app.routing.embedding import sha256
from app.routing.features import count_options
from app.routing.trained import ROUTER_FILE, load_router
from ml.freeze import FOLDER, check_frozen
from ml.train import QUALITY_MARGIN, Answered, Floats

OUTPUT = Path("artifacts/results.json")
RESAMPLES = 10_000
MANY_OPTIONS = 5
LANGUAGES = {"en": "English", "hi": "Hindi", "hinglish": "Hinglish"}
Bools = np.ndarray[Any, np.dtype[np.bool_]]


@dataclass(frozen=True)
class System:
    """One way of choosing a model, with its result on every question."""

    label: str
    strong_first: Floats  # Chance of going straight to the strong model. 0 or 1, except random.
    escalated: Bools  # The cheap model answered first, then the strong model was asked.
    correct: Floats
    cost: Floats
    wait_ms: Floats


def make_system(
    data: Answered, label: str, strong_first: Floats, escalated: Bools | None = None
) -> System:
    again = np.zeros(len(strong_first), bool) if escalated is None else escalated
    wait = {
        role: np.array([float(r["latency_ms"]) for r in rows]) for role, rows in data.rows.items()
    }

    def mix(cheap: Floats, strong: Floats, both: Floats) -> Floats:
        return np.asarray(strong_first * strong + (1 - strong_first) * np.where(again, both, cheap))

    right, cost = data.correct, data.cost
    return System(
        label,
        strong_first,
        again,
        mix(right["cheap"], right["strong"], right["strong"]),
        mix(cost["cheap"], cost["strong"], cost["cheap"] + cost["strong"]),
        mix(wait["cheap"], wait["strong"], wait["cheap"] + wait["strong"]),
    )


def build_systems(
    data: Answered, p: Floats, threshold: float, length_limit: float
) -> dict[str, System]:
    n = len(data.questions)
    prompts = [q.prompt for q in data.questions]
    by_router = (p < threshold).astype(float)
    bad = np.array(
        [
            find_problem(text, row["text"], row["finish_reason"]) is not None
            for text, row in zip(prompts, data.rows["cheap"], strict=True)
        ]
    )
    rules = {
        "length_rule": np.array([float(len(text) > length_limit) for text in prompts]),
        "options_rule": np.array([float(count_options(text) >= MANY_OPTIONS) for text in prompts]),
    }
    return {
        "always_cheap": make_system(data, "Always 4B", np.zeros(n)),
        "always_strong": make_system(data, "Always 26B", np.ones(n)),
        "random": make_system(data, "Random, same share", np.full(n, by_router.mean())),
        "length_rule": make_system(data, "Length rule", rules["length_rule"]),
        "options_rule": make_system(data, "Option-count rule", rules["options_rule"]),
        "router": make_system(data, "Router", by_router),
        "router_checker": make_system(data, "Router + checker", by_router, bad & (by_router == 0)),
        "perfect": make_system(
            data, "Perfect choice (impossible in practice)", 1 - data.correct["cheap"]
        ),
    }


def resample(groups: list[str], times: int = RESAMPLES) -> Floats:
    """How often each question is drawn in each resample. Whole groups are drawn together."""
    _, index = np.unique(groups, return_inverse=True)
    count = int(index.max()) + 1
    draws = np.random.default_rng(0).multinomial(count, np.full(count, 1 / count), size=times)
    return np.asarray(draws[:, index], dtype=float)


def interval(values: Floats) -> list[float]:
    low, high = np.nanpercentile(values, [2.5, 97.5])
    return [round(float(low), 4), round(float(high), 4)]


def estimate(point: float, samples: Floats) -> dict[str, Any]:
    return {"value": round(point, 4), "ci95": interval(samples)}


def measure(system: System, strong: System, weights: Floats) -> dict[str, Any]:
    """Every sample uses the same drawn questions for both systems, so comparisons are paired."""
    total = weights.sum(axis=1)

    def mean(values: Floats) -> dict[str, Any]:
        return estimate(float(values.mean()), weights @ values / total)

    cost, strong_cost = weights @ system.cost, weights @ strong.cost
    return {
        "label": system.label,
        "accuracy": mean(system.correct),
        "accuracy_minus_always_strong": mean(system.correct - strong.correct),
        "cost_per_1000_usd": mean(system.cost * 1000),
        "saving_vs_always_strong": estimate(
            float(1 - system.cost.sum() / strong.cost.sum()), 1 - cost / strong_cost
        ),
        "share_answered_by_strong": round(
            float((system.strong_first + (1 - system.strong_first) * system.escalated).mean()), 4
        ),
        "escalation_rate": round(float(system.escalated.mean()), 4),
        "mean_wait_ms": round(float(system.wait_ms.mean())),
        # Random routing has an expected wait for each question, so it has no true median.
        "median_wait_ms": None
        if system.label.startswith("Random")
        else round(float(np.median(system.wait_ms))),
    }


def breakdown(data: Answered, systems: dict[str, System], weights: Floats) -> dict[str, Any]:
    kinds = {
        "language": [LANGUAGES[q.language] for q in data.questions],
        "type": [kind(q.type, q.difficulty) for q in data.questions],
    }
    result: dict[str, Any] = {}
    for name, labels in kinds.items():
        result[name] = {}
        for label in dict.fromkeys(labels):
            part = np.array([item == label for item in labels])
            inside = weights * part
            total = np.where(inside.sum(axis=1) == 0, np.nan, inside.sum(axis=1))
            strong = systems["always_strong"]
            result[name][label] = {"questions": int(part.sum())}
            for key, s in systems.items():
                with np.errstate(invalid="ignore", divide="ignore"):
                    saving = 1 - (inside @ s.cost) / (inside @ strong.cost)
                result[name][label][key] = {
                    "accuracy": estimate(float(s.correct[part].mean()), inside @ s.correct / total),
                    "saving_vs_always_strong": estimate(
                        float(1 - s.cost[part].sum() / strong.cost[part].sum()), saving
                    ),
                }
    return result


def kind(question_type: str, difficulty: str) -> str:
    return "hard exam" if difficulty == "hard" else question_type.replace("_", " ")


def by_everyday_share(
    data: Answered, systems: dict[str, System], weights: Floats
) -> list[dict[str, Any]]:
    """What the same answers would give if an app got more or fewer everyday questions."""
    hard = np.array([q.difficulty == "hard" for q in data.questions])
    rows = []
    for percent in range(0, 101, 10):
        share = percent / 100
        # Reweight so that everyday questions make up `share` of each sample.
        mixed = np.zeros_like(weights)
        point = np.zeros(len(hard))
        for part, size in ((~hard, share), (hard, 1 - share)):
            drawn = (weights * part).sum(axis=1, keepdims=True)
            mixed += size * weights * part / drawn
            point += size * part / part.sum()
        strong = systems["always_strong"].cost
        row: dict[str, Any] = {"everyday_percent": percent}
        for key, s in systems.items():
            row[key] = {
                "accuracy": estimate(float(point @ s.correct), mixed @ s.correct),
                "saving_vs_always_strong": estimate(
                    float(1 - point @ s.cost / (point @ strong)),
                    1 - (mixed @ s.cost) / (mixed @ strong),
                ),
            }
        rows.append(row)
    return rows


def against(name: str, systems: dict[str, System], weights: Floats) -> dict[str, Any]:
    """The live system minus one other option, question by question."""
    ours, other = systems["router_checker"], systems[name]
    total = weights.sum(axis=1)
    accuracy = ours.correct - other.correct
    cost = (ours.cost - other.cost) * 1000
    result = {
        "accuracy_difference": estimate(float(accuracy.mean()), weights @ accuracy / total),
        "cost_per_1000_difference_usd": estimate(float(cost.mean()), weights @ cost / total),
    }
    for entry in result.values():
        low, high = entry["ci95"]
        entry["clear"] = bool(low > 0 or high < 0)
    return result


def evaluate(split: str) -> dict[str, Any]:
    checksums = check_frozen()
    data = Answered({split})
    router = load_router()
    saved = json.loads(ROUTER_FILE.read_text(encoding="utf-8"))
    p = np.array([router.probability(q.prompt) for q in data.questions])
    systems = build_systems(data, p, router.threshold, saved["length_rule_max_characters"])
    weights = resample([q.group_id for q in data.questions])
    strong = systems["always_strong"]
    hard = np.array([q.difficulty == "hard" for q in data.questions])
    right = data.correct["cheap"]
    models = load_models(get_settings().models_file).models
    spec = models["strong"]
    waits = [r["latency_ms"] for r in data.rows["strong"]]
    return {
        "split": split,
        "evaluated_on": date.today().isoformat(),
        "questions": len(data.questions),
        "groups": len({q.group_id for q in data.questions}),
        "everyday_questions": int((~hard).sum()),
        "models": {role: m.name for role, m in models.items()},
        "router_version": router.version,
        "threshold": router.threshold,
        "length_rule_max_characters": saved["length_rule_max_characters"],
        "quality_margin": QUALITY_MARGIN,
        "cost_basis": "estimated at list price",
        "bootstrap_resamples": RESAMPLES,
        "data": {**checksums, "answers_sha256": sha256(FOLDER / "answers.jsonl")},
        "strong_answers_slower_than_live_limit": sum(
            w > spec.timeout_seconds * 1000 for w in waits
        ),
        "systems": {key: measure(s, strong, weights) for key, s in systems.items()},
        "router_checker_compared_with": {
            key: against(key, systems, weights)
            for key in ("always_cheap", "always_strong", "random", "length_rule", "options_rule")
        },
        "breakdown": breakdown(data, systems, weights),
        "by_everyday_share": by_everyday_share(data, systems, weights),
        "router_ranking": {
            "auc": round(float(roc_auc_score(right, p)), 3),
            "auc_within_everyday": round(float(roc_auc_score(right[~hard], p[~hard])), 3),
            "auc_within_hard": round(float(roc_auc_score(right[hard], p[hard])), 3),
            "brier": round(float(((p - right) ** 2).mean()), 4),
            "brier_always_average": round(float(right.var()), 4),
        },
    }


def show(results: dict[str, Any]) -> None:
    print(f"{results['split']}: {results['questions']} questions, {results['router_version']}")
    for s in results["systems"].values():
        print(
            f"{s['label']:40} right {s['accuracy']['value']:.1%} {s['accuracy']['ci95']}  "
            f"saving {s['saving_vs_always_strong']['value']:.1%} "
            f"{s['saving_vs_always_strong']['ci95']}  "
            f"strong {s['share_answered_by_strong']:.0%}  escalated {s['escalation_rate']:.1%}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the frozen router.")
    parser.add_argument("--split", choices=["validation", "test"], default="test")
    args = parser.parse_args()
    if args.split == "test" and OUTPUT.exists():
        before = json.loads(OUTPUT.read_text(encoding="utf-8"))
        same_answers = before["data"]["answers_sha256"] == sha256(FOLDER / "answers.jsonl")
        if before["router_version"] != load_router().version or not same_answers:
            raise SystemExit(
                "The test set was already used with another router or other answers. "
                "Explain the reason openly before replacing that result."
            )
    results = evaluate(args.split)
    show(results)
    if args.split == "test":
        text = json.dumps(results, indent=1, ensure_ascii=False) + "\n"
        OUTPUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"Saved {OUTPUT}")


if __name__ == "__main__":
    main()
