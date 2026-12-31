"""Score a pilot: uv run python -m ml.pilot_report data/pilot_hard"""

import argparse
import json
import math
import statistics
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.settings import get_settings, load_models
from app.providers.base import Usage
from app.services.cost import cost_usd
from ml.collect import load_questions, read_rows
from ml.scoring import is_correct


def wilson(correct: int, total: int) -> tuple[float, float]:
    """95% confidence interval for a proportion. Works for small samples."""
    if total == 0:
        return (0.0, 1.0)
    z = 1.96
    p = correct / total
    middle = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return (round((middle - spread) / scale, 3), round((middle + spread) / scale, 3))


def accuracy(marks: list[bool]) -> dict[str, Any]:
    return {"correct": sum(marks), "answered": len(marks), "ci95": wilson(sum(marks), len(marks))}


def build(folder: Path) -> dict[str, Any]:
    questions = {q.id: q for q in load_questions(folder)}
    models = load_models(get_settings().models_file)
    failures = read_rows(folder / "failures.jsonl")
    marks: dict[str, dict[str, bool]] = {}
    report: dict[str, Any] = {"questions": len(questions), "models": {}}
    for role, spec in models.models.items():
        rows = {
            r["question_id"]: r
            for r in read_rows(folder / "answers.jsonl")
            if r["role"] == role and r["model"] == spec.name
        }
        mark = {i: is_correct(questions[i], r["text"]) for i, r in rows.items()}
        marks[role] = mark

        def split(field: str, mark: dict[str, bool] = mark) -> dict[str, Any]:
            values = dict.fromkeys(getattr(q, field) for q in questions.values())
            return {
                v: accuracy([ok for i, ok in mark.items() if getattr(questions[i], field) == v])
                for v in values
            }

        speed = sorted(r["latency_ms"] for r in rows.values())
        cost = sum(
            (
                cost_usd(spec, Usage(r["prompt_tokens"], r["completion_tokens"]))
                for r in rows.values()
            ),
            Decimal(0),
        )
        mine = [f for f in failures if f["role"] == role and f["model"] == spec.name]
        report["models"][role] = {
            "name": spec.name,
            "overall": accuracy(list(mark.values())),
            "by_language": split("language"),
            "by_difficulty": split("difficulty"),
            "by_type": split("type"),
            "by_subject": split("subject"),
            "unanswered": len(questions) - len(rows),
            "failed_attempts": dict(Counter(f"{f['kind']} {f['detail']}" for f in mine)),
            "cut_off": sum(r["finish_reason"] == "length" for r in rows.values()),
            "empty": sum(not r["text"].strip() for r in rows.values()),
            "latency_ms": {
                "median": round(statistics.median(speed)) if speed else None,
                "p95": speed[math.ceil(0.95 * len(speed)) - 1] if speed else None,
                "max": speed[-1] if speed else None,
            },
            "mean_completion_tokens": (
                round(statistics.mean(r["completion_tokens"] for r in rows.values()))
                if rows
                else None
            ),
            "estimated_cost_usd_list_price": float(cost),
            "wrong": sorted(i for i, ok in mark.items() if not ok),
        }
    both = marks["cheap"].keys() & marks["strong"].keys()
    pairs = Counter((marks["cheap"][i], marks["strong"][i]) for i in both)
    report["paired"] = {
        "both_right": pairs[True, True],
        "only_strong_right": pairs[False, True],
        "only_cheap_right": pairs[True, False],
        "both_wrong": pairs[False, False],
    }
    return report


def show(report: dict[str, Any]) -> None:
    for role, m in report["models"].items():
        print(f"\n{role}: {m['name']}")
        for title in ("overall", "by_language", "by_difficulty", "by_type", "by_subject"):
            groups = {"overall": m[title]} if title == "overall" else m[title]
            for name, a in groups.items():
                low, high = a["ci95"]
                print(
                    f"  {name:16} {a['correct']:>3}/{a['answered']:<3} 95% CI {low:.0%}-{high:.0%}"
                )
        for key in ("unanswered", "failed_attempts", "cut_off", "empty", "latency_ms"):
            print(f"  {key}: {m[key]}")
        print(f"  mean output tokens: {m['mean_completion_tokens']}")
        print(f"  cost at list price: ${m['estimated_cost_usd_list_price']:.5f}")
        print(f"  wrong: {', '.join(m['wrong']) or 'none'}")
    print(f"\npaired: {report['paired']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Score a pilot folder.")
    parser.add_argument("folder", type=Path)
    folder: Path = parser.parse_args().folder
    report = build(folder)
    output = Path("artifacts") / f"{folder.name}.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    show(report)


if __name__ == "__main__":
    main()
