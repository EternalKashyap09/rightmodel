FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /srv
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
# The router's embedding model. This layer is rebuilt only if its fixed version changes.
COPY app/__init__.py app/
COPY app/routing/__init__.py app/routing/embedding.py app/routing/
COPY scripts/__init__.py scripts/get_embedding_model.py scripts/
RUN .venv/bin/python -m scripts.get_embedding_model

FROM python:3.12-slim
RUN useradd --system --uid 10001 --no-create-home rightmodel
WORKDIR /srv
COPY --from=build /srv/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
COPY config config
COPY scripts scripts
COPY --from=build /srv/artifacts/embedding artifacts/embedding
COPY artifacts artifacts
COPY app app
ENV PATH="/srv/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8000
USER rightmodel
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn --factory app.main:create_app --host 0.0.0.0 --port ${PORT} --no-access-log"]
