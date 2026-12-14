# Architecture

The diagrams show the target design. [STATUS.md](STATUS.md) says how much of it exists.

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
```

Compose starts `db`, waits until it is healthy, runs `migrate`, and starts `api` only after the
migration succeeded. `web` waits for a healthy `api`. No container runs as root.

`GET /api/health` answers 200 when the database is at the migration this code was built for and the
embedding model passed a real inference at startup. Otherwise it answers 503. That response
deliberately keeps the health body instead of the `{"error": ...}` format of every other failure,
because the body names the part that failed.

## Embedding model

`rankwise/embedding/artifacts.py` pins the model by repository revision and by the SHA-256 of each
file. The image build downloads the files, and the API verifies them again when it loads them. A
missing or changed file shows up as `"embedder": "error"`; nothing is downloaded or substituted at
run time. The usage reporting built into ONNX Runtime is switched off.

## Data model

```mermaid
erDiagram
  source ||--o{ chunk : "is split into"
  eval_set ||--o{ eval_query : contains
  eval_set ||--o{ experiment : "is measured by"
  experiment ||--o{ experiment_result : "aggregates per variant"
  experiment ||--o{ experiment_query_result : "details per variant and query"
  eval_query ||--o{ experiment_query_result : "is scored in"
```

- `source` carries the state of its latest ingestion: status, stage, progress and error.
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
