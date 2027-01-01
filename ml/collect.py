"""Ask both models every question, saving after each answer. Safe to stop and rerun.

    uv run python -m ml.collect data/pilot            # shows the plan only
    uv run python -m ml.collect data/pilot --go       # asks the models

Reads questions.jsonl. Writes answers.jsonl and failures.jsonl in the same folder. A failed
call is never written as an answer, so rerunning asks only what is still missing.
"""

import argparse
import asyncio
import json
import math
import random
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.settings import ModelsConfig, ModelSpec, Role, get_settings, load_models
from app.main import build_providers
from app.providers.base import RETRYABLE, Provider, ProviderError, ProviderRequest, Usage
from app.services.cost import cost_usd, estimate_tokens
from ml.scoring import Question

MAX_TOKENS = 8192
MAX_ATTEMPTS = 7
DEFAULT_RPM = 10  # Used when a provider's limit is not known.
GUESSED_OUTPUT_TOKENS = 800
GUESSED_CALL_TOKENS = 900  # Question and answer together, to stay under tokens-per-minute limits.
Sleep = Callable[[float], Awaitable[None]]


def load_questions(folder: Path) -> list[Question]:
    lines = (folder / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    return [Question.model_validate_json(line) for line in lines if line.strip()]


def read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue  # A line cut short when the program was stopped. It will be asked again.
    return rows


def append_row(path: Path, row: dict[str, Any]) -> None:
    # Start on a fresh line even if the last write was cut short.
    cut_short = path.exists() and path.stat().st_size > 0 and path.read_bytes()[-1:] != b"\n"
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(("\n" if cut_short else "") + json.dumps(row, ensure_ascii=False) + "\n")


def missing(folder: Path, questions: list[Question], model: str) -> list[Question]:
    """Questions this model has not answered, whichever role it had at the time."""
    done = {
        row["question_id"] for row in read_rows(folder / "answers.jsonl") if row["model"] == model
    }
    return [q for q in questions if q.id not in done]


class Pacer:
    """Spaces out the start of calls to stay under a requests-per-minute limit."""

    def __init__(self, per_minute: float, sleep: Sleep) -> None:
        self.gap = 60 / per_minute
        self.sleep = sleep
        self.next_start = 0.0

    async def wait(self) -> None:
        now = time.monotonic()
        start = max(now, self.next_start)
        self.next_start = start + self.gap
        if start > now:
            await self.sleep(start - now)

    def pause(self, seconds: float) -> None:
        """The provider said it is busy, so hold back every waiting call, not just one."""
        self.next_start = max(self.next_start, time.monotonic() + seconds)


async def collect_role(
    folder: Path,
    questions: list[Question],
    role: Role,
    provider: Provider,
    config_version: str,
    per_minute: float,
    sleep: Sleep = asyncio.sleep,
    workers: int = 3,
) -> None:
    pacer = Pacer(per_minute, sleep)
    queue = missing(folder, questions, provider.model)
    total = len(queue)
    stopped = False

    async def ask(question: Question) -> None:
        nonlocal stopped
        request = ProviderRequest([{"role": "user", "content": question.prompt}], 0.0, MAX_TOKENS)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            await pacer.wait()
            if stopped:
                return
            started = time.perf_counter()
            base = {
                "question_id": question.id,
                "role": role,
                "model": provider.model,
                "config_version": config_version,
                "asked_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "attempt": attempt,
            }
            try:
                reply = await provider.complete(request)
            except ProviderError as exc:
                latency = round((time.perf_counter() - started) * 1000)
                failure = {"kind": exc.kind, "detail": exc.detail, "latency_ms": latency}
                append_row(folder / "failures.jsonl", {**base, **failure})
                print(f"{role} {question.id}: {exc.kind} {exc.detail} (try {attempt})", flush=True)
                if exc.kind not in RETRYABLE and exc.kind != "timeout":
                    stopped = True  # A bad key or bad request would fail for every question.
                    return
                if exc.kind != "timeout":
                    wait = min(60.0, 5.0 * 2 ** (attempt - 1)) * random.uniform(0.75, 1)  # noqa: S311
                    pacer.pause(max(wait, exc.retry_after or 0))
                continue
            append_row(
                folder / "answers.jsonl",
                {
                    **base,
                    "model_version": reply.model_version,
                    "text": reply.text,
                    "finish_reason": reply.finish_reason,
                    "prompt_tokens": reply.usage.prompt_tokens,
                    "completion_tokens": reply.usage.completion_tokens,
                    "latency_ms": round((time.perf_counter() - started) * 1000),
                },
            )
            return

    async def worker() -> None:
        while queue and not stopped:
            await ask(queue.pop(0))

    await asyncio.gather(*(worker() for _ in range(workers)))
    left = len(missing(folder, questions, provider.model))
    print(f"{role}: {total - left} answered now, {left} still missing", flush=True)


def print_plan(folder: Path, questions: list[Question], models: ModelsConfig) -> None:
    total = Decimal(0)
    for role, spec in models.models.items():
        todo = missing(folder, questions, spec.name)
        prompt = sum(estimate_tokens(q.prompt) for q in todo)
        cost = cost_usd(spec, Usage(prompt, GUESSED_OUTPUT_TOKENS * len(todo)))
        total += cost
        limit = spec.free_requests_per_day
        days = f"{math.ceil(len(todo) / limit)} day(s)" if limit else "daily limit unknown"
        minutes = len(todo) / pace(spec)
        print(f"{role}: {spec.name}: {len(todo)} calls, {days}, at least {minutes:.0f} min")
    print(f"Rough cost at list price: ${total:.2f} (free if the key has no billing)", flush=True)


def pace(spec: ModelSpec) -> float:
    # 80% of the limit leaves room for clock differences and other use of the key.
    per_minute: float = spec.free_requests_per_minute or DEFAULT_RPM
    if spec.free_tokens_per_minute:
        per_minute = min(per_minute, spec.free_tokens_per_minute / GUESSED_CALL_TOKENS)
    return 0.8 * per_minute


def with_timeout(models: ModelsConfig, seconds: float) -> ModelsConfig:
    """Wait longer for a few slow answers, without changing what the live service does."""
    specs = {
        role: spec.model_copy(update={"timeout_seconds": seconds})
        for role, spec in models.models.items()
    }
    return models.model_copy(update={"models": specs})


async def main() -> None:
    parser = argparse.ArgumentParser(description="Collect answers from both models.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--go", action="store_true", help="send the questions")
    parser.add_argument("--timeout", type=float, help="seconds to wait, instead of models.yaml's")
    args = parser.parse_args()
    settings = get_settings()
    models = load_models(settings.models_file)
    if args.timeout:
        models = with_timeout(models, args.timeout)
    questions = load_questions(args.folder)
    print_plan(args.folder, questions, models)
    if not args.go:
        return
    if settings.provider_mode != "real":
        raise SystemExit("Set PROVIDER_MODE=real in .env first.")
    providers = build_providers(settings, models)
    await asyncio.gather(
        *(
            collect_role(
                args.folder,
                questions,
                role,
                provider,
                models.version,
                pace(models.models[role]),
                workers=models.models[role].parallel_calls,
            )
            for role, provider in providers.items()
        )
    )
    for provider in providers.values():
        await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
