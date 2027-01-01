from pathlib import Path

from app.core.settings import get_settings, load_models
from ml.collect import load_questions
from ml.pilot_report import groups_won, perfect_choice, wilson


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


def test_perfect_choice_uses_the_cheap_model_only_when_it_is_right() -> None:
    models = load_models(get_settings().models_file)
    questions = load_questions(Path("data/pilot"))[:2]
    good, bad = f"Answer: {questions[0].answers[0]}", "Answer: nothing"
    usage = {"prompt_tokens": 0, "completion_tokens": 1000}
    cheap, strong = models.models["cheap"].name, models.models["strong"].name
    rows = {
        (cheap, questions[0].id): {"text": good, **usage},
        (cheap, questions[1].id): {"text": bad, **usage},
        **{(strong, q.id): {"text": good, **usage} for q in questions},
    }
    result = perfect_choice(questions, rows, models)
    assert (result["questions"], result["sent_to_cheap"]) == (2, 1)
    a, b = (float(models.models[role].output_usd_per_million) for role in ("cheap", "strong"))
    assert result["saving"] == round(1 - (a + b) / (2 * b), 3)
