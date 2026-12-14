# Benchmarks

How well each search strategy ranks the demo corpus, how long it takes, and how to measure it again. All numbers were
measured on 14 December 2026.

- [Result](#result)
- [Quality](#quality)
- [Is the difference real?](#is-the-difference-real)
- [By kind of query](#by-kind-of-query)
- [Why rank fusion does not win here](#why-rank-fusion-does-not-win-here)
- [Latency](#latency)
- [Size of the index](#size-of-the-index)
- [Procedure](#procedure)
- [Machine and versions](#machine-and-versions)
- [How to reproduce](#how-to-reproduce)
- [Limits of these numbers](#limits-of-these-numbers)

## Result

- **Rank fusion (RRF), the default, ties with vector search.** Its nDCG@10 is 0.6058 against 0.6057.
- **Only weighted fusion with 70 % vector is shown to be better than vector search**, by 0.067, with a 95 % interval from
  +0.025 to +0.116.
- **Paraphrased questions are weak for every strategy.** When a question avoids the words of the code, no variant reaches an
  nDCG@10 of 0.20.

This is one corpus with 53 queries. It shows what holds here, not what is best in general.

## Quality

| Variant | nDCG@10 | Recall@5 | Recall@10 | MRR@10 |
|---|---:|---:|---:|---:|
| Keyword | 0.4933 | 0.4755 | 0.5335 | 0.5522 |
| Vector | 0.6057 | 0.5591 | 0.7010 | 0.6587 |
| Hybrid RRF | 0.6058 | 0.6063 | 0.7012 | 0.6608 |
| Hybrid weighted 0.3 | 0.5841 | 0.5809 | 0.6479 | 0.6392 |
| Hybrid weighted 0.5 | 0.6416 | 0.6272 | 0.7182 | 0.6890 |
| Hybrid weighted 0.7 | **0.6731** | **0.6301** | **0.7370** | **0.7302** |

The number after "weighted" is `alpha`, the weight of the vector side. RRF uses the constant 60, and every variant takes 50
candidates per side. The six variants were fixed before the first run and have not been changed since.

Every metric looks at the first ten results, and Recall@5 at the first five. nDCG@10 is the main one: it counts every
relevant chunk and rewards those near the top. MRR@10 looks only at the first relevant chunk. A chunk is either relevant or not.

## Is the difference real?

Each variant is compared with vector search, the better of the two single modes, query by query. The interval comes from a
paired bootstrap with 10,000 resamples and a fixed seed.

| Variant | Difference in nDCG@10 | 95 % interval | Against vector search |
|---|---:|---:|---|
| Hybrid weighted 0.7 | +0.0674 | +0.0252 to +0.1155 | Better |
| Hybrid weighted 0.5 | +0.0359 | -0.0271 to +0.1042 | No difference shown |
| Hybrid RRF | +0.0001 | -0.0705 to +0.0717 | No difference shown |
| Hybrid weighted 0.3 | -0.0216 | -0.1137 to +0.0764 | No difference shown |
| Keyword | -0.1124 | -0.2261 to +0.0040 | No difference shown |

"No difference shown" is not the same as "equal". The interval of RRF is wide enough to hide a gain or a loss of 0.07.

Each interval stands for one comparison and is not adjusted for making five of them. With 99 % intervals, which allow for
five comparisons, weighted fusion with 0.7 still stays above zero: +0.015 to +0.131.

Query by query, weighted fusion with 0.7 ranks 18 queries better than vector search, 9 worse and 26 the same. RRF ranks 19
better, 17 worse and 17 the same: it changes more, in both directions, and the changes cancel out.

## By kind of query

nDCG@10:

| Kind | Queries | Keyword | Vector | RRF | Weighted 0.3 | Weighted 0.5 | Weighted 0.7 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Identifier: an exact name | 10 | 0.8996 | 0.8180 | **0.9013** | 0.8996 | 0.8996 | 0.8996 |
| Keyword: a rare literal term | 10 | 0.5432 | 0.6187 | 0.6682 | 0.6589 | 0.6979 | **0.7170** |
| Mixed: a sentence with a term in it | 10 | 0.4755 | 0.7701 | 0.7339 | 0.6361 | 0.7892 | **0.8446** |
| Docs: answered by the documentation | 10 | 0.6406 | 0.7448 | 0.7556 | 0.7656 | 0.8220 | **0.8582** |
| Paraphrase: avoids the words of the code | 13 | 0.0428 | **0.1990** | 0.1167 | 0.1042 | 0.1475 | 0.1908 |

With 10 to 13 queries in a row, read this as a hint and not as a finding. What stands out:

- Keyword search is good at exact names and nearly useless for paraphrases.
- For paraphrases, every hybrid variant is below vector search, because the keyword side has nothing useful to add.
- Three paraphrases are missed by all six variants, for example "refuse a call right away when too many are already running".
  The embedding model does not place their answers near the question.

## Why rank fusion does not win here

RRF looks at ranks only and gives both sides the same say. It helps where the sides complement each other, and it costs
something where one side is right and the other has no idea.

| Query | Keyword | Vector | RRF | Weighted 0.7 |
|---|---|---|---|---|
| `respond with HTTP 429 and a Retry-After header in a Node server` | 1st | 6th | 1st | 1st |
| `does the order of jitter and cap middleware matter` | 11th | 1st | 4th | 1st |
| `ready-made logger that reports the error and how long until the next try` | not in its 50 | 2nd | 14th | 2nd |

The table shows the place of the first relevant chunk.

- **The first query** has a rare term, `429`, that keyword search finds at once. Every hybrid variant keeps that first place.
- **The second** is answered by a section of a README that vector search puts first. Keyword search prefers chunks that
  repeat "jitter" and "cap", and has the section at rank 11. RRF weighs both opinions the same, so it falls to 4th.
- **The third** is a paraphrase. Vector search has the function `before_sleep_log` 2nd, but keyword search does not have it among
  its 50 candidates. With the constant 60 and 50 candidates, RRF places every chunk that both sides returned above every
  chunk that only one returned ([ADR 0001](adr/0001-rank-based-fusion.md#one-sided-and-two-sided-hits)), so it drops to 14th and
  out of the ten results.

Weighted fusion with 70 % vector trusts the better side more and has no such rule. It can lose as well: for `leaky bucket`,
vector search has an nDCG@10 of 0.77 and weighted fusion 0.67, because the keyword side prefers chunks that repeat "bucket".

### What follows from it

RRF stays the default. It has no weight to tune, and 0.7 was the best of three weights on this corpus, which does not make it
right for another one. If you have labelled queries of your own, measure them. On a corpus like this one, weighted fusion with a high
vector share is the better choice, and it is one click or `fusion=weighted&alpha=0.7` away.

## Latency

Milliseconds per search inside the search service, without HTTP, with one search at a time. The table is the last of three
runs on a desktop machine with a browser open in the background; the spread covers all three. A first set of three runs was
discarded, because the machine was busier and the medians of a variant moved by almost 10 ms between its runs.

| Variant | p50 | p95 | p50, three runs | p95, three runs |
|---|---:|---:|---:|---:|
| Keyword | 13.3 | 21.9 | 13.3 to 14.4 | 20.5 to 22.5 |
| Vector | 21.7 | 37.2 | 21.7 to 24.4 | 32.3 to 40.3 |
| Hybrid RRF | 28.1 | 46.0 | 27.9 to 31.0 | 42.7 to 48.7 |
| Hybrid weighted 0.3 | 28.7 | 44.4 | 28.7 to 32.2 | 42.5 to 50.4 |
| Hybrid weighted 0.5 | 28.3 | 43.5 | 28.2 to 31.0 | 39.9 to 49.6 |
| Hybrid weighted 0.7 | 26.2 | 41.9 | 26.2 to 29.4 | 35.9 to 50.3 |

Hybrid search takes about 4 to 8 ms longer than vector search at the median. It does not add up both sides, because they run at the same time.

### By stage

The same 53 queries sent to `GET /api/search`, five times each after a warm-up pass, with the times that the API reports as
`timings_ms`. Each cell is p50 / p95 in milliseconds, from the last of three runs.

| Stage | Keyword | Vector | Hybrid RRF | Hybrid weighted 0.7 |
|---|---:|---:|---:|---:|
| `embed` | | 8.8 / 17.4 | 9.6 / 20.0 | 9.2 / 20.6 |
| `keyword` | 2.9 / 6.2 | | 4.2 / 8.6 | 4.3 / 9.7 |
| `vector` | | 6.0 / 10.2 | 6.1 / 10.5 | 6.1 / 10.4 |
| `fuse` | | | 0.1 / 0.2 | 0.2 / 0.2 |
| `explain` | 7.3 / 12.7 | 6.7 / 13.1 | 9.2 / 16.4 | 7.6 / 13.9 |
| `total` | 15.0 / 24.4 | 28.1 / 45.7 | 33.7 / 52.9 | 33.2 / 50.2 |

- Over the three runs, the median total was 13.2 to 15.0 ms for keyword, 24.3 to 28.1 for vector, 29.8 to 33.7 for RRF and
  28.6 to 33.2 for weighted fusion.
- The stages do not add up to the total. Parsing the query and opening the transactions belong to none of them, and in hybrid mode the
  keyword statement overlaps with the others.
- Explaining the results takes at least as long as either search statement. The fusion itself costs next to nothing.
- These totals are up to 7 ms above those of the experiment. They are from another process, which also records a trace and metrics
  for each search.

## Size of the index

The demo corpus has 1,425 chunks from 134 files. Sizes after one ingestion:

| What | Size |
|---|---:|
| Rows of `chunk` | 1,616 kB |
| Long texts and vectors that PostgreSQL stores apart (TOAST) | 2,320 kB |
| HNSW index on the vectors | 2,864 kB |
| GIN index on the words | 1,408 kB |
| Unique index on the chunk keys | 256 kB |
| Primary key | 48 kB |
| `chunk` with everything, also small internal structures | 8,648 kB |

At this size PostgreSQL does not use the HNSW index: reading all 1,425 vectors is cheaper, so vector results here are exact. The index
matters for larger corpora, where results become approximate, and nothing on this page measures that.

## Procedure

One experiment runs like this, in the worker:

1. A quality pass sends every query through every variant and scores the first ten results. It also warms the caches up, so its times are not used.
2. Five timing passes repeat the same searches, one after another. The variants take turns in a balanced order, in which each
   one follows every other one about equally often, so that a disturbance and warm caches favour none of them.
3. The percentiles cover the 265 times of a variant, 53 queries times five.

That makes 1,908 searches, which take about a minute. Labels, formats and rules of the queries are in
[demo/golden](../demo/golden/README.md): they were written by reading the corpus, before there was a search engine to look at. How
experiments are kept apart from ingestions, and what is stored with them, is in [ARCHITECTURE.md](ARCHITECTURE.md#evaluation).

The quality numbers were identical in every run: the first one after installation, the three repeats, and another installation from an empty
database. The times vary from run to run, as the table shows.

## Machine and versions

| Part | Value |
|---|---|
| Processor | AMD Ryzen 5 7600, 6 cores, 12 logical |
| System | Docker Desktop on Windows |
| Database | PostgreSQL 16.16, pgvector 1.0.0 |
| Embeddings | `BAAI/bge-small-en-v1.5`, ONNX Runtime 1.32.0 on the CPU |
| Chunking | 1,800 characters per prose chunk, 200 overlap |

Every experiment stores this information with its results, and the API returns it as `provenance`.

## How to reproduce

The demo stack runs this experiment by itself on the first start, and `scripts/smoke.sh` prints its table:

```sh
docker compose -f deploy/docker-compose.yml up --build --detach --wait
bash scripts/smoke.sh
```

That first run shares the machine with the checks of the script. For quiet times, open *Experiments*, choose the experiment and press
*Run again* with nothing else running. Quality has to come out the same, times depend on your machine.

### Your own experiment

Up to twelve variants can be compared, in the page under *New experiment* or through the API:

```sh
TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
api() { curl -s --config - "$@" <<<"oauth2-bearer = $TOKEN"; }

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

Settings that are left out get the defaults of the search: `fusion` (`rrf`), `alpha` (0.5), `rrf_k` (60), `candidates` (50) and
`ef_search` (100).

### Your own queries

Write a golden set in the [same format](../demo/golden/README.md#format) and load it for one of your sources, by name. Here the
bundled file:

```sh
docker compose -f deploy/docker-compose.yml run --rm -T seed \
  rankwise load-golden /dev/stdin --source resilience < demo/golden/resilience.yaml
```

Loading the same file again changes nothing. A changed file becomes a new version, and finished experiments keep the version they ran on. In Git Bash on
Windows, put `MSYS_NO_PATHCONV=1` in front of the command, or `/dev/stdin` is rewritten.

## Limits of these numbers

- **One corpus.** Fourteen libraries about the same topic. Another topic, language mix or documentation style can change the order of the variants.
- **53 queries.** Enough to show a difference of 0.067 and too few for small ones.
- **Yes-or-no labels.** A chunk is relevant or it is not. Borderline cases follow written rules, and other readers could decide some of them differently ([Judgement calls](../demo/golden/README.md#judgement-calls)).
- **A chosen weight.** 0.7 was the best of three weights on the same queries that it is judged by. Expect a smaller gain elsewhere.
- **A small index.** The times are for 1,425 chunks and one search at a time. Nothing here shows how it behaves with millions of chunks or many users.
- **One model.** A larger embedding model may do better on paraphrases. It was not tried.
