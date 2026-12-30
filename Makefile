# On Windows without make, run the commands after each target directly.
.PHONY: up down lint types unit integration key smoke

up:
	docker compose up --build

down:
	docker compose down

lint:
	uv run ruff check .
	uv run ruff format --check .

types:
	uv run mypy

unit:
	uv run pytest tests/unit

integration:
	uv run pytest tests/integration

key:
	docker compose exec api python -m scripts.create_api_key create local

smoke:
	uv run python -m scripts.smoke_test
