# Architecture

[search.md](search.md) and [ingestion.md](ingestion.md) describe the two main paths from the outside,
[benchmarks.md](benchmarks.md) has what the evaluation measured, and [OBSERVABILITY.md](OBSERVABILITY.md) covers the telemetry.

## System

```mermaid
flowchart LR
  subgraph Sources
    DOCS["Documents<br/>md, pdf, txt"]
    REPOS["Git repositories"]
  end
  subgraph Ingest["Worker (Python)"]
    PARSE["Parsers<br/>pdf/markdown"]
    AST["tree-sitter chunker<br/>functions, classes"]
    CHUNK["Prose chunker<br/>size / overlap / headings"]
    EMB["Embedder<br/>bge-small-en-v1.5 on ONNX Runtime"]
    EH["Experiments<br/>Recall@k, MRR, nDCG, latency"]
  end
  subgraph PG["PostgreSQL 16"]
    TBL[("chunk<br/>text, tsvector, embedding vector")]
    GIN["GIN index (tsvector)"]
    HNSW["HNSW index (pgvector)"]
    EVAL[("eval_set, experiment, result")]
  end
  subgraph API["FastAPI"]
    Q["/api/search<br/>keyword + vector in parallel"]
    FUSE["Fusion<br/>RRF / weighted"]
    EX["Explain builder"]
    EA["/api/experiments<br/>queue and results"]
  end
  UI["React UI<br/>search, explain bars, experiments"]
  OTEL["OTel → Prometheus / Tempo / Grafana"]

  DOCS --> PARSE --> CHUNK --> EMB
  REPOS --> AST --> EMB
  EMB --> TBL
  TBL --- GIN
  TBL --- HNSW
  UI --> Q --> FUSE --> EX --> UI
  Q --> GIN
  Q --> HNSW
  UI --> EA --> EVAL
  EVAL -- "claim, then results" --- EH
  EH -- "the same search code" --> TBL
  API -.-> OTEL
  Ingest -.-> OTEL
```

## One hybrid query with its explanation

```mermaid
sequenceDiagram
  participant U as UI
  participant A as FastAPI
  participant E as Embedder
  participant P as PostgreSQL
  U->>A: GET /api/search?q=retry with backoff&k=10&mode=hybrid
  par keyword
    A->>P: ts_rank_cd over websearch_to_tsquery, top 50
  and vector
    A->>E: embed(query)
    E-->>A: 384-d vector
    A->>P: ORDER BY embedding <=> $1 LIMIT 50 (HNSW, ef_search tuned)
  end
  A->>A: RRF fuse (k=60), keep top 10
  A->>A: explain: ranks, raw scores, matched terms, source spans
  A-->>U: results + explain payload + timings per stage
  U->>U: render stacked bars (keyword vs vector contribution), highlight code
```

The keyword side uses PostgreSQL's `ts_rank_cd`. That is a cover density ranking, not BM25: it knows
neither inverse document frequency nor the average document length.

## Deployment

```mermaid
flowchart LR
  B["Browser"] -->|":5480"| P["gateway-app<br/>passes ports on"] --> W["web<br/>nginx, static files"]
  W -->|"/api"| A["api<br/>FastAPI, embedding model in the image"]
  R["roles<br/>creates the access token,<br/>roles and passwords, then exits"] -->|"socket"| D
  M["migrate<br/>alembic upgrade head, grants rights,<br/>then exits"] --> D[("db<br/>PostgreSQL 16 + pgvector")]
  A --> D
  S["seed<br/>queues the demo corpus and experiment,<br/>then exits"] --> D
  K["worker<br/>ingests sources, runs experiments"] --> D
  K -->|"https"| G["public Git hosts"]
```

Compose starts `db`, waits until it is healthy, runs `roles` and `migrate`, and starts `api` only after
the migration succeeded. `web` waits for a healthy `api`. No container runs as root.

**Roles.** `roles` is the only one that works as the superuser. It gets in through the Unix socket of the
database, which is a volume that no other container has, and it has no network. At the first start it makes
three passwords and the [access token](#sign-in), each in a volume of its own. The services get them as files, never as environment
variables.

| Role | Used by | Rights |
|---|---|---|
| `rankwise` | `roles` | Superuser. It has no password, so it cannot log in over the network |
| `rankwise_owner` | `migrate`, `seed` | Owns the tables. Both run before the start and read only files of the image |
| `rankwise_api` | `api` | Reads everything, adds and changes sources, adds experiments |
| `rankwise_worker` | `worker` | Reads what it processes, replaces chunks, updates jobs, adds results |

`rankwise/db/access.py` lists the rights of the last two, and `rankwise grant-access` gives them after
every migration. The worker refreshes the statistics of the chunks through a function of the owner, because
PostgreSQL 16 reserves `ANALYZE` for it. On a volume of an earlier version, `roles` hands the tables to the
owner and removes the fixed password of that version.

**Networks.** A service shares a network only with those it talks to.

| Network | Members | Way out |
|---|---|---|
| `web` | `web`, `api`, `gateway-app` | no |
| `api` | `api`, `db`, `otel-collector`, `migrate`, `seed`, both gateways | no |
| `worker` | `worker`, `db`, `otel-collector` | no |
| `observability` | `otel-collector`, `prometheus`, `tempo`, `grafana`, `gateway-ops` | no |
| `outside` | `worker`, both gateways, which cannot reach each other here | yes |

Docker publishes no ports from networks without a way out, so the two gateways do it for all. They listen
in `outside` only and relay TCP for the web, API and PostgreSQL ports and HTTP for the observability ports. Two
things stay open. The collector and the database can reach each other. And on Docker Desktop, the worker can
use its way out to reach the ports on the host. `scripts/check-isolation.sh` tries all of this on a running
stack.

**Reverse proxy.** When a reverse proxy terminates TLS, have it send a loopback `Host` such as
`127.0.0.1:5480` to the bundled nginx and preserve the browser's `Sec-Fetch-Site` and `Origin` headers.
The API accepts writes marked `same-origin` or `none` through that proxy. Without `Sec-Fetch-Site`, a
supplied `Origin` must match the forwarded `Host` name and port, so serving those requests on a public
hostname requires passing that name with its explicit HTTPS port and allowing it in nginx and the API.
If the proxy sends `X-Forwarded-Proto: https`, the cookie of a session is marked as secure. Otherwise set
`RANKWISE_SESSION_COOKIE_SECURE=true` for the API.

`GET /api/health` answers 200 when the database is at the migration this code was built for and the
embedding model passed a real inference at startup. Otherwise it answers 503. That response
deliberately keeps the health body instead of the `{"error": ...}` format of every other failure,
because the body names the part that failed.

`seed` queues the bundled demo corpus after the migration, stores its golden set and queues one
experiment over the default variants. `worker` starts after `seed`. Seeding again on the next start does
nothing as long as the corpus, the chunking settings and the golden set are the same. The experiment is
queued once per version of the golden set.

## Sign-in

One access token opens the whole installation. There are no accounts, because Rankwise is for one person or a small
group who trust each other. `rankwise/api/auth.py` and `rankwise/api/routers/session.py` contain all of it.

**Token.** In Compose, the token is a file in a volume, and nowhere else: not in the configuration, not in the environment of a container.
`roles` fills it at the first start with 32 random bytes. `docker compose -f deploy/docker-compose.yml exec -T db access-token` prints it, and the
same command with `--new` or `--set` replaces it. `docker compose exec` is used for this because its output is in no log, unlike that of a
container. It runs in `db`, which is there in every setup, and whose owner has all the data anyway. The API reads the file when it starts,
so a new token needs `restart api`, and then the old one and all sessions are worthless. `scripts/check-rotation.sh` proves it.

From source, the API reads `RANKWISE_ACCESS_TOKEN`, or the file that `RANKWISE_ACCESS_TOKEN_FILE` names if the variable is empty. Programs send
the token as `Authorization: Bearer <token>`. It has 24 to 1024 characters out of those that RFC 6750 allows.

**Session.** A browser exchanges the token for a session, so that no page has to keep the token where a script could read it.

| Request | Answer |
|---|---|
| `POST /api/session` with `{"token": "..."}` | 204 and the cookie `rankwise_session`, or 401 `invalid_token`. After ten wrong tokens within a minute, further wrong ones get 429 `too_many_attempts` with `Retry-After`. The right one is accepted at any time |
| `GET /api/session` | 200 with `{"signed_in": true}` or `false` |
| `DELETE /api/session` | 204. The session ends, also for copies of the cookie |

The cookie is `HttpOnly`, `SameSite=Strict`, limited to `/api` and lasts twelve hours. Its value is random and has no relation to the
token. The API keeps a hash of it in memory. A restart therefore ends all sessions, and so does another token, which is read at the
start. Several API processes side by side would not know each other's sessions.

**Order.** A request passes these checks before it is routed: the host name (421), the origin of a write (403 `cross_site_request`), the
credentials (401 `unauthenticated` with `WWW-Authenticate: Bearer`). So a cookie never counts for a write from another site. If there is an
`Authorization` header, only that counts. Open without credentials are `GET /api/health`, `/api/session`, and the API reference with its
four files and its schema, each by its exact address. Addresses that do not exist answer 401 as well.

**Localhost.** Browsers keep cookies per host and not per port. Every program that answers on some port of `localhost` gets the cookie of
Rankwise for addresses below `/api`, if the browser opens them, and can set cookies that Rankwise gets. `SameSite` does not help, because
another port is the same site. A program that receives the cookie has full access until the session is signed out or over: it can send it
with its own requests, to which no browser adds an origin. What limits this: the API refuses writes that a browser sends from another port,
pages there cannot read answers without CORS headers, and the gateway removes all cookies before Grafana, Prometheus, Tempo and the
collector. What remains is an address below `/api` of somebody else's program, opened by you. Using `127.0.0.1` for Rankwise keeps the
cookie from it only if that program is opened as `localhost` and never as `127.0.0.1`.

**Caches.** Every protected answer has `Cache-Control: private, no-store`, so that no proxy hands it to somebody else and no browser keeps
it after signing out.

## Ingestion

`POST /api/sources` only stores the request. The `worker` process does the work in four stages, which
`GET /api/sources/{id}/status` reports: `fetch`, `parse`, `embed` and `store`.

**Identity.** A source is unique by kind and identity, enforced by the database. The identity of a
repository is its URL without `.git`, and that of a document is its file name. Submitting a source again
re-ingests it. The worker compares a fingerprint of the content (commit SHA or file hash), the settings
and versions that shape the chunks, and the model with the one stored next to the chunks, and stops
there if they are equal. Otherwise it replaces all chunks of the source in one transaction, so no
search sees a mixture. Searches cover whatever is stored and do not look at the status, so a source is found
as it was last ingested while its update waits or runs, and after a failed one.

**Queue.** The `source` row is the job. Experiments use the same protocol (`rankwise/jobs.py`). A worker claims it with `FOR UPDATE SKIP LOCKED` and writes a
token and a lease, which it keeps extending. If the worker dies, the lease runs out and another worker
starts over. After three attempts the source fails instead. Every write names the token, so a worker
that lost its claim cannot overwrite newer work. A source that is submitted again while it runs gets
exactly one more run afterwards, because the current one may have looked at the repository too early.

**Admission.** `POST /api/sources` answers 429 while 100 sources are unfinished, and 507 when the stored
uploads would exceed 1 GiB. Submissions take turns on a database lock, so concurrent ones cannot pass
the limits together. The file of a failed upload is deleted.

**Interrupted files.** A file that runs into the time limit, or whose parser process dies, may only have
met a busy machine. It is tried up to three times. If a repository file still fails, the source becomes
`ready` with what could be indexed, `error` says that it is incomplete, and submitting the same commit
again processes it again.

**Code** is split by tree-sitter into one chunk per function, method and type. The text is always a
run of whole source lines, including the comments and decorators directly above the symbol. A type
chunk ends before its first method. Type aliases, constants and variables have no chunk of their own,
and fields declared after the first method of a type are in no chunk. A `~` in a member name is doubled
in its key, which keeps `"run~2"` apart from the second `run`. Files with syntax errors, files
over 512 KiB, minified files and everything under `node_modules` or `vendor` are skipped and logged.

**Truncation.** The embedding model reads 512 tokens. Longer chunks are stored and searched by keyword
in full, but their vector covers the beginning only: 39 of the 1425 chunks of the demo corpus.

**Memory.** ONNX Runtime keeps the memory of its largest batch, so batches are limited to 2048 tokens
including padding. The worker peaks at about 550 MiB
on the demo corpus. With files built to exhaust the parser process it reached 1.6 GiB, which the 2 GiB
limit of its container allows for.

### Untrusted input

| Threat | Answer |
| --- | --- |
| Reaching internal services through a repository URL | Only `https` to a DNS name, no credentials. Every resolved address must be public, and Git is pinned to the checked addresses |
| A Git server that sends the client elsewhere | No redirects, and every origin but the approved one goes through a proxy that does not exist. This also stops packfile URIs, which Git follows even if it never offered to |
| Code execution through a repository | The commit is fetched into an empty bare repository and read from the object database. Nothing is checked out, so hooks, filters, submodules and symbolic links have no effect |
| Huge repositories, or trees that repeat themselves | Limits on time, download size, tree entries, files and text. On Linux, the memory and file size of each Git process are limited by the system |
| Files that stall or crash a parser | Each file is parsed in a child process with a memory limit and one deadline from sending the file to the last byte of the reply |
| Files that take the parser over | Before the first file, the process applies a seccomp filter to itself, which lets about forty system calls through: memory, reading and writing its two pipes, the clock, and ending. It cannot open sockets or files, start programs, or signal other processes. If the filter cannot be applied, nothing is parsed. Its replies are JSON that is limited in size and checked field by field |
| A worker or an API that is taken over | Neither is a superuser or owns a table, each knows the password of its own role only, and they are on separate networks |
| Small files that expand | Limits on PDF pages, on the text repeated between chunks, and on chunks per source |
| Large or many uploads | The body is counted while it arrives and refused at the limit. At most eight arrive at the same time, the ninth is refused before its body is read. The queue and the stored bytes are limited |
| An index that fills the disk | All sources together have a budget of chunks and of text. A source that does not fit fails and keeps its earlier version |
| Requests that keep the database busy | Every statement of a request has a time limit |
| A worker that takes the machine down | Compose limits its memory, its processes and its `/tmp` |
| Someone without the access token | Every request is refused before it is routed and before its body is read, unless its route is on a short list. A test compares that list with the routes of the application. Without a token of 24 characters, the API does not start |
| Guessing the token | The length and randomness of the token are the whole protection: 256 random bits, and a token of your own has to be random too. The 429 after ten wrong ones in a minute is feedback for people and scripts. It slows nobody down, because every token is still compared. A real pause would let any program on the machine lock everybody out |
| A stolen or planted cookie | The session is random and kept in the API as a hash, ends after twelve hours or by signing out, and cannot be read by scripts. A second cookie of the same name does not hide the right one. Other sites, and other ports of the same host, cannot use it for writes |
| Leaking internals | Only prepared messages reach the user. Git failure logs contain the subcommand and exit status only |
| Queries and documents in logs | nginx logs requests without their query, and nothing in its error log, because each of its messages about a request quotes the query. The status of the API is in the access log instead |
| Foreign code in the API reference | Swagger UI is part of the repository and served by the API, under a policy that allows scripts from this origin only |
| Images that change under the same tag | Every image is pinned by its digest, and CI fails if one is not |
| False measurements | Not prevented: the collector accepts them from every process on the host. Nothing in Rankwise depends on them |

The seccomp filter needs Linux, on x86-64 or 64-bit ARM. All containers have that, also those of Docker Desktop.
When the worker runs from source on Windows or macOS, the parser process starts with an empty environment and has
its deadline, but could read the files of the user and use the network.

## Evaluation

`rankwise load-golden <file> --source <id|address|name>` stores a golden set and prints the chosen source. A stored
set never changes. Loading another version of the file adds a new set and retires the old one, so that
finished experiments keep the labels they were measured with. `POST /api/experiments` queues a run of one
set over up to twelve variants, and the worker gives a claimable experiment a turn after at most three ingestions. If an ingestion is
waiting during a run, the experiment steps aside within about a second, drops what it has and starts over
after the ingestion. It does so twice at most. The third attempt runs to its end, and ingestions wait for it.

**Before the run.** The source must be completely ingested, with the settings and the model that the
worker uses now. Every relevant chunk key must exist in it. Otherwise the experiment fails and names the
keys, because a key that does not exist would look like bad retrieval.

**Quality.** One pass sends each query through each variant, restricted to the source of the set, by
calling the search service directly. Recall@5, Recall@10, MRR@10 and nDCG@10 come from the first ten
results. The same index, code and variants always give the same numbers. An index over many more chunks is
approximate, and building it again can change a few results.

**Latency.** The quality pass also warms the caches. Five more passes measure the total time of the search
service, without HTTP. All searches run one after another, and each query goes through all variants before
the next one. A search can profit from pages that the one before it has read, so the order follows a
balanced Latin square: over the timing passes, every variant takes each place and follows each other variant
about equally often. With the six demo variants and 53 queries that is 44 or 45 times each, and none follows
the same one twice on the same query. The order is fixed, not random. The percentiles cover all measurements of a variant. They
depend on the machine and on what else it does.

**Comparison.** Each variant is compared with the best single mode, keyword or vector, by the mean
difference in nDCG@10 over the same queries. A paired bootstrap with a fixed seed gives the 95% interval.
Only an interval without zero supports saying that one is better. A set with a single query gets the
difference without an interval, because one query says nothing about how much queries differ. The intervals
are per comparison and not adjusted for comparing several variants.

The best single mode is chosen on the same queries that it is then compared on. That favours the baseline:
part of its lead over the other single mode can be luck, so the difference to a hybrid variant tends to come
out too small, not too large. The interval does not contain the uncertainty of that choice. If keyword and
vector score about the same, look at both. The method was fixed before the first result and stays as it is.

**Interruptions.** Results are stored in one transaction at the end, together with the status. A worker
that dies leaves nothing behind, and the next one starts over. If the source gets other content in the
meantime, the experiment fails. An update that changes nothing, or that fails, does not matter, because it
leaves the chunks alone. The fingerprint and the time of the last ingestion tell the difference. They are
checked after every pass and, with the source locked, when the results are stored.

**Provenance.** Each result keeps the fingerprint of the source, the chunking settings, the model revision,
the versions of the database and the code, a digest of the code, and the processor. The detail response
has it as `provenance`.

**One worker.** Run a single worker while an experiment measures, as the Compose file does. Nothing enforces
it. A second one could ingest a source or run another experiment at the same time, which takes processor time
and changes the index that all sources share. The quality scores would hardly change, but the latencies would
no longer mean anything.

## Embedding model

`rankwise/embedding/artifacts.py` pins the model by repository revision and by the SHA-256 of each
file. The image build downloads the files, and the API verifies them again when it loads them. A
missing or changed file shows up as `"embedder": "error"`; nothing is downloaded or substituted at
run time. The usage reporting built into ONNX Runtime is switched off.

## Data model

```mermaid
erDiagram
  source ||--o{ chunk : "is split into"
  source ||--o| source_document : "was uploaded as"
  source ||--o{ eval_set : "is labelled by"
  eval_set ||--o{ eval_query : contains
  eval_set ||--o{ experiment : "is measured by"
  experiment ||--o{ experiment_result : "aggregates per variant"
  experiment ||--o{ experiment_comparison : "compares with the best single mode"
  experiment ||--o{ experiment_query_result : "details per variant and query"
  eval_query ||--o{ experiment_query_result : "is scored in"
```

- `source` carries the state of its latest ingestion: status, stage, progress and error. It also holds
  the claim of the worker and the fingerprint of the stored chunks.
- `source_document` keeps the uploaded file, from which the source can be ingested again.
- `chunk` is unique by source, chunk strategy and chunk key. `tsv` is a generated column in which the
  context header (weight A) outranks the text (weight B), with a GIN index. `embedding` has an HNSW
  index for cosine distance.
- `eval_set` is one version of a golden set. At most one version per name is current.
- `eval_query.key` is the id from the golden file, which the API shows.
- `experiment` carries the claim of the worker like `source`, the fingerprint that the run is pinned to,
  and the provenance of its results.
- `experiment.config` holds the list of variants; results refer to a variant by its label.
- `experiment_result` has one row per variant, metric and cutoff `k`. `k` is null for the latency
  percentiles.
- `experiment_comparison` has the difference in nDCG@10 to the best single mode, with its interval.
- `experiment_query_result` has the metrics and all measured latencies of every single query, from which
  the aggregates can be recomputed.
- `experiment_query_result` refers to its experiment and its query together with their evaluation set,
  so a result can only point at a query of the set that the experiment ran.
- An evaluation set or query that an experiment has used cannot be deleted, so stored measurements
  keep their meaning.
