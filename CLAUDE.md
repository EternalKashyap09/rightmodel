# RightModel

Sends each question to the cheapest LLM that can answer it well. Full specification: `docs/SPEC.md`.
Current state and next step: `docs/PROGRESS.md`. Read both before starting work.

## Commands

```
uv sync                                   # install
docker compose up --build                 # Postgres, Redis, migrations, API on :8000
uv run ruff check . ; uv run ruff format . ; uv run mypy
uv run pytest tests/unit                  # needs nothing
uv run pytest tests/integration           # needs the two variables below
uv run python -m scripts.get_embedding_model   # once, 135 MB; the router needs it
uv run python -m ml.train ; uv run python -m ml.evaluate ; uv run python -m ml.report
uv run python -m ml.build_site            # rebuilds site/; pushing it updates the public page
uv run python -m scripts.load_test        # needs the two test variables below
uv run alembic revision --autogenerate -m "message"
uv run python -m scripts.create_api_key create my-app
uv run python -m scripts.smoke_test       # needs RIGHTMODEL_API_KEY and a running server
```

Integration tests fail, by design, without `TEST_DATABASE_URL` (name must end in `_test`) and
`TEST_REDIS_URL`. With Compose running, create the database once:
`docker compose exec postgres createdb -U rightmodel rightmodel_test`, then use
`postgresql+asyncpg://rightmodel:rightmodel@127.0.0.1:5433/rightmodel_test` and
`redis://127.0.0.1:6379/15`.

## Conventions

- Never invent a result. Numbers come from files produced by code here; otherwise write `TBD`.
- Never print, log or commit keys or user text. Keys live only in `.env`.
- Raise `AppError` for errors a caller may see, and `ProviderError` inside providers.
- The router is frozen and the test set has been used once. Do not tune the router or its threshold.
- `docs/REPORT.md`, `docs/CV_BULLETS.md` and the README results are generated. Change `ml/report.py` instead.
- Money is `Decimal`, and is always labelled "estimated at list price".
- Tests use `FakeProvider` or `httpx.MockTransport`. No test needs a real key or the internet.
- Record choices in `docs/DECISIONS.md`. After each phase update `PROGRESS.md` and `LEARN.md`, then commit.
- Ask before: spending money, pushing, deploying, or deleting anything you did not create.
