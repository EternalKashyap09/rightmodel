"""Build data/pilot_hard: a random sample of MMLU-Pro in English, Hindi and Hinglish.

    uv run python -m ml.build_hard_pilot

The sample depends only on the seed and the rules below. The Hindi and Hinglish versions come
from data/pilot_hard/translations.json, written before any model had answered.
"""

import json
import random
from pathlib import Path
from typing import Any

import httpx
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from ml.scoring import Language, Question

FOLDER = Path("data/pilot_hard")
RAW = Path("data/raw/mmlu_pro.parquet")
REVISION = "b189ec765a"
URL = (
    f"https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/resolve/{REVISION}"
    "/data/test-00000-of-00001.parquet"
)
PER_CATEGORY = {
    "math": 4,
    "physics": 4,
    "chemistry": 3,
    "engineering": 2,
    "computer science": 2,
    "business": 2,
    "economics": 1,
    "law": 1,
    "biology": 1,
}
MAX_CHARS = 450  # Question and options together, so that translations can be checked by hand.
SEED = 20270101
# Corrections to the English text, with a new ID so that answers to the old wording are not reused.
# "- 80°F" could be read as "80°F after a dash".
CORRECTED = {"11815": ("at - 80°F", "at minus 80°F (-80°F)")}
LETTERS = "ABCDEFGHIJ"
TAIL: dict[Language, str] = {
    "en": "End with one line in this form: Answer: <letter>",
    "hi": "अंत में एक पंक्ति इस रूप में लिखें: Answer: <अक्षर>",
    "hinglish": "End mein ek line is form mein likho: Answer: <letter>",
}
Row = dict[str, Any]


def load_rows() -> list[Row]:
    if not RAW.exists():
        RAW.parent.mkdir(parents=True, exist_ok=True)
        response = httpx.get(URL, follow_redirects=True, timeout=120)
        response.raise_for_status()
        RAW.write_bytes(response.content)
    rows: list[Row] = pq.read_table(RAW).to_pylist()
    return rows


def sample(rows: list[Row]) -> list[Row]:
    rng = random.Random(SEED)  # noqa: S311 - a repeatable sample, not a secret
    chosen = []
    for category, count in PER_CATEGORY.items():
        usable = [
            r
            for r in rows
            if r["category"] == category
            and len(r["options"]) == len(LETTERS)
            and len(r["question"]) + sum(map(len, r["options"])) <= MAX_CHARS
        ]
        chosen += rng.sample(usable, count)
    return chosen


def prompt(question: str, options: list[str], language: Language) -> str:
    lines = [f"{letter}) {text}" for letter, text in zip(LETTERS, options, strict=True)]
    return "\n".join([question.strip(), *lines, TAIL[language]])


def main() -> None:
    translations: dict[str, dict[str, Row]] = json.loads(
        (FOLDER / "translations.json").read_text(encoding="utf-8")
    )
    source = f"TIGER-Lab/MMLU-Pro@{REVISION} (MIT)"
    questions = []
    for row in sample(load_rows()):
        number = str(row["question_id"])
        version = ""
        if number in CORRECTED:
            old, new = CORRECTED[number]
            row = {**row, "question": row["question"].replace(old, new)}
            version = "v2-"
        versions: dict[Language, Row] = {
            "en": row,
            "hi": translations[number]["hi"],
            "hinglish": translations[number]["hinglish"],
        }
        for language, text in versions.items():
            # Options that are only numbers or symbols are the same in every language.
            options: list[str] = text.get("options") or row["options"]
            questions.append(
                Question(
                    id=f"mmlu-pro-{number}-{version}{language}",
                    group_id=f"mmlu-pro-{number}",
                    language=language,
                    type="multiple_choice",
                    subject=row["category"],
                    difficulty="hard",
                    prompt=prompt(text["question"], options, language),
                    scorer="choice",
                    answers=[row["answer"]],
                    source=source
                    if language == "en"
                    else f"{source}, translated by an AI assistant, not reviewed",
                )
            )
    lines = [json.dumps(q.model_dump(), ensure_ascii=False) for q in questions]
    (FOLDER / "questions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(questions)} questions written")


if __name__ == "__main__":
    main()
