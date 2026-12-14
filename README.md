<div align="center">

# Rankwise

**A search engine for source code and documents that combines keyword and vector search and shows its work: for every result you see which side found it, at which rank, and the sum that put it there. It runs on your own machine, with PostgreSQL and a small embedding model on the CPU.**

English | [Türkçe](README.tr.md)

[![CI](https://github.com/ayberkaarda/rankwise/actions/workflows/ci.yml/badge.svg)](https://github.com/ayberkaarda/rankwise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="docs/images/app/01-search-hybrid.png" alt="Rankwise search page in the dark theme for the query add random jitter to the delay in hybrid mode: the first result is the Java method RetryPolicyBuilder.withJitter with a bar split into a keyword part of 0.0164 and a vector part of 0.0161, the sum 0.0325 written out, and a code excerpt with the matched words highlighted; on the right a rank map connects the keyword rank, the fused rank and the vector rank of all ten results" width="900">

</div>

> **Pre-release.** Ingestion, search and the web app work end to end: Git repositories and documents are split into chunks by syntax and by heading, embedded locally, searched by keyword, by vector or by both, and every result explains its rank. Experiments over 53 labelled queries compare the strategies, and metrics, traces and a Grafana dashboard show what the stack is doing. The results are in [Benchmarks](#benchmarks), what is missing in [Known limitations](#known-limitations).

**Worth a look:**

- **The result is published as it came out.** Rank fusion, the default, only ties with plain vector search on the demo corpus: 0.606 against 0.606 in nDCG@10. Weighted fusion with 70 % vector is the one variant shown to be better. The variants were fixed before the first run, and each difference comes with a 95 % interval ([Benchmarks](#benchmarks), [docs/benchmarks.md](docs/benchmarks.md)).
- **Every score can be checked by hand.** The response carries the rank, the raw score and the contribution of each side, and the page writes out the sum: `1/(60 + 8) + 1/(60 + 1) = 0.0147 + 0.0164 = 0.0311`. The bars are drawn from the same numbers ([Response](docs/search.md#response)).
- **What rank fusion cannot do is written down.** With the usual constant of 60 and 50 candidates per side, a chunk that only one side found can never rank above one that both found, however good it is. The decision record derives it, and switching the page to weighted fusion shows the difference ([ADR-0001](docs/adr/0001-rank-based-fusion.md#one-sided-and-two-sided-hits)).
- **Highlights come from the parser that matched.** The marked words are located with PostgreSQL's own text parser and dictionaries, not with a second guess in the browser, so `retrying` marks `retries` and a phrase is marked only where it really occurs ([Response](docs/search.md#response)).
- **Code is cut at functions, not at line 50.** tree-sitter splits Python, TypeScript, Go and Java into functions, methods and types. Each chunk is a run of whole source lines with a readable key such as `go-retry/backoff.go#WithJitter` that survives a new ingestion ([Chunk keys](docs/ingestion.md#chunk-keys), [ADR-0002](docs/adr/0002-syntax-aware-code-chunks.md)).
- **PostgreSQL is the index and the queue.** Full text, vectors and jobs live in one database. A worker claims a source with `FOR UPDATE SKIP LOCKED`, holds a lease and names its token in every write, so a worker that lost its claim cannot overwrite newer work, and new chunks replace the old ones in one transaction ([Ingestion](docs/ARCHITECTURE.md#ingestion)).
- **Repositories are treated as hostile.** Git is pinned to public addresses that were checked, follows no redirects and never checks anything out. Every file is parsed in a separate process without credentials, with a time limit and, on Linux, a memory limit ([Untrusted input](docs/ARCHITECTURE.md#untrusted-input)).
- **No outside service.** The model is pinned by revision and SHA-256, downloaded when the image is built and verified again when it is loaded. After that, only adding a repository needs the internet ([ADR-0003](docs/adr/0003-local-embeddings.md)).

## Demo

<img src="docs/images/app/demo.webp" alt="Recording of Rankwise: the access token, hidden behind dots, is pasted into the sign-in page, then the query stop retrying after a maximum number of attempts is typed and answered in hybrid mode, a result is followed in the rank map, the mode changes to keyword, vector and back to hybrid, weighted fusion moves the results to new places, the balance is dragged towards the vector side, a result that only vector search found is shown, and then the comparison page of an experiment with the differences to vector search and their intervals, the scores by kind of query and the wins and losses per query" width="900">

The recording shows the real app with the bundled demo corpus. After signing in, the same question is ranked by rank fusion, by each side alone and by weighted fusion, and the results slide to their new places. `WithMaxTries` is found by the vector side only: rank fusion leaves it out of the first ten, weighted fusion brings it in. At the end, the comparison page shows how the strategies do over all 53 labelled queries.

## Features

- **Three search modes.** Keyword search with `ts_rank_cd` over PostgreSQL full text, vector search with pgvector, and hybrid search that runs both at the same time ([docs/search.md](docs/search.md)).
- **Two ways to combine them.** Reciprocal rank fusion, which looks at ranks only, and weighted fusion, which normalises the scores and has a balance you can drag.
- **An explanation for every result.** Rank, raw score and contribution of each side, matched terms with their places in the text, and a sentence that says what happened, such as "Vector only" or "Both sides agree".
- **Rank map.** The first ten results with lines to their keyword and vector ranks. Pointing at a result follows its lines.
- **Query syntax.** `"a phrase"` is required, `-word` is excluded, `OR` separates alternatives, and plain words are optional, so one missing word does not empty the results. Phrases and exclusions hold for the vector side too ([Query syntax](docs/search.md#query-syntax)).
- **Repositories and documents.** Public Git repositories by URL, and Markdown, PDF and text files by upload, from the page or the API ([docs/ingestion.md](docs/ingestion.md)).
- **Sign-in.** One access token for the installation, made at the first start. The page exchanges it for a session that *Sign out* ends, scripts send it as a header ([Sign-in](docs/ARCHITECTURE.md#sign-in)).
- **Background ingestion.** A separate worker fetches, parses, embeds and stores, and the sources page follows its progress. Submitting a commit that is already indexed does not process it again.
- **Experiments.** Up to twelve variants of mode, fusion, weight, RRF constant and candidates run over a set of labelled queries. The page shows nDCG, recall, MRR and latency, the difference to the best single mode with its interval, the scores by kind of query, and the wins and losses query by query, each with a link to its search ([Evaluation](docs/ARCHITECTURE.md#evaluation)).
- **Your own query sets.** A YAML file with queries and the keys of the right chunks is checked and loaded with `rankwise load-golden`, which accepts a source ID, address or unambiguous name and prints the selected source ([Your own queries](docs/benchmarks.md#your-own-queries)).
- **Time per stage.** Every answer says how long embedding, both searches, the fusion and the explanation took on the server.
- **Links to a ranking.** Query, mode, fusion, balance and source are part of the page address, and the back button steps through them.
- **Made to be read.** A dark and a light theme, a layout for phones, keyboard and screen reader support, and no motion for those who turned it off. The browser tests check both themes at two widths with axe.
- **A demo corpus.** Parts of fourteen open source projects about retries, rate limits and circuit breakers, 1,425 chunks, ingested and measured on the first start ([demo/corpus](demo/corpus/README.md)).
- **Observability.** Metrics, traces and structured logs of the API and the worker, with a ready Grafana dashboard, and without the text of any query ([docs/OBSERVABILITY.md](docs/OBSERVABILITY.md)).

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
    SRC["Sources and experiments<br/>accepts and limits"]
  end
  subgraph PG["PostgreSQL 16 + pgvector"]
    CH[("chunk<br/>text, tsvector (GIN), vector (HNSW)")]
    JOB[("source, experiment<br/>state and job queue")]
  end
  subgraph Work["Worker"]
    ED["Chunk embedding<br/>ONNX Runtime"]
    PAR["Parser process<br/>tree-sitter, Markdown, PDF"]
    GIT["Git fetch<br/>nothing checked out"]
    EXP["Experiment<br/>the same search, scored and timed"]
  end
  HOST["Public Git host"]
  OTEL["OpenTelemetry collector<br/>Prometheus, Tempo, Grafana"]

  UI & CLI --> Q
  UI & CLI --> SRC
  Q --> EQ
  Q --> FU
  Q -- "top 50 per side" --> CH
  SRC --> JOB
  JOB -- "claim (SKIP LOCKED), lease" --> GIT
  JOB --> EXP
  HOST -- https --> GIT
  GIT --> PAR --> ED
  ED -- "replace in one transaction" --> CH
  EXP --> CH
  Server & Work -. "metrics, traces" .-> OTEL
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
    A->>P: nearest vectors by cosine distance, top 50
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

### Sign-in

The first page asks for the access token of the installation and shows the command that prints it. After that, the browser stays signed in for twelve hours, unless you press *Sign out* or the API restarts.

![Sign-in page in the dark theme: the command that prints the access token, a field for it with a Show button, the button Sign in and the note that you stay signed in for 12 hours; an amber and a violet line meet in front of the field](docs/images/app/14-sign-in.png)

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

![Sources page while failsafe-lib/failsafe is indexed: fetch and parse are done, embed is running with 608 of 1,654 chunks, store is waiting, and the three ready sources are listed below](docs/images/app/09-ingestion.png)

### Experiments

Every experiment with its variants and its best score. The second one is the default experiment of the demo, which runs by itself on the first start.

![Experiments page with two rows: Three modes, running, with the variants Keyword, Vector and Hybrid and no result yet, and Keyword, vector and hybrid, done, with six variants, the best nDCG@10 of 0.673 for Hybrid weighted 0.7 and the query set resilience](docs/images/app/11-experiments.png)

### Comparison

The result in one sentence, then the difference of every variant to vector search with its interval. Where a line crosses zero, the queries do not show which of the two is better, and the page says so.

![Comparison page of the default experiment over 53 queries: Hybrid weighted 0.7 has the highest nDCG@10, 0.673, and is marked Better with +0.067 and an interval from +0.025 to +0.116; Hybrid weighted 0.5, Hybrid RRF, Hybrid weighted 0.3 and Keyword are marked No difference shown, with intervals that cross zero](docs/images/app/12-comparison.png)

### Wins and losses

One bar per query for any two variants. Pointing at a bar names the query, and the table below links every score to its search.

![Wins and losses of Hybrid weighted 0.7 against Vector: 18 queries higher, 26 tied, 9 lower; the second bar is selected and shows withBackoff error delay must be < the maxDelay with 1.00 against 0.43; below, the table of queries starts where Hybrid weighted 0.7 loses most](docs/images/app/13-wins-and-losses.png)

### Narrow screens

At a width of 390 pixels, the settings, the rank map and the times fold into single lines above the results.

<img src="docs/images/app/10-narrow.png" alt="Hybrid search on a 390 pixel wide screen: the mode buttons fill the width, Settings, Rank map and Time are folded into one line each with a short summary, and the first result follows with its score bar and arithmetic" width="390">

## Tech stack

| Component | Path | Stack |
|---|---|---|
| api | [`backend/src/rankwise/api`](backend/src/rankwise/api) | Python 3.12, FastAPI, Pydantic, SQLAlchemy 2 (async) on psycopg 3 |
| search | [`backend/src/rankwise/search`](backend/src/rankwise/search) | PostgreSQL full text search, pgvector, RRF and weighted fusion |
| worker | [`backend/src/rankwise/ingest`](backend/src/rankwise/ingest) | Git, tree-sitter (Python, TypeScript, Go, Java), pypdf, isolated parser process |
| evaluation | [`backend/src/rankwise/evaluation`](backend/src/rankwise/evaluation) | Recall, MRR and nDCG, paired bootstrap with NumPy, golden sets in YAML |
| embeddings | [`backend/src/rankwise/embedding`](backend/src/rankwise/embedding) | ONNX Runtime on the CPU, `BAAI/bge-small-en-v1.5` (384 dimensions) |
| database | [`backend/migrations`](backend/migrations) | PostgreSQL 16 with pgvector, holds all data of the app; Alembic migrations |
| web | [`web`](web) | React 19, TypeScript 6, Vite 8, wouter, valibot; served by nginx |
| observability | [`deploy/observability`](deploy/observability) | OpenTelemetry SDK and collector, Prometheus, Tempo, Grafana |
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

Compose starts PostgreSQL, the API, a worker, the web app and the observability services, and queues the demo corpus with its experiment. `scripts/smoke.sh` checks the running stack, waits until the corpus is indexed and measured, and prints the table of results. That is CPU work: about a minute and a half on a quiet desktop machine, and several minutes on a small or busy one.

The page and the API ask for an access token. The first start makes a random one, and this prints it:

```sh
docker compose -f deploy/docker-compose.yml exec -T db access-token
```

Open <http://localhost:5480> and sign in with it. The browser then stays signed in for twelve hours, or until you sign out or the API restarts.

| Service | Address | Access |
|---|---|---|
| Web app | <http://localhost:5480> | Access token, exchanged for a session |
| API | <http://localhost:8480/api> | Access token as a bearer token. [`/api/health`](http://localhost:8480/api/health) is open |
| API reference | <http://localhost:8480/api/docs> | Open. *Authorize* takes the access token for trying requests |
| PostgreSQL | `127.0.0.1:55480` | Password, made at the first start |
| Grafana | <http://localhost:3480> | No login, read only |
| Prometheus | <http://localhost:9480> | No login |
| Tempo | <http://localhost:3482/ready> (trace API, no pages) | No login |
| OpenTelemetry collector | <http://localhost:4480> (accepts OTLP over HTTP) | No login |

To change the token while the stack runs:

```sh
docker compose -f deploy/docker-compose.yml exec -T db access-token --new </dev/null   # another random one
docker compose -f deploy/docker-compose.yml restart api                                # uses it, and ends all sessions
```

For one of your own, use `--set < token.txt` instead of `--new`, with the token in that file. It has 24 to 1024 characters out of `A-Z a-z 0-9 . _ ~ + / = -` and has to be random, for example from a password manager: its length is the only thing that stops guessing. Neither way puts the token into the Compose configuration, the environment of a container or a log. `RANKWISE_ACCESS_TOKEN` has no effect on the stack. It is for running the API from source, and tells `scripts/smoke.sh` and the browser tests the token of a running stack.

Search from the command line. The function `api` is `curl` with the access token, for this and all examples below. It passes the token on standard input, because other users of the computer can see the arguments of a running command. It needs Bash or Zsh:

```sh
TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
api() { curl -s --config - "$@" <<<"oauth2-bearer = $TOKEN"; }

# Hybrid search with rank fusion, the default
api -G http://localhost:8480/api/search \
  --data-urlencode 'q=stop retrying after a maximum number of attempts' -d k=3

# Weighted fusion, 70 % vector
api -G http://localhost:8480/api/search \
  --data-urlencode 'q=stop retrying after a maximum number of attempts' \
  -d fusion=weighted -d alpha=0.7 -d k=3

# Keyword search only, with a required phrase and an excluded word
api -G http://localhost:8480/api/search \
  --data-urlencode 'q="exponential backoff" -jitter' -d mode=keyword -d k=3
```

Add sources of your own, here a repository and a document:

```sh
# Both answer 202 with the id of the source
api http://localhost:8480/api/sources -H 'Content-Type: application/json' \
  -d '{"kind": "repo", "uri": "https://github.com/sethvargo/go-retry"}'
api http://localhost:8480/api/sources -F file=@docs/ARCHITECTURE.md

# All sources, and the progress of one (use an id returned above)
api http://localhost:8480/api/sources
api http://localhost:8480/api/sources/<source-id>/status
```

Compare strategies over the labelled queries of the demo, or use *New experiment* on the page:

```sh
# The query sets, with their ids
api http://localhost:8480/api/eval-sets

# Start an experiment (answers 202 with its id)
api http://localhost:8480/api/experiments -H 'Content-Type: application/json' -d '{
  "name": "Three modes",
  "eval_set_id": "<eval-set-id>",
  "variants": [
    {"label": "Keyword", "mode": "keyword"},
    {"label": "Vector", "mode": "vector"},
    {"label": "Hybrid", "mode": "hybrid"}
  ]}'

# Its progress, and its results when it is done
api http://localhost:8480/api/experiments/<experiment-id>
```

Stop the stack and delete its data:

```sh
docker compose -f deploy/docker-compose.yml down --volumes
```

**Coming from an earlier version?** Start the stack as above. Its data stays: the tables go to their new owner, and the old fixed password `rankwise` stops working. The way back is closed, because earlier versions need that password. The API now needs an access token, so scripts of your own have to send it. If Docker says that all its address pools are in use, `docker network prune` removes the networks that nothing uses.

### Running from source

Needs [uv](https://docs.astral.sh/uv/), Node.js 24, Git and Docker for the database. Each block runs in its own terminal, from the root of the repository.

```sh
# PostgreSQL on port 55480, and its roles
docker compose -f deploy/docker-compose.yml up --build --detach --wait db gateway-ops
docker compose -f deploy/docker-compose.yml run --rm roles
```

```sh
# API on port 8480
export RANKWISE_DATABASE_URL="$(docker compose -f deploy/docker-compose.yml exec -T db database-url </dev/null)"
export RANKWISE_ACCESS_TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # downloads the pinned model into .models/
uv run alembic upgrade head
uv run uvicorn --factory rankwise.api.app:create_app --port 8480 --loop asyncio:SelectorEventLoop
```

```sh
# Worker
export RANKWISE_DATABASE_URL="$(docker compose -f deploy/docker-compose.yml exec -T db database-url </dev/null)"
cd backend
uv run rankwise seed-demo   # queues the demo corpus and its experiment
uv run rankwise worker      # ingests and measures whatever is queued
```

```sh
# Web app on port 5480, passes /api on to port 8480
cd web
npm ci
npm run dev
```

The password of the database and the access token are different in every installation. `database-url` prints the address with the password, and `access-token` the token, with which you also sign in to the page. The API does not start without one. From source, both processes work as the owner of the tables, and outside Linux the parser process has no sandbox ([Security notes](#security-notes)). The `--loop` option is needed on Windows only, where psycopg cannot use the default event loop. The settings are listed in [docs/search.md](docs/search.md#settings) and [docs/ingestion.md](docs/ingestion.md#limits-and-settings).

## Observability

The stack includes an OpenTelemetry collector, Prometheus, Tempo and Grafana with a provisioned dashboard. Grafana opens it without a login, and visitors can look but not change anything.

- **Metrics.** Search latency by mode (`rankwise_search_duration_seconds`) and by stage (`rankwise_search_stage_duration_seconds`), requests and errors, the ingestion queue (`rankwise_ingest_queue_jobs`), ingestion and experiment runs by outcome, and jobs that lost their worker (`rankwise_job_expired_leases_total`).
- **Traces.** One trace per request, with a span for each stage of the search: `embed`, `keyword`, `vector`, `fuse` and `explain`. Ingestions and experiments have traces too. A dot on the p95 panel or a duration in the table of recent searches opens its trace.
- **Logs.** The API and the worker write one JSON object per line, with the `trace_id`.

Queries, document text, file names and URLs never get into metrics, traces or logs. If the collector is down, everything else works as before.

<img src="docs/images/app/grafana.png" alt="Rankwise Grafana dashboard under load: p50 and p95 of keyword, vector and hybrid searches and the number of searches at the top; p50 and p95 by mode over time with a dot per traced search; the mean time of the stages embed, keyword, vector, fuse and explain for each mode; a table of recent slow searches; requests and errors per second; ingestion queue, chunks stored per minute, runs by outcome and mean time per ingestion stage; experiment runs by outcome and jobs that lost their worker" width="900">

Every metric, the trace layout, the settings and the measured overhead are in [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md).

## Benchmarks

Six variants over 53 labelled queries and the 1,425 chunks of the demo corpus, measured on 14 December 2026 on one desktop machine (AMD Ryzen 5 7600, Docker Desktop on Windows, PostgreSQL 16 with pgvector, a browser open in the background). The variants were fixed before the first run.

| Variant | nDCG@10 | Recall@10 | MRR@10 | Difference to vector, 95 % interval | p50 / p95 (ms) |
|---|---:|---:|---:|---:|---:|
| Keyword | 0.493 | 0.533 | 0.552 | -0.112 (-0.226 to +0.004) | 13.3 / 21.9 |
| Vector | 0.606 | 0.701 | 0.659 | | 21.7 / 37.2 |
| Hybrid RRF (default) | 0.606 | 0.701 | 0.661 | +0.000 (-0.070 to +0.072) | 28.1 / 46.0 |
| Hybrid weighted, 30 % vector | 0.584 | 0.648 | 0.639 | -0.022 (-0.114 to +0.076) | 28.7 / 44.4 |
| Hybrid weighted, 50 % vector | 0.642 | 0.718 | 0.689 | +0.036 (-0.027 to +0.104) | 28.3 / 43.5 |
| Hybrid weighted, 70 % vector | **0.673** | **0.737** | **0.730** | **+0.067 (+0.025 to +0.116)** | 26.2 / 41.9 |

**The default does not win.** Rank fusion ties with vector search. Only weighted fusion with 70 % vector is shown to be better, because only its interval stays above zero.

**Why.** Rank fusion gives both sides the same say. For `respond with HTTP 429 and a Retry-After header in a Node server`, that helps: keyword search has the answer 1st, vector search 6th, the fusion 1st. For `ready-made logger that reports the error and how long until the next try`, it hurts: vector search has an answer 2nd, keyword search does not find it, and the fusion puts it 14th. Weighted fusion keeps the 1st place in one case and the 2nd in the other.

**Paraphrases are weak everywhere.** For the 13 questions that avoid the words of the code, no variant reaches an nDCG@10 of 0.20. Vector search is best with 0.199, and keyword search gets 0.043.

Rank fusion stays the default all the same: it has no weight to tune for each corpus, and 70 % was the best of three weights on this one. If you have labelled queries, measure your own. This is one corpus with 53 queries, and each interval stands for one comparison, without a correction for making five.

Quality was identical in every run. The times are from the last of three runs, whose medians differ by at most 3.5 ms per variant. `scripts/smoke.sh` prints this table for your machine, and *Run again* on the experiment repeats it.

Scores by kind of query, the time of each stage, index sizes, the procedure and the limits of these numbers are in [docs/benchmarks.md](docs/benchmarks.md).

## Running tests

```sh
docker run --detach --name rankwise-test-db --env POSTGRES_PASSWORD=postgres \
  --publish 127.0.0.1:55481:5432 pgvector/pgvector:pg16

cd backend
uv sync
uv run python -m rankwise.embedding.artifacts   # once
uv run ruff check && uv run ruff format --check && uv run mypy
export RANKWISE_TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:55481/postgres
uv run pytest                # all tests
uv run pytest tests/unit     # needs neither the database nor the model

cd ../web
npm ci
npm run lint && npm run format:check && npm run typecheck && npm test && npm run build
npx playwright install --only-shell chromium   # once
npm run e2e                                    # headless, against the build with a mocked API

# The same tests against a fresh running stack
export RANKWISE_ACCESS_TOKEN="$(docker compose -f ../deploy/docker-compose.yml exec -T db access-token </dev/null)"
RANKWISE_WEB_URL=http://127.0.0.1:5480 npm run e2e

docker rm --force --volumes rankwise-test-db
```

The integration tests create and drop their own databases and roles on that server, which needs a superuser and therefore is not the one of the stack. They fail when the variable is missing. A few tests of system limits run on Linux only and are skipped elsewhere.

## CI

One workflow, `CI`, runs on pull requests and on pushes to `main`, with a read-only token:

- **backend:** Ruff, the format check, mypy in strict mode, then all tests against PostgreSQL with pgvector and the real embedding model.
- **web:** on Node.js 24, ESLint, Prettier, the type check, unit tests, the build and the headless browser tests.
- **images and smoke test:** checks the shell scripts with ShellCheck and that every image is pinned by its digest, builds the images, starts the whole Compose stack and runs `scripts/smoke.sh`, which signs in and out, waits until the demo corpus is ingested and its experiment is done, then follows a search through Tempo and Prometheus. `scripts/check-isolation.sh` then tries from inside the containers what they must not be able to do, and `scripts/check-rotation.sh` changes the access token and makes sure that the old one is worthless.

## Security notes

Rankwise is meant for your own machine. **There is one access token and no accounts:** whoever has it can search everything, add sources and start experiments.

- **Sign-in.** Every address of the API needs the token or a session, apart from the health check, the sign-in itself and the API reference. The token is random, and one of your own has to be as well. The browser gets a random session in a cookie that no script can read and that says nothing about the token. After ten wrong tokens in a minute, further wrong ones get the answer 429. That is a hint and no protection: every token is still compared, so that nobody can lock you out, and only its length stops guessing. Tokens and sessions are in no log, trace or metric.
- **Cookies know no ports.** A browser sends the cookies of `localhost` to every port of `localhost`. If you open an address below `/api` of another program there, that program receives your session, and with it full access: it can read everything, add sources and start experiments, until you sign out or the twelve hours are over. The check for requests from other origins does not help, because the program sends them itself and not your browser. Using `http://127.0.0.1:5480` for Rankwise prevents this only if you open the other program as `localhost` and never as `127.0.0.1`, because to a browser those are two hosts. A page that you merely have open on another port, without its program receiving the cookie, cannot change anything in Rankwise.
- **Loopback only.** Compose binds every port to `127.0.0.1`, also those of Grafana, Prometheus, Tempo and the collector. Those four have no login, so every program and every user of your machine can read the measurements. Nginx accepts only loopback host names and addresses, and the API allows exact host names from `RANKWISE_ALLOWED_HOSTS` (a JSON list). Before anyone else can reach the page, put a reverse proxy with TLS in front, because the token and the session would otherwise cross the network readable.
- **Database.** The migrations, the API and the worker each have a role of their own, with the rights they need and no superuser among them. Their passwords are made at the first start, and each container can read only its own. The superuser cannot log in over the network.
- **Networks.** The containers are on separate networks, so the worker cannot reach Grafana or the API, and the web server reaches the API only. The worker alone has a way to the internet, for Git. On Docker Desktop, that way also leads to the ports on your machine.
- **Containers.** None runs as root. The API, the worker, the web server and the database have no capabilities, a read-only file system and limits on processes, the first three also on memory.
- **Repository addresses.** Only `https` to a public host name, without credentials. Every resolved address must be public, and Git is pinned to the addresses that were checked, so a second DNS answer cannot lead it to an internal service. Redirects are refused.
- **Repository content.** The commit is read from a bare repository. Nothing is checked out, so hooks, filters, submodules and symbolic links have no effect.
- **Files.** Each one is parsed in a child process without credentials, with a deadline. On Linux, and so in the containers, it has a memory limit of 1 GiB, and a seccomp filter leaves it nothing but computing: no network, no files, no other processes. On Windows and macOS, when run from source, it has neither the limit nor the filter.
- **Page.** Search results show text from any repository, so the Content Security Policy lets the page load and run only its own files. The API refuses unsafe browser requests from any other origin before reading the body.
- **Telemetry.** Metrics, traces and logs contain no query, document text, file name or URL, and they stay in the stack. Git failures log the subcommand and exit status only. The collector takes measurements from every process on your machine, so a local program can add false ones. Do not rely on the dashboard as evidence.
- **Limits.** Uploads, downloads, files, text, waiting jobs, the size of the whole index and the time of a request to the database are all bounded ([Limits and settings](docs/ingestion.md#limits-and-settings)).

Every threat that was considered, with the answer to it, is listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#untrusted-input).

## Project status

| Phase | Scope | Status |
|---|---|---|
| P0 | Skeleton: API, database schema, web page, Compose stack, CI | Done |
| P1 | Ingestion: repositories and documents, syntax-aware chunks, local embeddings, worker and queue | Done |
| P2 | Search: keyword, vector and hybrid, two fusion methods, explanations, time per stage | Done |
| P3 | Web app: search, explanation, rank map and sources | Done |
| P4 | Evaluation: golden query set, experiments, intervals, comparison page, benchmarks | Done |
| P5 | Observability: metrics, traces, structured logs, Grafana dashboard | Done |
| After P5 | Sign-in: one access token, sessions in the browser | Done |

### Known limitations

- **Measured on one corpus.** 53 queries over fourteen libraries about one topic. The order of the strategies can be different for your code ([Limits of these numbers](docs/benchmarks.md#limits-of-these-numbers)).
- **Paraphrased questions are weak.** A question that shares no words with the code or its comments often misses the right chunk, whatever the strategy ([By kind of query](docs/benchmarks.md#by-kind-of-query)).
- **Rank fusion prefers agreement.** With the defaults, a chunk that only one side found never ranks above one that both found. Weighted fusion does not have this bound ([Fusion](docs/search.md#fusion)).
- **Not BM25.** Rare words count no more than common ones on the keyword side, and long chunks are not corrected for their length.
- **English.** The text search configuration and the embedding model are English. Other languages are indexed, but not stemmed properly.
- **Names are single words.** `withJitter` is one word to the keyword side, so `jitter` does not find it there, and a file path is one word as well, so a folder name does not select the files in it ([Query syntax](docs/search.md#query-syntax)).
- **Long chunks have partial vectors.** The model reads 512 tokens. In the demo corpus, 39 of 1,425 chunks are longer, and their vector covers the beginning only.
- **Four programming languages.** Code in other languages is skipped, and so are files with syntax errors. Constants, variables and type aliases have no chunk of their own.
- **Results can be out of date while a source is updated.** Until the update has succeeded, searches use the version indexed before. After a failed update that stays so until the next successful one.
- **Public repositories only.** The default branch is read; there is no choice of branch and no sign-in to a Git host.
- **Sources and experiments cannot be deleted.** Neither the page nor the API can remove one yet.
- **One token for everybody.** There are no accounts, roles or rights, and no record of who did what. Sessions are kept in the memory of the API, so a restart ends them.
- **One job at a time.** The worker runs an ingestion or an experiment, never both, so that measured times are not disturbed. Ingestions normally go first, and a claimable experiment gets a turn after at most three ingestions. A running experiment steps aside for waiting ingestions at most twice.

## Project structure

```text
rankwise/
├── backend/
│   ├── src/rankwise/
│   │   ├── api/           FastAPI application: sign-in, health, sources, search and experiments
│   │   ├── search/        Query syntax, candidates, fusion, matched words
│   │   ├── ingest/        Queue, worker, Git access, chunkers, parser process
│   │   ├── embedding/     Pinned model files and the ONNX embedder
│   │   ├── evaluation/    Golden sets, experiments, metrics and intervals
│   │   └── db/            Tables and sessions
│   ├── migrations/        Alembic migrations
│   └── tests/             Unit and integration tests
├── web/                   React app with unit tests, and Playwright tests in e2e/
├── demo/
│   ├── corpus/            Pinned files of fourteen open source projects, each under its own licence
│   └── golden/            53 queries with hand-labelled answers over that corpus
├── deploy/                Compose file, Dockerfiles and the nginx configuration
│   ├── database/          PostgreSQL image with the scripts that create the roles and the access token
│   ├── gateway/           The relay behind the ports on the host
│   └── observability/     Collector, Prometheus, Tempo, and Grafana with its dashboards
├── scripts/               smoke.sh, check-isolation.sh and check-rotation.sh for a running stack, and a check that images are pinned
├── docs/                  Architecture, search, ingestion, benchmarks, observability, decision records, screenshots
└── .github/workflows/     CI: backend, web, images and smoke test
```

## Documentation

| Document | Contents |
|---|---|
| [docs/search.md](docs/search.md) | Search API: query syntax, both sides, fusion arithmetic, filters, response, timings, errors, settings |
| [docs/ingestion.md](docs/ingestion.md) | Sources: what is accepted, stages, code and prose chunks, chunk keys, embedding, limits and settings |
| [docs/benchmarks.md](docs/benchmarks.md) | Quality and latency per variant, intervals, kinds of query, stages, index sizes, procedure, how to reproduce, your own experiments and query sets |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | The dashboard, traces, every metric, logs, what is never recorded, settings, measured overhead |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Design, deployment, sign-in, the worker and its queue, untrusted input, evaluation, data model |
| [docs/STATUS.md](docs/STATUS.md) | Phases and open questions |
| [docs/adr/](docs/adr/) | Decision records: [0001](docs/adr/0001-rank-based-fusion.md) rank-based fusion, [0002](docs/adr/0002-syntax-aware-code-chunks.md) syntax-aware code chunks, [0003](docs/adr/0003-local-embeddings.md) local embeddings |
| [demo/corpus](demo/corpus/README.md) | Origin, commit and licence of every file in the demo corpus |
| [demo/golden](demo/golden/README.md) | The golden query set: format, chunk keys and labelling rules |

## Contributing

This is a personal portfolio project and is not open for outside contributions at the moment; issues and suggestions are welcome. The workflow is one branch per change, small focused commits, and green CI before merge.

## License

Released under the [MIT License](LICENSE). The files in [`demo/corpus`](demo/corpus/README.md) keep the licences of their projects, and the fonts of the web app are under the [SIL Open Font License](web/public/fonts/OFL.txt).
