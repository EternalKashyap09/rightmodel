import json
import re
from itertools import combinations
from pathlib import Path

import pytest

from ml.build_dataset import FOLDER, check_mix
from ml.collect import load_questions
from ml.freeze import check_frozen
from ml.scoring import Question, is_correct

TOO_SIMILAR = 0.6


@pytest.fixture(scope="module")
def questions() -> list[Question]:
    return load_questions(FOLDER)


def pieces(text: str) -> set[str]:
    """Every run of four characters, ignoring case, spaces and punctuation."""
    plain = re.sub(r"[\W_]+", " ", text.casefold()).strip()
    return {plain[i : i + 4] for i in range(max(1, len(plain) - 3))}


def similarity(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b)


def test_mix_and_split_match_the_plan(questions: list[Question]) -> None:
    assert len(questions) == 500
    check_mix(questions)


def test_all_questions_are_different_so_no_group_is_in_two_splits(
    questions: list[Question],
) -> None:
    assert len({q.group_id for q in questions}) == 500
    assert len({q.id for q in questions}) == 500


def test_no_near_duplicates(questions: list[Question]) -> None:
    sets = [(q, pieces(q.content)) for q in questions]
    close = [
        (a.id, b.id, round(similarity(x, y), 2))
        for (a, x), (b, y) in combinations(sets, 2)
        if similarity(x, y) >= TOO_SIMILAR
    ]
    assert close == []


def test_no_pilot_question_is_reused(questions: list[Question]) -> None:
    pilots = [q for f in ("pilot", "pilot_hard") for q in load_questions(Path("data") / f)]
    assert not {q.group_id for q in pilots} & {q.group_id for q in questions}
    seen = [(p, pieces(p.prompt)) for p in pilots]
    originals = json.loads((FOLDER / "originals.json").read_text(encoding="utf-8"))
    for q in questions:
        for text in filter(None, (q.content, originals.get(q.id))):
            mine = pieces(text)
            assert [p.id for p, theirs in seen if similarity(mine, theirs) >= TOO_SIMILAR] == []


def test_every_expected_answer_scores_as_correct(questions: list[Question]) -> None:
    for q in questions:
        for answer in q.answers:
            reply = answer if q.scorer == "json" else f"Some steps.\nAnswer: {answer}"
            assert is_correct(q, reply), q.id
        assert not is_correct(q, "Answer: something else entirely"), q.id


def test_extracted_names_are_in_the_message(questions: list[Question]) -> None:
    for q in questions:
        if q.type == "extraction":
            assert q.answers[0] in q.content, q.id


def test_translations_keep_the_numbers(questions: list[Question]) -> None:
    originals = json.loads((FOLDER / "originals.json").read_text(encoding="utf-8"))
    for q in questions:
        if q.type == "arithmetic" and q.id in originals:
            number = r"\d+(?:[.,/]\d+)*"
            ours, theirs = (set(re.findall(number, t)) for t in (q.content, originals[q.id]))
            assert theirs <= ours, f"{q.id} lost {theirs - ours}"


def test_dataset_has_not_changed_since_it_was_frozen() -> None:
    check_frozen()
