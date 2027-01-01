from pathlib import Path

import pytest

from app.core.settings import get_settings, load_models
from app.providers.base import ProviderError, ProviderReply, Usage
from app.providers.fake import FakeProvider
from ml.collect import (
    GUESSED_CALL_TOKENS,
    MAX_ATTEMPTS,
    collect_role,
    load_questions,
    pace,
    read_rows,
    with_timeout,
)

QUESTIONS = load_questions(Path("data/pilot"))[:6]
OK = ProviderReply("Answer: 1", "stop", Usage(1, 1), "m-001")


async def collect(folder: Path, fake: FakeProvider) -> list[float]:
    waits: list[float] = []

    async def no_sleep(seconds: float) -> None:
        waits.append(seconds)

    await collect_role(folder, QUESTIONS, "cheap", fake, "v", 60, no_sleep, workers=1)
    return waits


async def test_busy_and_timeout_errors_are_retried_and_kept_apart(tmp_path: Path) -> None:
    trouble = [
        ProviderError("timeout"),
        ProviderError("rate_limited", "HTTP 429", retry_after=30),
        ProviderError("server_error", "HTTP 503"),
    ]
    fake = FakeProvider("m", [*trouble, OK])
    waits = await collect(tmp_path, fake)
    answers = read_rows(tmp_path / "answers.jsonl")
    assert sorted(a["question_id"] for a in answers) == sorted(q.id for q in QUESTIONS)
    assert answers[0]["attempt"] == 4
    assert answers[0]["model_version"] == "m-001"
    kinds = [f["kind"] for f in read_rows(tmp_path / "failures.jsonl")]
    assert kinds == ["timeout", "rate_limited", "server_error"]
    assert max(waits) >= 29


async def test_resumes_without_asking_twice_even_after_a_cut_off_line(tmp_path: Path) -> None:
    # The bad key error stops collection after two answers.
    first = FakeProvider("m", [OK, OK, ProviderError("auth", "HTTP 401")])
    await collect(tmp_path, first)
    path = tmp_path / "answers.jsonl"
    assert len(read_rows(path)) == 2
    with path.open("a", encoding="utf-8") as file:
        file.write('{"question_id": "pil')
    second = FakeProvider("m")
    await collect(tmp_path, second)
    assert len(second.requests) == len(QUESTIONS) - 2
    ids = [row["question_id"] for row in read_rows(path)]
    assert sorted(ids) == sorted(q.id for q in QUESTIONS)


async def test_answers_are_reused_when_a_model_changes_role(tmp_path: Path) -> None:
    await collect(tmp_path, FakeProvider("m"))
    again = FakeProvider("m")
    await collect_role(tmp_path, QUESTIONS, "strong", again, "v2", 60, workers=1)
    assert again.requests == []


async def test_a_question_that_keeps_failing_is_missing_not_wrong(tmp_path: Path) -> None:
    fake = FakeProvider("m", [ProviderError("server_error", "HTTP 503")] * MAX_ATTEMPTS)
    await collect(tmp_path, fake)
    answered = {row["question_id"] for row in read_rows(tmp_path / "answers.jsonl")}
    assert answered == {q.id for q in QUESTIONS[1:]}


@pytest.mark.parametrize("kind", ["auth", "bad_request"])
async def test_a_permanent_error_stops_collection(tmp_path: Path, kind: str) -> None:
    fake = FakeProvider("m", [ProviderError(kind)] * 10)  # type: ignore[arg-type]
    await collect(tmp_path, fake)
    assert len(fake.requests) == 1


def test_pace_respects_the_tighter_of_the_two_limits() -> None:
    spec = load_models(get_settings().models_file).models["strong"]
    assert spec.free_tokens_per_minute
    assert pace(spec) == pytest.approx(0.8 * spec.free_tokens_per_minute / GUESSED_CALL_TOKENS)
    assert pace(spec.model_copy(update={"free_tokens_per_minute": None})) == 24


def test_longer_timeout_changes_nothing_else() -> None:
    models = load_models(Path("config/models.yaml"))
    longer = with_timeout(models, 600)
    assert {spec.timeout_seconds for spec in longer.models.values()} == {600}
    for role, spec in models.models.items():
        changed = longer.models[role].model_dump(exclude={"timeout_seconds"})
        assert changed == spec.model_dump(exclude={"timeout_seconds"})
