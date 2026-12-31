import json
from pathlib import Path

import pytest

from ml.collect import load_questions
from ml.scoring import Question, Scorer, final_answer, is_correct


def question(scorer: Scorer, *answers: str) -> Question:
    return Question(
        id="q",
        group_id="g",
        language="en",
        type="format",
        difficulty="easy",
        prompt="?",
        scorer=scorer,
        answers=list(answers),
        source="test",
    )


@pytest.mark.parametrize(
    ("scorer", "answer", "reply", "correct"),
    [
        ("number", "1200", "5 pens cost 60.\nAnswer: ₹1,200", True),
        ("number", "1200", "**Answer:** <1200.00>", True),
        ("number", "40", "Answer: ४०", True),
        ("number", "40", "Answer: $\\boxed{40}$", True),
        ("number", "40", "Answer: 41", False),
        ("number", "40", "First I thought Answer: 40\nAnswer: 41", False),
        ("number", "40", "", False),
        ("choice", "B", "Answer: B) Mercury", True),
        ("choice", "B", "A is wrong.\nAnswer: **B**", True),
        ("choice", "B", "Answer: Because", False),
        ("text", "negative", "Answer: Negative.", True),
        ("text", "negative", "Answer: not negative", False),
        ("exact", "61;59;53", "Answer: 61;59;53", True),
        ("exact", "61;59;53", "Answer: 61; 59; 53", False),
        ("json", '{"a": 1}', '```json\n{"a": 1}\n```', True),
        ("json", '{"a": 1}', 'Here it is: {"a": 1}', False),
    ],
)
def test_scoring(scorer: Scorer, answer: str, reply: str, correct: bool) -> None:
    assert is_correct(question(scorer, answer), reply) is correct


def test_last_line_is_used_when_the_answer_label_is_missing() -> None:
    assert final_answer("Some thinking\n\n42\n") == "42"


def test_pilot_has_twenty_groups_in_three_languages_with_scorable_answers() -> None:
    questions = load_questions(Path("data/pilot"))
    assert len({q.id for q in questions}) == 60
    groups: dict[str, set[str]] = {}
    for q in questions:
        groups.setdefault(q.group_id, set()).add(q.language)
        for answer in q.answers:
            reply = answer if q.scorer == "json" else f"Answer: {answer}"
            assert is_correct(q, reply), q.id
            assert not is_correct(q, "Answer: something else"), q.id
        if q.scorer == "json":
            json.loads(q.answers[0])
    assert len(groups) == 20
    assert all(languages == {"en", "hi", "hinglish"} for languages in groups.values())
