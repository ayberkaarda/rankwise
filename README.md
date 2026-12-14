<div align="center">

# Rankwise

**A search engine for source code and documents that combines keyword and vector search and shows its work: for every result you see which side found it, at which rank, and the sum that put it there. It runs on your own machine, with PostgreSQL and a small embedding model on the CPU.**

English | [Türkçe](README.tr.md)

[![CI](https://github.com/ayberkaarda/rankwise/actions/workflows/ci.yml/badge.svg)](https://github.com/ayberkaarda/rankwise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="docs/images/app/01-search-hybrid.png" alt="Rankwise search page in the dark theme for the query add random jitter to the delay in hybrid mode: the first result is the Java method RetryPolicyBuilder.withJitter with a bar split into a keyword part of 0.0164 and a vector part of 0.0161, the sum 0.0325 written out, and a code excerpt with the matched words highlighted; on the right a rank map connects the keyword rank, the fused rank and the vector rank of all ten results" width="900">

</div>

> **Pre-release.** Ingestion, search and the web app work end to end: Git repositories and documents are split into chunks by syntax and by heading, embedded locally, searched by keyword, by vector or by both, and every result explains its rank. The part that measures which strategy ranks better is still being built, so this page makes no claim about it. See [Project status](#project-status).

**Worth a look:**

- **Every score can be checked by hand.** The response carries the rank, the raw score and the contribution of each side, and the page writes out the sum: `1/(60 + 8) + 1/(60 + 1) = 0.0147 + 0.0164 = 0.0311`. The bars are drawn from the same numbers ([Response](docs/search.md#response)).
- **What rank fusion cannot do is written down.** With the usual constant of 60 and 50 candidates per side, a chunk that only one side found can never rank above one that both found, however good it is. The decision record derives it, and switching the page to weighted fusion shows the difference ([ADR-0001](docs/adr/0001-rank-based-fusion.md#one-sided-and-two-sided-hits)).
- **Highlights come from the parser that matched.** The marked words are located with PostgreSQL's own text parser and dictionaries, not with a second guess in the browser, so `retrying` marks `retries` and a phrase is marked only where it really occurs ([Response](docs/search.md#response)).
- **Code is cut at functions, not at line 50.** tree-sitter splits Python, TypeScript, Go and Java into functions, methods and types. Each chunk is a run of whole source lines with a readable key such as `go-retry/backoff.go#WithJitter` that survives a new ingestion ([Chunk keys](docs/ingestion.md#chunk-keys), [ADR-0002](docs/adr/0002-syntax-aware-code-chunks.md)).
- **PostgreSQL is the index and the queue.** Full text, vectors and jobs live in one database. A worker claims a source with `FOR UPDATE SKIP LOCKED`, holds a lease and names its token in every write, so a worker that lost its claim cannot overwrite newer work, and new chunks replace the old ones in one transaction ([Ingestion](docs/ARCHITECTURE.md#ingestion)).
- **Repositories are treated as hostile.** Git is pinned to public addresses that were checked, follows no redirects and never checks anything out. Every file is parsed in a separate process without credentials, with a time limit and, on Linux, a memory limit ([Untrusted input](docs/ARCHITECTURE.md#untrusted-input)).
- **No API key, no network.** The model is pinned by revision and SHA-256, downloaded when the image is built and verified again when it is loaded. After that, only adding a repository needs the internet ([ADR-0003](docs/adr/0003-local-embeddings.md)).

## Demo

<img src="docs/images/app/demo.webp" alt="Recording of Rankwise: the query stop retrying after a maximum number of attempts is typed and answered in hybrid mode, a result is followed in the rank map, the mode changes to keyword, vector and back to hybrid, weighted fusion moves the results to new places, the balance is dragged towards the vector side, a result that only vector search found is shown, and the sources page lists the chunks of the demo corpus by kind" width="900">

The recording shows the real app with the bundled demo corpus. The same question is ranked by rank fusion, by each side alone and by weighted fusion, and the results slide to their new places. `WithMaxTries` is found by the vector side only: rank fusion leaves it out of the first ten, weighted fusion brings it in.

## Features

- **Three search modes.** Keyword search with `ts_rank_cd` over PostgreSQL full text, vector search with pgvector, and hybrid search that runs both at the same time ([docs/search.md](docs/search.md)).
- **Two ways to combine them.** Reciprocal rank fusion, which looks at ranks only, and weighted fusion, which normalises the scores and has a balance you can drag.
- **An explanation for every result.** Rank, raw score and contribution of each side, matched terms with their places in the text, and a sentence that says what happened, such as "Vector only" or "Both sides agree".
- **Rank map.** The first ten results with lines to their keyword and vector ranks. Pointing at a result follows its lines.
- **Query syntax.** `"a phrase"` is required, `-word` is excluded, `OR` separates alternatives, and plain words are optional, so one missing word does not empty the results. Phrases and exclusions hold for the vector side too ([Query syntax](docs/search.md#query-syntax)).
- **Repositories and documents.** Public Git repositories by URL, and Markdown, PDF and text files by upload, from the page or the API ([docs/ingestion.md](docs/ingestion.md)).
- **Background ingestion.** A separate worker fetches, parses, embeds and stores, and the sources page follows its progress. Submitting a commit that is already indexed does not process it again.
- **Time per stage.** Every answer says how long embedding, both searches, the fusion and the explanation took on the server.
- **Links to a ranking.** Query, mode, fusion, balance and source are part of the page address, and the back button steps through them.
- **Made to be read.** A dark and a light theme, a layout for phones, keyboard and screen reader support, and no motion for those who turned it off. The browser tests check both themes at two widths with axe.
- **A demo corpus.** Parts of fourteen open source projects about retries, rate limits and circuit breakers, 1,425 chunks, ingested on the first start ([demo/corpus](demo/corpus/README.md)).

Non-goals: generating answers from the results, and hosting the service for several users. Rankwise finds and explains chunks.

## Architecture

```mermaid
flowchart TB
  subgraph Clients
    UI["Web app<br/>React + TypeScript"]
    CLI["curl / scripts"]
  end
  subgraph Server["API (FastAPI)"]
    Q["Search<br/>keyword and vector at the same time"]
    EQ["Query embedding<br/>ONNX Runtime"]
    FU["Fusion and explanation<br/>RRF or weighted"]
    SRC["Sources<br/>accepts and limits"]
  end
  subgraph PG["PostgreSQL 16 + pgvector"]
    CH[("chunk<br/>text, tsvector (GIN), vector (HNSW)")]
    JOB[("source<br/>state and job queue")]
  end
  subgraph Work["Worker"]
    ED["Chunk embedding<br/>ONNX Runtime"]
    PAR["Parser process<br/>tree-sitter, Markdown, PDF"]
    GIT["Git fetch<br/>nothing checked out"]
  end
  HOST["Public Git host"]

  UI & CLI --> Q
  UI & CLI --> SRC
  Q --> EQ
  Q --> FU
  Q -- "top 50 per side" --> CH
  SRC --> JOB
  JOB -- "claim (SKIP LOCKED), lease" --> GIT
  HOST -- https --> GIT
  GIT --> PAR --> ED
  ED -- "replace in one transaction" --> CH
```

**One hybrid query**

```mermaid
sequenceDiagram
  participant U as Web app
  participant A as API
  participant E as Embedding model
  participant P as PostgreSQL
  U->>A: GET /api/search?q=...&mode=hybrid
  par keyword side
    A->>P: parse the query, then ts_rank_cd over the GIN index, top 50
    P-->>A: keyword candidates
  and vector side
    A->>E: embed the query
    E-->>A: 384 numbers
    A->>P: cosine distance over the HNSW index, top 50
    P-->>A: vector candidates
  end
  A->>A: fuse: 1/(60 + keyword rank) + 1/(60 + vector rank)
  A->>P: load the top k with matched terms and their positions
  P-->>A: chunks
  A-->>U: results, contributions per side, time per stage
```

The keyword side uses PostgreSQL's `ts_rank_cd`, a cover density ranking. It is not BM25: it knows neither how rare a word is nor how long a chunk is compared with the others. The data model, the worker and the threat model are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md); the decisions are in [docs/adr/](docs/adr/).

## Screenshots

Taken from the running stack with the demo corpus, in a headless browser.

### Hybrid search

Ten results for a question in plain words. The first one shows how both sides ranked it and the sum of their contributions, followed by the matching lines of code.

![Hybrid search for add random jitter to the delay: the first result is RetryPolicyBuilder.withJitter, 1st by keyword and 2nd by vector, with a two-part score bar, the arithmetic, highlighted words in the code and the rank map on the right](docs/images/app/01-search-hybrid.png)

### Light theme

The same page in the light theme. The page follows the system setting until you choose one.

![The same hybrid search in the light theme, with darker amber for keyword and darker violet for vector](docs/images/app/02-search-light.png)

### Weighted fusion

Weighted fusion adds up normalised scores, and the balance sets how much each side counts. The function `Retry` takes the first place here because it is the best keyword match.

![Weighted fusion at 50 % keyword and 50 % vector for stop retrying after a maximum number of attempts: Retry is first with 0.500 from keyword and 0.163 from vector, and the rank map says that 2 of the 10 results were found by one side only](docs/images/app/03-weighted-fusion.png)

### Found by one side only

`WithMaxTries` is third on the vector side and not among the 50 keyword candidates. The bar keeps the empty place of the missing side, and the rank map shows its single line.

![Result 6, WithMaxTries, marked Vector only: the keyword part of the bar is an empty dashed box labelled no keyword rank, the rank map highlights one line from rank 6 to vector rank 3, and the time panel lists the stages below](docs/images/app/04-one-side-only.png)

### Keyword mode

The exact name of a function. One side alone has no contributions to add, so the bar shows its raw score.

![Keyword search for AsRetryError in the source resilience: 4 results, the first is the Go function AsRetryError with the score 1.800 and the name highlighted in its comment and its signature](docs/images/app/05-keyword-mode.png)

### Vector mode

The same question by meaning alone. Words of the query are marked here too, although they did not decide the order.

![Vector search for stop retrying after a maximum number of attempts: the section MaxRetries of the go-retry README is first with similarity 0.814, followed by the method stop_after_attempt.__call__ with 0.798](docs/images/app/06-vector-mode.png)

### Rank map

The keyword rank on the left, the final place in the middle, the vector rank on the right. Ranks 11 to 50 are below the line. Here the fifth result is selected: 2nd by keyword, 47th by vector.

<img src="docs/images/app/07-rank-map.png" alt="Rank map of ten results: amber lines lead from keyword ranks to the fused places and violet lines from there to vector ranks; place 5 is highlighted with its lines to keyword rank 2 and vector rank 47, and the other lines are dimmed" width="376">

### Sources

What is indexed, with the number of chunks, the languages and the commit. A source opens to show its chunks by kind.

![Sources page with an uploaded ARCHITECTURE.md, the repository sethvargo/go-retry and the demo corpus resilience with 1,425 chunks, opened to show 146 functions, 795 methods, 209 classes, 236 sections and 39 paragraphs; the form to add a repository or a document is on the right](docs/images/app/08-sources.png)

### Ingestion in progress

A repository while it is being indexed. The steps and the bar follow the worker.

![Sources page while failsafe-lib/failsafe is indexed: fetch and parse are done, embed is running with 992 of 1,654 chunks, store is waiting, and the three ready sources are listed below](docs/images/app/09-ingestion.png)

### Narrow screens

At a width of 390 pixels, the settings, the rank map and the times fold into single lines above the results.

<img src="docs/images/app/10-narrow.png" alt="Hybrid search on a 390 pixel wide screen: the mode buttons fill the width, Settings, Rank map and Time are folded into one line each with a short summary, and the first result follows with its score bar and arithmetic" width="390">

## Tech stack

| Component | Path | Stack |
|---|---|---|
| api | [`backend/src/rankwise/api`](backend/src/rankwise/api) | Python 3.12, FastAPI, Pydantic, SQLAlchemy 2 (async) on psycopg 3 |
| search | [`backend/src/rankwise/search`](backend/src/rankwise/search) | PostgreSQL full text search, pgvector, RRF and weighted fusion |
| worker | [`backend/src/rankwise/ingest`](backend/src/rankwise/ingest) | Git, tree-sitter (Python, TypeScript, Go, Java), pypdf, isolated parser process |
| embeddings | [`backend/src/rankwise/embedding`](backend/src/rankwise/embedding) | ONNX Runtime on the CPU, `BAAI/bge-small-en-v1.5` (384 dimensions) |
| database | [`backend/migrations`](backend/migrations) | PostgreSQL 16 with pgvector, the only stateful dependency; Alembic migrations |
| web | [`web`](web) | React 19, TypeScript 6, Vite 8, wouter, valibot, highlight.js through lowlight; served by nginx |
| tests | [`backend/tests`](backend/tests), [`web/e2e`](web/e2e) | pytest, Hypothesis, Vitest, Testing Library, Playwright with axe |
| build and CI | [`deploy`](deploy), [`.github/workflows`](.github/workflows) | Docker Compose, uv, npm, Ruff, mypy, ESLint, Prettier, GitHub Actions |

## Quick start

**Requirements:** Docker with Docker Compose. The first build needs the internet, for the base images, the packages and the embedding model.

```sh
git clone https://github.com/ayberkaarda/rankwise.git
cd rankwise
docker compose -f deploy/docker-compose.yml up --build --detach --wait
bash scripts/smoke.sh
```

Compose starts PostgreSQL, the API, a worker and the web app, and queues the demo corpus. `scripts/smoke.sh` checks the running stack and waits until the corpus is indexed, which is CPU work: about two minutes on a desktop machine, and longer on a small or busy one. Then open <http://localhost:5480>.

| Service | Address |
|---|---|
| Web app | <http://localhost:5480> |
| API | <http://localhost:8480/api/health> |
| API reference | <http://localhost:8480/api/docs> (loads its scripts from a CDN) |
| PostgreSQL | `127.0.0.1:55480` |
| Grafana | <http://localhost:3480> |
| Prometheus | <http://localhost:9480> |
| Tempo | <http://localhost:3482/ready> (trace API, no pages) |
| OpenTelemetry collector | <http://localhost:4480> (accepts OTLP over HTTP) |

Search from the command line:

```sh
# Hybrid search with rank fusion, the default
curl -s -G http://localhost:8480/api/search \
  --data-urlencode 'q=stop retrying after a maximum number of attempts' -d k=3

# Weighted fusion, 70 % vector
curl -s -G http://localhost:8480/api/search \
  --data-urlencode 'q=stop retrying after a maximum number of attempts' \
  -d fusion=weighted -d alpha=0.7 -d k=3

# Keyword search only, with a required phrase and an excluded word
curl -s -G http://localhost:8480/api/search \
  --data-urlencode 'q="exponential backoff" -jitter' -d mode=keyword -d k=3
```

Add sources of your own, here a repository and a document:

```sh
# Both answer 202 with the id of the source
curl -s http://localhost:8480/api/sources -H 'Content-Type: application/json' \
  -d '{"kind": "repo", "uri": "https://github.com/sethvargo/go-retry"}'
curl -s http://localhost:8480/api/sources -F file=@docs/ARCHITECTURE.md

# All sources, and the progress of one (use an id returned above)
curl -s http://localhost:8480/api/sources
curl -s http://localhost:8480/api/sources/<source-id>/status
```

Stop the stack and delete its data:

```sh
docker compose -f deploy/docker-compose.yml down --volumes
```

### Running from source

Needs [uv](https://docs.astral.sh/uv/), Node.js 24, Git and Docker for the database. Each block runs in its own terminal, from the root of the repository.

```sh
# API on port 8480
docker compose -f deploy/docker-compose.yml up --detach --wait db
cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # downloads the pinned model into .models/
uv run alembic upgrade head
uv run uvicorn --factory rankwise.api.app:create_app --port 8480 --loop asyncio:SelectorEventLoop
```

```sh
# Worker
cd backend
uv run rankwise seed-demo   # queues the demo corpus
uv run rankwise worker      # ingests whatever is queued
```

```sh
# Web app on port 5480, passes /api on to port 8480
cd web
npm ci
npm run dev
```

The `--loop` option is needed on Windows only, where psycopg cannot use the default event loop. The settings are listed in [docs/search.md](docs/search.md#settings) and [docs/ingestion.md](docs/ingestion.md#limits-and-settings).

## Observability

The stack includes an OpenTelemetry collector, Prometheus, Tempo and Grafana with a provisioned dashboard. Grafana opens it without a login, and visitors can look but not change anything.

- **Metrics.** Search latency by mode (`rankwise_search_duration_seconds`) and by stage (`rankwise_search_stage_duration_seconds`), requests and errors, the ingestion queue (`rankwise_ingest_queue_jobs`), ingestion and experiment runs by outcome, and jobs that lost their worker (`rankwise_job_expired_leases_total`).
- **Traces.** One trace per request, with a span for each stage of the search: `embed`, `keyword`, `vector`, `fuse` and `explain`. Ingestions and experiments have traces too. A dot on the p95 panel or a duration in the table of recent searches opens its trace.
- **Logs.** The API and the worker write one JSON object per line, with the `trace_id`.

Queries, document text, file names and URLs never get into metrics, traces or logs. If the collector is down, everything else works as before.

<img src="docs/images/app/grafana.png" alt="Rankwise Grafana dashboard under load: p50 and p95 of keyword, vector and hybrid searches and the number of searches at the top; p50 and p95 by mode over time with a dot per traced search; the mean time of the stages embed, keyword, vector, fuse and explain for each mode; a table of recent slow searches; requests and errors per second; ingestion queue, chunks stored per minute, runs by outcome and mean time per ingestion stage; experiment runs by outcome and jobs that lost their worker" width="900">

Every metric, the trace layout, the settings and the measured overhead are in [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md).

## Running tests

```sh
docker compose -f deploy/docker-compose.yml up --detach --wait db

cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # once
uv run ruff check && uv run ruff format --check && uv run mypy
export RANKWISE_TEST_DATABASE_URL=postgresql+psycopg://rankwise:rankwise@127.0.0.1:55480/rankwise
uv run pytest                # all tests
uv run pytest tests/unit     # needs neither the database nor the model

cd ../web
npm ci
npm run lint && npm run format:check && npm run typecheck && npm test && npm run build
npx playwright install --only-shell chromium   # once
npm run e2e                                    # headless, against the build with a mocked API
RANKWISE_WEB_URL=http://127.0.0.1:5480 npm run e2e   # the same tests against a fresh running stack
```

The integration tests create and drop their own databases on that server, and fail when the variable is missing. A few tests of system limits run on Linux only and are skipped elsewhere.

## CI

One workflow, `CI`, runs on pull requests and on pushes to `main`, with a read-only token:

- **backend:** Ruff, the format check, mypy in strict mode, then all tests against PostgreSQL with pgvector and the real embedding model.
- **web:** on Node.js 24, ESLint, Prettier, the type check, unit tests, the build and the headless browser tests.
- **images and smoke test:** checks the shell scripts with ShellCheck, builds both images, starts the whole Compose stack and runs `scripts/smoke.sh`, which waits until the demo corpus is ingested.

## Security notes

Rankwise is meant for your own machine. **There is no sign-in:** whoever reaches the port can search everything and add sources.

- **Loopback only.** Compose binds the web app, the API and PostgreSQL to `127.0.0.1`. The database password is a fixed demo value, and the services connect as a superuser. Change both, and put a reverse proxy with authentication in front before anyone else can reach it.
- **Repository addresses.** Only `https` to a public host name, without credentials. Every resolved address must be public, and Git is pinned to the addresses that were checked, so a second DNS answer cannot lead it to an internal service. Redirects are refused.
- **Repository content.** The commit is read from a bare repository. Nothing is checked out, so hooks, filters, submodules and symbolic links have no effect.
- **Files.** Each one is parsed in a child process without credentials, with a deadline and a memory limit of 1 GiB on Linux. It still has network access.
- **Page.** Search results show text from any repository, so the Content Security Policy lets the page load and run only its own files.
- **Limits.** Uploads, downloads, files, text, chunks, waiting jobs and the time of a search are all bounded ([Limits and settings](docs/ingestion.md#limits-and-settings)).

Every threat that was considered, with the answer to it, is listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#untrusted-input).

## Project status

| Phase | Scope | Status |
|---|---|---|
| P0 | Skeleton: API, database schema, web page, Compose stack, CI | Done |
| P1 | Ingestion: repositories and documents, syntax-aware chunks, local embeddings, worker and queue | Done |
| P2 | Search: keyword, vector and hybrid, two fusion methods, explanations, time per stage | Done |
| P3 | Web app: search, explanation, rank map and sources | Done |

Evaluation experiments, benchmarks and a Grafana stack are in progress and not part of this version; until they have run, nothing here says that one strategy ranks better than another ([docs/STATUS.md](docs/STATUS.md)).

### Known limitations

- **Rank fusion prefers agreement.** With the defaults, a chunk that only one side found never ranks above one that both found. Weighted fusion does not have this bound ([Fusion](docs/search.md#fusion)).
- **Not BM25.** Rare words count no more than common ones on the keyword side, and long chunks are not corrected for their length.
- **English.** The text search configuration and the embedding model are English. Other languages are indexed, but not stemmed properly.
- **Names are single words.** `withJitter` is one word to the keyword side, so `jitter` does not find it there, and a file path is one word as well, so a folder name does not select the files in it ([Query syntax](docs/search.md#query-syntax)).
- **Long chunks have partial vectors.** The model reads 512 tokens. In the demo corpus, 39 of 1,425 chunks are longer, and their vector covers the beginning only.
- **Four programming languages.** Code in other languages is skipped, and so are files with syntax errors. Constants, variables and type aliases have no chunk of their own.
- **Results can be out of date while a source is updated.** Until the update has succeeded, searches use the version indexed before. After a failed update that stays so until the next successful one.
- **Public repositories only.** The default branch is read; there is no choice of branch and no sign-in to a Git host.
- **Sources cannot be deleted.** Neither the page nor the API can remove one yet.

## Project structure

```text
rankwise/
├── backend/
│   ├── src/rankwise/
│   │   ├── api/           FastAPI application: health, sources and search
│   │   ├── search/        Query syntax, candidates, fusion, matched words
│   │   ├── ingest/        Queue, worker, Git access, chunkers, parser process
│   │   ├── embedding/     Pinned model files and the ONNX embedder
│   │   ├── evaluation/    Retrieval metrics: recall, MRR and nDCG
│   │   └── db/            Tables and sessions
│   ├── migrations/        Alembic migrations
│   └── tests/             Unit and integration tests
├── web/                   React app with unit tests, and Playwright tests in e2e/
├── demo/
│   ├── corpus/            Pinned files of fourteen open source projects, each under its own licence
│   └── golden/            53 queries with hand-labelled answers over that corpus
├── deploy/                Compose file, Dockerfiles and the nginx configuration
├── scripts/               smoke.sh for a running stack
├── docs/                  Architecture, search, ingestion, status, decision records, screenshots
└── .github/workflows/     CI: backend, web, images and smoke test
```

## Documentation

| Document | Contents |
|---|---|
| [docs/search.md](docs/search.md) | Search API: query syntax, both sides, fusion arithmetic, filters, response, timings, errors, settings |
| [docs/ingestion.md](docs/ingestion.md) | Sources: what is accepted, stages, code and prose chunks, chunk keys, embedding, limits and settings |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Target design, deployment, the worker and its queue, untrusted input, data model |
| [docs/STATUS.md](docs/STATUS.md) | What is done and what is in progress |
| [docs/adr/](docs/adr/) | Decision records: [0001](docs/adr/0001-rank-based-fusion.md) rank-based fusion, [0002](docs/adr/0002-syntax-aware-code-chunks.md) syntax-aware code chunks, [0003](docs/adr/0003-local-embeddings.md) local embeddings |
| [demo/corpus](demo/corpus/README.md) | Origin, commit and licence of every file in the demo corpus |
| [demo/golden](demo/golden/README.md) | The golden query set: format, chunk keys and labelling rules |

## Contributing

This is a personal portfolio project and is not open for outside contributions at the moment; issues and suggestions are welcome. The workflow is one branch per change, small focused commits, and green CI before merge.

## License

Released under the [MIT License](LICENSE). The files in [`demo/corpus`](demo/corpus/README.md) keep the licences of their projects, and the fonts of the web app are under the [SIL Open Font License](web/public/fonts/OFL.txt).
