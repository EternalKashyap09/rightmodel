from pathlib import Path

from ml.collect import load_questions
from ml.pilot_report import groups_won, wilson


def test_a_question_counts_once_across_languages() -> None:
    questions = load_questions(Path("data/pilot"))[:6]  # Two questions in three languages.
    ids = [q.id for q in questions]
    strong = dict.fromkeys(ids, True)
    cheap = {**strong, ids[0]: False, ids[1]: False, ids[3]: False}
    assert sorted(groups_won(questions, strong, cheap).values()) == [1, 2]
    assert groups_won(questions, cheap, strong) == {}
    # A missing answer is not a wrong answer.
    del cheap[ids[3]]
    assert len(groups_won(questions, strong, cheap)) == 1


def test_wilson_interval() -> None:
    low, high = wilson(50, 100)
    assert 0.40 < low < 0.41
    assert 0.59 < high < 0.60
    assert wilson(0, 0) == (0.0, 1.0)
