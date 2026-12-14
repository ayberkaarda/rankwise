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

The stack also ingests a bundled demo corpus: fourteen small open source libraries about retries, rate
limits and circuit breakers. That takes about a minute on a desktop CPU. To add a source of your own:

```sh
curl localhost:8480/api/sources -H 'content-type: application/json' \
  -d '{"kind": "repo", "uri": "https://github.com/sethvargo/go-retry"}'
curl localhost:8480/api/sources -F file=@notes.md      # .md, .pdf or .txt
curl localhost:8480/api/sources                        # state and chunk counts of all sources
```

`bash scripts/smoke.sh` checks the running stack and waits for the demo corpus.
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

uv run rankwise seed-demo   # queues the demo corpus
uv run rankwise worker      # in a second terminal: ingests what is queued, needs Git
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
| `RANKWISE_CHUNK_MAX_CHARS`        | Largest prose chunk, 1800 by default                  |
| `RANKWISE_CHUNK_OVERLAP`          | Characters shared by neighbouring prose chunks, 200   |
| `RANKWISE_MAX_UPLOAD_BYTES`       | Largest document, 20 MiB by default                   |
| `RANKWISE_MAX_UNFINISHED_JOBS`    | Sources that may wait or run at a time, 100           |
| `RANKWISE_MAX_STORED_UPLOAD_BYTES`| Space for all stored documents, 1 GiB by default      |

The limits on repositories and the worker settings are in
[`config.py`](backend/src/rankwise/config.py).

## License

[MIT](LICENSE)
