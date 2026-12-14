# Status

All planned phases are done. CI runs on every pull request and on `main`.

| Phase | Content | State |
|---|---|---|
| P0 | Skeleton: API, database schema, web page, Compose stack, CI | Done |
| P1 | Ingestion: repositories and documents, syntax-aware chunks, embeddings, worker and queue | Done |
| P2 | Keyword, vector and hybrid search with an explanation of every result | Done |
| P3 | Web app: search, explanation, rank map and sources | Done |
| P4 | Evaluation: experiments over the [golden query set](../demo/golden/README.md), comparison page, [benchmarks](benchmarks.md) | Done |
| P5 | Observability: [metrics, traces, logs and a Grafana dashboard](OBSERVABILITY.md) | Done |
| After P5 | [Sign-in](ARCHITECTURE.md#sign-in) with one access token | Done |

**Result of the evaluation.** On the demo corpus, rank fusion, the default, ties with vector search. Weighted fusion with 70 % vector is
better than vector search. Paraphrased questions are weak for every strategy.

**Open questions.** A second corpus, other values of the RRF constant and the number of candidates, and a larger embedding
model have not been measured. The known limitations are in the [README](../README.md#known-limitations).
