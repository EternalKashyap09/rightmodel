"""Write 100 random Hindi and Hinglish questions to one file for a person to check.

uv run python -m ml.review_file
"""

import json
import random
import re
from pathlib import Path

from ml.build_dataset import FOLDER, INTENTS
from ml.collect import load_questions
from ml.scoring import Language, Question

OUTPUT = Path("data/main/REVIEW.md")
PER_LANGUAGE = 50
SEED = 20270103
NAMES: dict[Language, str] = {"hi": "Hindi", "hinglish": "Hinglish"}
INTRO = """# Please check these 100 questions

50 Hindi and 50 Hinglish questions, picked at random from the 300 in the dataset.

**What to do**
1. Read each question and its expected answer.
2. If it is fine, leave it alone.
3. If something is wrong, write what after `Problem:`. A few words are enough, in any language.
4. Save the file and tell me you are done.

**What counts as a problem**
- The Hindi or Hinglish is wrong, confusing, or not how people write.
- The meaning differs from the English original, where one is shown.
- The expected answer is wrong, or another answer is just as right.

You do not need to solve the hard exam questions. Check only the wording.
Small spelling slips in messages are fine: real people typed them.

**The 11 request names.** In "What is being asked for?" questions, the model picks one of these:
{labels}.
Calendar entries and meetings count as reminders, and an email counts as a message.
"""


def task(question: Question) -> str:
    if question.type == "classification":
        return "What is being asked for?"
    if question.type == "extraction":
        return f"Copy the name of the {question.subject}."
    if question.type == "format":
        asked = question.prompt.removeprefix(question.content).strip()
        # Leave out the last sentence, "End with one line in this form: Answer: <...>".
        return re.split(r"(?:End with|End mein|अंत में) ", asked)[0].strip()
    if question.type == "arithmetic":
        return "Give the number."
    return "Pick the right option."


def entry(number: int, question: Question, original: str | None) -> str:
    quoted = "\n".join(f"> {line}  " for line in question.content.splitlines())
    parts = [f"### {number}. {question.id}", quoted, f"**Task:** {task(question)}  "]
    parts.append(f"**Expected answer:** {' or '.join(question.answers)}")
    if original:
        parts.append("**English original:** " + original.replace("\n", " / "))
    return "\n\n".join([*parts, "Problem: "])


def main() -> None:
    if OUTPUT.exists():
        raise SystemExit(f"{OUTPUT} exists and may hold review notes. Move it away first.")
    questions = load_questions(FOLDER)
    originals = json.loads((FOLDER / "originals.json").read_text(encoding="utf-8"))
    rng = random.Random(SEED)  # noqa: S311 - a repeatable sample, not a secret
    parts = [INTRO.format(labels=", ".join(INTENTS))]
    number = 0
    for language, name in NAMES.items():
        parts.append(f"## {name}")
        for question in rng.sample([q for q in questions if q.language == language], PER_LANGUAGE):
            number += 1
            parts.append(entry(number, question, originals.get(question.id)))
    OUTPUT.write_text("\n\n".join(parts) + "\n", encoding="utf-8", newline="\n")
    print(f"{number} questions written to {OUTPUT}")


if __name__ == "__main__":
    main()
