# Build context: repository root.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS model
COPY backend/src/rankwise/embedding/artifacts.py /build/
RUN python /build/artifacts.py /models/bge-small-en-v1.5


FROM ghcr.io/astral-sh/uv:0.13-python3.12-trixie-slim@sha256:aaa014c13a1440b307ca45e18a8e70258f3045b48ca5f54ad29b90bd83446eb2 AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_DEV=1
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-editable


FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# The worker reads repositories with Git. The package lists stay out of the image.
RUN --mount=type=tmpfs,target=/var/lib/apt/lists \
    apt-get update && apt-get install --yes --no-install-recommends ca-certificates git
# The same number for the group, to which the passwords of the database roles belong.
RUN groupadd --gid 10001 rankwise \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin rankwise
WORKDIR /app
COPY --from=model /models /models
COPY --from=build /app/.venv ./.venv
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY demo/corpus /demo/corpus
COPY demo/golden/resilience.yaml /demo/golden/
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    RANKWISE_EMBEDDING_MODEL_DIR=/models/bge-small-en-v1.5 \
    RANKWISE_DEMO_CORPUS_DIR=/demo/corpus \
    RANKWISE_DEMO_GOLDEN_FILE=/demo/golden/resilience.yaml
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --start-interval=1s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
CMD ["uvicorn", "--factory", "rankwise.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
