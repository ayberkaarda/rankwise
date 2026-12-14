# Architecture

The diagrams show the target design. The evaluation harness and the telemetry in them do not exist yet;
[STATUS.md](STATUS.md) says what does. [search.md](search.md) and [ingestion.md](ingestion.md) describe the two
main paths from the outside.

## System

```mermaid
flowchart LR
  subgraph Sources
    DOCS["Documents<br/>md, pdf, txt"]
    REPOS["Git repositories"]
  end
  subgraph Ingest["Ingestion workers (Python)"]
    PARSE["Parsers<br/>pdf/markdown"]
    AST["tree-sitter chunker<br/>functions, classes"]
    CHUNK["Prose chunker<br/>size / overlap / headings"]
    EMB["Embedder<br/>bge-small-en-v1.5 on ONNX Runtime"]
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
    EH["Eval harness<br/>Recall@k, MRR, nDCG"]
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
  UI --> EH --> EVAL
  EH --> Q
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
  B["Browser"] -->|":5480"| W["web<br/>nginx, static files"]
  W -->|"/api"| A["api<br/>FastAPI, embedding model in the image"]
  M["migrate<br/>alembic upgrade head, then exits"] --> D[("db<br/>PostgreSQL 16 + pgvector")]
  A --> D
  S["seed<br/>queues the demo corpus, then exits"] --> D
  K["worker<br/>ingests queued sources"] --> D
  K -->|"https"| G["public Git hosts"]
```

Compose starts `db`, waits until it is healthy, runs `migrate`, and starts `api` only after the
migration succeeded. `web` waits for a healthy `api`. No container runs as root.

`GET /api/health` answers 200 when the database is at the migration this code was built for and the
embedding model passed a real inference at startup. Otherwise it answers 503. That response
deliberately keeps the health body instead of the `{"error": ...}` format of every other failure,
because the body names the part that failed.

`seed` queues the bundled demo corpus after the migration, and `worker` starts after `seed`. Queueing
it again on the next start is harmless: an unchanged source is not ingested twice.

## Ingestion

`POST /api/sources` only stores the request. The `worker` process does the work in four stages, which
`GET /api/sources/{id}/status` reports: `fetch`, `parse`, `embed` and `store`.

**Identity.** A source is unique by kind and identity, enforced by the database. The identity of a
repository is its URL without `.git`, and that of a document is its file name. Submitting a source again
re-ingests it. The worker compares a fingerprint of the content (commit SHA or file hash), the settings
and versions that shape the chunks, and the model with the one stored next to the chunks, and stops
there if they are equal. Otherwise it replaces all chunks of the source in one transaction, so no
search sees a mixture. A failed update keeps the old chunks. Searches cover `ready` sources only, so a source is left
out from the moment it is submitted again until its update has succeeded.

**Queue.** The `source` row is the job. A worker claims it with `FOR UPDATE SKIP LOCKED` and writes a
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
| Files that take the parser over | The process has no credentials, cannot read those of the worker, and cannot start processes or write files. Its replies are JSON that is limited in size and checked field by field. It does still have network access |
| Small files that expand | Limits on PDF pages, on the text repeated between chunks, and on chunks per source |
| Large or many uploads | The body is counted while it arrives and refused at the limit. The queue and the stored bytes are limited |
| A worker that takes the machine down | Compose limits its memory, its processes and its `/tmp` |
| Leaking internals | Only prepared messages reach the user. Causes go to the log |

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
  eval_set ||--o{ eval_query : contains
  eval_set ||--o{ experiment : "is measured by"
  experiment ||--o{ experiment_result : "aggregates per variant"
  experiment ||--o{ experiment_query_result : "details per variant and query"
  eval_query ||--o{ experiment_query_result : "is scored in"
```

- `source` carries the state of its latest ingestion: status, stage, progress and error. It also holds
  the claim of the worker and the fingerprint of the stored chunks.
- `source_document` keeps the uploaded file, from which the source can be ingested again.
- `chunk` is unique by source, chunk strategy and chunk key. `tsv` is a generated column in which the
  context header (weight A) outranks the text (weight B), with a GIN index. `embedding` has an HNSW
  index for cosine distance.
- `experiment.config` holds the list of variants; results refer to a variant by its label.
- `experiment_result` has one row per variant, metric and cutoff `k`. `k` is null for the latency
  percentiles.
- `experiment_query_result` has the metrics and latency of every single query, from which the
  aggregates can be recomputed.
- `experiment_query_result` refers to its experiment and its query together with their evaluation set,
  so a result can only point at a query of the set that the experiment ran.
- An evaluation set or query that an experiment has used cannot be deleted, so stored measurements
  keep their meaning.
