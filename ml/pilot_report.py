"""Compare the two configured models on both pilots.

    uv run python -m ml.pilot_report

"Different questions" counts a question once, however many languages it was asked in.
"""

import json
import math
import statistics
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.settings import ModelsConfig, get_settings, load_models
from app.providers.base import Usage
from app.services.cost import cost_usd
from ml.collect import load_questions, read_rows
from ml.scoring import Question, is_correct

FOLDERS = {"easy": Path("data/pilot"), "hard": Path("data/pilot_hard")}
OUTPUT = Path("artifacts/pilot_comparison.json")
# Flagged after reading other models' answers, and before Gemma 3 4B answered. See PROGRESS.md.
DOUBTFUL = frozenset({"mmlu-pro-1050", "mmlu-pro-10028", "mmlu-pro-11815"})
Rows = dict[tuple[str, str], dict[str, Any]]  # (model, question ID) -> saved answer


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


def groups_won(
    questions: list[Question], winner: dict[str, bool], loser: dict[str, bool]
) -> Counter[str]:
    """For each question, in how many languages only `winner` was right."""
    return Counter(
        q.group_id for q in questions if winner.get(q.id) is True and loser.get(q.id) is False
    )


def compare(
    questions: list[Question], rows: Rows, failures: list[dict[str, Any]], models: ModelsConfig
) -> dict[str, Any]:
    ids = {q.id for q in questions}
    result: dict[str, Any] = {
        "questions": len(questions),
        "different_questions": len({q.group_id for q in questions}),
        "models": {},
    }
    marks: dict[str, dict[str, bool]] = {}
    for role, spec in models.models.items():
        mine = {q.id: rows[spec.name, q.id] for q in questions if (spec.name, q.id) in rows}
        mark = {q.id: is_correct(q, mine[q.id]["text"]) for q in questions if q.id in mine}
        marks[role] = mark
        costs = [
            cost_usd(spec, Usage(r["prompt_tokens"], r["completion_tokens"])) for r in mine.values()
        ]
        speed = sorted(r["latency_ms"] for r in mine.values())
        tokens = [r["completion_tokens"] for r in mine.values()]
        result["models"][role] = {
            "name": spec.name,
            "overall": accuracy(list(mark.values())),
            "by_language": {
                language: accuracy(
                    [mark[q.id] for q in questions if q.language == language and q.id in mark]
                )
                for language in ("en", "hi", "hinglish")
            },
            "unanswered": len(questions) - len(mine),
            "failed_attempts": dict(
                Counter(
                    f"{f['kind']} {f['detail']}"
                    for f in failures
                    if f["model"] == spec.name and f["question_id"] in ids
                )
            ),
            "cut_off": sum(r["finish_reason"] == "length" for r in mine.values()),
            "mean_cost_usd": float(sum(costs, Decimal(0)) / len(costs)) if costs else None,
            "mean_output_tokens": round(statistics.mean(tokens)) if tokens else None,
            "latency_ms": {
                "median": round(statistics.median(speed)) if speed else None,
                "p95": speed[math.ceil(0.95 * len(speed)) - 1] if speed else None,
            },
        }
    for name, winner, loser in (("strong", "strong", "cheap"), ("cheap", "cheap", "strong")):
        won = groups_won(questions, marks[winner], marks[loser])
        result[f"different_questions_only_{name}_right"] = {
            "in_at_least_1_language": len(won),
            "in_at_least_2_languages": sum(n >= 2 for n in won.values()),
            "groups": dict(won),
        }
    return result


def perfect_choice(questions: list[Question], rows: Rows, models: ModelsConfig) -> dict[str, Any]:
    """Cost if we always knew when the cheap model is right: an upper limit, not achievable."""
    cheap, strong = models.models["cheap"], models.models["strong"]
    always_strong = perfect = Decimal(0)
    sent_cheap = compared = 0
    for q in questions:
        a, b = rows.get((cheap.name, q.id)), rows.get((strong.name, q.id))
        if a is None or b is None:
            continue
        compared += 1
        strong_cost = cost_usd(strong, Usage(b["prompt_tokens"], b["completion_tokens"]))
        use_cheap = is_correct(q, a["text"])
        sent_cheap += use_cheap
        always_strong += strong_cost
        perfect += (
            cost_usd(cheap, Usage(a["prompt_tokens"], a["completion_tokens"]))
            if use_cheap
            else strong_cost
        )
    return {
        "questions": compared,
        "sent_to_cheap": sent_cheap,
        "always_strong_usd": float(always_strong),
        "perfect_choice_usd": float(perfect),
        "saving": round(float(1 - perfect / always_strong), 3) if always_strong else None,
    }


def build(models: ModelsConfig) -> dict[str, Any]:
    questions: dict[str, list[Question]] = {}
    rows: Rows = {}
    failures: list[dict[str, Any]] = []
    for name, folder in FOLDERS.items():
        questions[name] = load_questions(folder)
        for row in read_rows(folder / "answers.jsonl"):
            rows[row["model"], row["question_id"]] = row
        failures += read_rows(folder / "failures.jsonl")
    questions["both"] = questions["easy"] + questions["hard"]
    sets: dict[str, list[Question]] = {}
    for name, items in questions.items():
        sets[name] = items
        kept = [q for q in items if q.group_id not in DOUBTFUL]
        if len(kept) < len(items):
            sets[f"{name}_without_doubtful"] = kept
    report = {}
    for name, items in sets.items():
        report[name] = compare(items, rows, failures, models)
        report[name]["perfect_choice_upper_limit"] = perfect_choice(items, rows, models)
    return report


def show(report: dict[str, Any]) -> None:
    for name, part in report.items():
        print(f"\n=== {name}: {part['questions']} ({part['different_questions']} different)")
        for role, m in part["models"].items():
            cells = [
                f"{key} {a['correct']}/{a['answered']} [{a['ci95'][0]:.0%}-{a['ci95'][1]:.0%}]"
                for key, a in {"all": m["overall"], **m["by_language"]}.items()
            ]
            print(f"{role} {m['name']}: {'  '.join(cells)}")
            print(
                f"   cost ${m['mean_cost_usd']:.6f}  output tokens {m['mean_output_tokens']}  "
                f"latency {m['latency_ms']}  unanswered {m['unanswered']}  "
                f"cut off {m['cut_off']}  failed tries {m['failed_attempts']}"
            )
        for side in ("strong", "cheap"):
            print(f"only {side} right: {part[f'different_questions_only_{side}_right']}")
        print(f"perfect choice: {part['perfect_choice_upper_limit']}")


def main() -> None:
    report = build(load_models(get_settings().models_file))
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    show(report)


if __name__ == "__main__":
    main()
