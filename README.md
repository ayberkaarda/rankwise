# Rankwise

A retrieval lab: keyword, vector and hybrid search over documents and source code, showing why each
result ranked where it did and measuring which strategy works best.

> Work in progress. Ingestion, search and the evaluation harness work through the API. See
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
limits and circuit breakers. Then it measures keyword, vector and hybrid search on 53 labelled queries over
that corpus. Each takes about a minute on a desktop CPU. To add a source of your own:

```sh
curl localhost:8480/api/sources -H 'content-type: application/json' \
  -d '{"kind": "repo", "uri": "https://github.com/sethvargo/go-retry"}'
curl localhost:8480/api/sources -F file=@notes.md      # .md, .pdf or .txt
curl localhost:8480/api/sources                        # state and chunk counts of all sources
```

`bash scripts/smoke.sh` checks the running stack, waits for the demo corpus and its experiment, and prints
the measurements.
`docker compose -f deploy/docker-compose.yml down -v` removes it together with its data.

### Experiments

A golden set is a YAML file with queries and the chunks that answer them, described in
[demo/golden/README.md](demo/golden/README.md). It belongs to the source whose chunks it names:

```sh
(cd backend && uv run rankwise load-golden ../my-set.yaml --source my-source)
curl localhost:8480/api/eval-sets
curl localhost:8480/api/experiments -H 'content-type: application/json' -d '{
  "name": "Fusion", "eval_set_id": "<id>", "variants": [
    {"label": "Vector", "mode": "vector"},
    {"label": "RRF", "mode": "hybrid", "fusion": "rrf", "rrf_k": 60, "candidates": 50, "ef_search": 100}]}'
curl localhost:8480/api/experiments/<id>
```

[ARCHITECTURE.md](docs/ARCHITECTURE.md#evaluation) explains how the numbers come about.

## Develop

Needs [uv](https://docs.astral.sh/uv/), Node.js 24 and Docker.

```sh
docker compose -f deploy/docker-compose.yml up -d db

cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # fetches the pinned model into .models/
uv run alembic upgrade head
uv run uvicorn --factory rankwise.api.app:create_app --port 8480 --loop asyncio:SelectorEventLoop

uv run rankwise seed-demo   # queues the demo corpus, its golden set and the default experiment
uv run rankwise worker      # in a second terminal: ingests and measures what is queued, needs Git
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
| `RANKWISE_MAX_UNFINISHED_EXPERIMENTS` | Experiments that may wait or run at a time, 20    |

The limits on repositories and the worker settings are in
[`config.py`](backend/src/rankwise/config.py).

## License

[MIT](LICENSE)
