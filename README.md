# Rankwise

A retrieval lab: keyword, vector and hybrid search over documents and source code, showing why each
result ranked where it did and measuring which strategy works best.

> Work in progress. The skeleton is in place: API, database schema, web page and CI. See
> [docs/STATUS.md](docs/STATUS.md) for the current phase and
> [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the target design.

## Run it

```sh
docker compose -f deploy/docker-compose.yml up --build
```

Then open <http://localhost:5480>. The first build downloads the embedding model into the image;
after that the stack needs no API key and no network access. The one exception is the Swagger page at
`/api/docs`, which loads its scripts and styles from a CDN.

| Service    | Address                            |
| ---------- | ---------------------------------- |
| Web        | <http://localhost:5480>            |
| API        | <http://localhost:8480/api/health> |
| API docs   | <http://localhost:8480/api/docs>   |
| PostgreSQL | `127.0.0.1:55480`                  |

`bash scripts/smoke.sh` checks the running stack.
`docker compose -f deploy/docker-compose.yml down -v` removes it together with its data.

## Develop

Needs [uv](https://docs.astral.sh/uv/), Node.js 24 and Docker.

```sh
docker compose -f deploy/docker-compose.yml up -d db

cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # fetches the pinned model into .models/
uv run alembic upgrade head
uv run uvicorn --factory rankwise.api.app:create_app --port 8480 --loop asyncio:SelectorEventLoop
```

The `--loop` option is needed on Windows only, where psycopg cannot use the default event loop.

```sh
cd web
npm ci
npm run dev   # http://localhost:5480, proxies /api to port 8480
```

### Checks

```sh
cd backend
export RANKWISE_TEST_DATABASE_URL=postgresql+psycopg://rankwise:rankwise@127.0.0.1:55480/rankwise
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest

cd ../web
npm run lint && npm run format:check && npm run typecheck && npm test && npm run build
```

The integration tests create and drop their own databases on that server and fail when the variable
is missing. `uv run pytest tests/unit` needs neither the database nor the model.

### Configuration

| Variable                          | Meaning                                               |
| --------------------------------- | ----------------------------------------------------- |
| `RANKWISE_DATABASE_URL`           | SQLAlchemy URL with the `postgresql+psycopg` driver   |
| `RANKWISE_EMBEDDING_MODEL_DIR`    | Directory with the pinned model files                 |
| `RANKWISE_HEALTH_TIMEOUT_SECONDS` | Time limit of the database check in the health route  |
| `RANKWISE_LOG_LEVEL`              | Python log level name                                 |

## License

[MIT](LICENSE)
