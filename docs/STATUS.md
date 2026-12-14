# Status

Ingestion, search and the web app work end to end on `main`. CI runs on every pull request and on `main`.

| Phase | Content | State |
|---|---|---|
| P0 | Skeleton: API, database schema, web page, Compose stack, CI | Done |
| P1 | Ingestion: repositories and documents, syntax-aware chunks, embeddings, worker and queue | Done |
| P2 | Keyword, vector and hybrid search with an explanation of every result | Done |
| P3 | Web app: search, explanation, rank map and sources | Done |
| P4 | Evaluation: experiments over the [golden query set](../demo/golden/README.md), results page | In progress |
| P5 | Observability: metrics, traces, Grafana dashboard | In progress |

**What exists of P4.** The golden query set, the metric functions (Recall@k, MRR, nDCG) with their tests, and the tables. There is no
way to run an experiment yet, so no statement about which strategy ranks better is made anywhere.

**Next step.** Finish P4 and P5, and add their results and screenshots to the README.
