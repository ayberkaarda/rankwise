# Search

How a query is read, how the two sides find and rank chunks, how hybrid mode combines them, and what the
response says about every result. The code is in [`rankwise/search`](../backend/src/rankwise/search).

- [Request](#request)
- [Query syntax](#query-syntax)
- [Keyword side](#keyword-side)
- [Vector side](#vector-side)
- [Fusion](#fusion)
- [Filters](#filters)
- [Response](#response)
- [Timings](#timings)
- [Consistency](#consistency)
- [Errors](#errors)
- [Settings](#settings)

## Request

`GET /api/search`, with the access token as a bearer token or from a signed-in browser ([Sign-in](ARCHITECTURE.md#sign-in)).

| Parameter | Default | Meaning |
|---|---|---|
| `q` | required | The query, up to 500 characters, with at least one letter or digit |
| `mode` | `hybrid` | `keyword`, `vector` or `hybrid` |
| `fusion` | `rrf` | `rrf` or `weighted`, used in hybrid mode only |
| `alpha` | `0.5` | Weight of the vector side in weighted fusion, from 0 to 1 |
| `k` | `10` | Number of results, from 1 to 50 |
| `source` | all | Id of the only source to search |

```sh
TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
api() { curl -s --config - "$@" <<<"oauth2-bearer = $TOKEN"; }
api -G http://localhost:8480/api/search \
  --data-urlencode 'q=add random jitter to the delay' -d mode=hybrid -d k=5
```

The web app keeps the same settings in its address, so a ranking can be linked to.

## Query syntax

The syntax is that of PostgreSQL's `websearch_to_tsquery`, with one deliberate change: plain words are
alternatives, so one missing word does not empty the results of a sentence.

| Query | Meaning |
|---|---|
| `retry jitter` | The keyword side needs at least one of the words. Chunks with more of them tend to rank higher |
| `"circuit breaker"` | The phrase has to occur, also in results of the vector side |
| `"circuit breaker" half-open` | The phrase is required. The other word only improves the rank |
| `retry -jitter` | No result may contain the excluded word, on either side |
| `fibonacci OR hedging` | Either alternative may hold. Each follows the rules above |

Some consequences:

- Phrases and exclusions are conditions, so they bind both sides. Plain words are not: finding chunks
  without them is the purpose of the vector side.
- A query with an alternative of plain words only does not restrict the vector side at all.
  `yaml OR retry -jitter` can therefore return a chunk about jitter.
- A query of exclusions only, such as `-jitter`, has no keyword results, because it names nothing to rank by.
- A query of stop words only, such as `the`, has no keyword results either.

Words are compared after PostgreSQL's `english` processing: lower case, stemmed, without stop words.
`retrying` finds `retries`. The same parser decides what one word is:

- `stop_after_attempt` is split at the underscores, so `attempt` finds it.
- `withJitter` is a single word. `withjitter` finds it and `jitter` does not.
- A path such as `cockatiel/src/backoff/ExponentialBackoff.ts` is a single word too, so a folder name
  neither finds nor excludes the files below it.

## Keyword side

Every chunk has a generated `tsvector` column with a GIN index. The context header, which holds the path, the
enclosing scope and the signature or headings, has weight A, and the text has weight B. Matching chunks
are ordered by `ts_rank_cd`, and the best 50 become candidates.

`ts_rank_cd` is a cover density ranking: it rewards matches that stand close together and matches in the
header. It is not BM25. It knows neither how rare a word is in the corpus nor how long a chunk is compared
with the others.

## Vector side

The query is embedded with `bge-small-en-v1.5` on ONNX Runtime, on the CPU, with the instruction that the
model expects in front of queries. Candidates are the 50 chunks with the smallest cosine distance, found
through an HNSW index (`m = 16`, `ef_construction = 64`, `ef_search = 100`). The similarity in the response
is 1 minus that distance.

For a small corpus PostgreSQL reads all vectors instead, because that is cheaper, and the result is then exact. The demo corpus is
searched this way.

Filters apply after the index scan. pgvector's iterative scan keeps reading until enough rows pass, and if
fewer than 50 come back, the search is repeated without the index, over every chunk that passes the filter.

The vector side always has an answer: it returns the nearest chunks even when none of them is near. Read the
similarity, not only the rank.

## Fusion

Both methods work on the two candidate lists and add up what each side contributed. A side that did not
return a chunk contributes 0. Equal scores are ordered by chunk key, so the same data always gives the same order.

### Reciprocal rank fusion (`rrf`)

```text
score = 1 / (60 + keyword rank) + 1 / (60 + vector rank)
```

Ranks start at 1. A chunk that keyword search put 8th and vector search 1st scores
`1/68 + 1/61 = 0.0147 + 0.0164 = 0.0311`. Only ranks matter, so a side cannot dominate because its raw
scores are larger.

With the constant 60 and 50 candidates per side, a chunk that only one side returned can never rank above a chunk
that both returned: the best one-sided score is `1/61 = 0.0164` and the worst two-sided score is
`2/110 = 0.0182`. [ADR 0001](adr/0001-rank-based-fusion.md#one-sided-and-two-sided-hits) works this out.

### Weighted fusion (`weighted`)

```text
score = (1 - alpha) * normalised keyword score + alpha * normalised similarity
```

Each side is normalised over its own candidates: the best one becomes 1, the last one 0. If all candidates of a side
share one score, each becomes 1. Here a one-sided hit can rank high: first place on the vector side alone gives
`alpha`. The scale depends on the candidates, so scores of different queries cannot be compared.

`alpha = 0` ranks by the keyword score and `alpha = 1` by similarity, but candidates of the other side stay
in the list with a score of 0.

Which method ranks better depends on the corpus and the queries. On the demo corpus, rank fusion ties with vector search, and
weighted fusion with `alpha = 0.7` is better than it ([benchmarks.md](benchmarks.md)). Rank fusion is the default because it has no weight that
would have to be tuned for each corpus.

## Filters

- Everything that is stored is searched, also while a source is being updated or after its update failed.
- `source` restricts both sides to one source. An unknown id gives an empty list, not an error.
- Phrases and exclusions act as filters on both sides, as described above.

## Response

```json
{
  "rank": 1,
  "chunk_key": "go-retry/README.md#maxretries#1",
  "path": "go-retry/README.md",
  "symbol": "MaxRetries",
  "kind": "section",
  "start_line": 135,
  "end_line": 146,
  "score": 0.0311,
  "explain": {
    "keyword": { "rank": 8, "score": 6.4, "contribution": 0.0147 },
    "vector": { "rank": 1, "similarity": 0.8139, "contribution": 0.0164 },
    "fused_score": 0.0311,
    "matched_terms": ["stop", "retrying", "maximum", "number", "attempts"],
    "matched_spans": [[31, 36], [50, 57]]
  }
}
```

This is one result, shortened and rounded. Each also has its source, language, text and context header.

- **`keyword` and `vector`** are null when that side did not return the chunk among its candidates. The response
  does not say why: the chunk may rank below 50, or not match at all.
- **`contribution`** is what the side added to `fused_score`. In keyword and vector mode there is no fusion, so
  both are null and `score` is the raw score of the side.
- **`matched_terms`** are words and phrases of the query, as typed, that occur in the header or the text. They are
  filled for vector results too.
- **`matched_spans`** are their places in `text`, as UTF-16 code unit offsets, which is how JavaScript counts. They
  come from PostgreSQL's own parser, so what is highlighted is what was matched.

Around the results, the response repeats `query`, `mode`, `fusion`, `k` and `alpha`, and adds `rrf_k`, `candidates` and
`timings_ms`. `fusion` and `alpha` are null outside hybrid mode.

## Timings

`timings_ms` has the wall-clock time of each stage in milliseconds, or null for a stage that did not run.

| Stage | What it covers |
|---|---|
| `embed` | Turning the query into a vector |
| `keyword` | The keyword statement |
| `vector` | The vector statement, with the exact fallback if it was needed |
| `fuse` | Combining the lists, in memory |
| `explain` | Loading the chunks of the results, their matched terms and spans |
| `total` | The whole search, with parsing the query and waiting for connections |

The stages do not add up to `total`. In hybrid mode the keyword statement runs at the same time as `embed` and
`vector`, each side on its own connection, and the work between the stages is only in `total`.

## Consistency

The two sides read the database at slightly different moments. If an ingestion replaced a chunk in between, the search
notices, because the same key then has two row ids or a row is gone. It then repeats the statements in one
transaction with a single snapshot.

## Errors

Every error has the body `{"error": {"code", "message"}}`.

| Status | Code | When |
|---|---|---|
| 401 | `unauthenticated` | The access token is missing or wrong, or the session has ended. Checked before everything below |
| 422 | `validation_error` | Empty or too long query, `k` or `alpha` out of range, unknown mode |
| 503 | `service_unavailable` | Vector or hybrid mode while the embedding model is not available. Keyword mode still works |
| 503 | `search_timeout` | The search took longer than 10 seconds |

## Settings

Environment variables of the API process:

| Variable | Default | Meaning |
|---|---|---|
| `RANKWISE_SEARCH_CANDIDATES` | `50` | Candidates per side, at least 50 |
| `RANKWISE_SEARCH_RRF_K` | `60` | Constant of rank fusion |
| `RANKWISE_SEARCH_EF_SEARCH` | `100` | Breadth of the HNSW scan, from the number of candidates to 1000 |
| `RANKWISE_SEARCH_TIMEOUT_SECONDS` | `10` | Time limit of one search |
