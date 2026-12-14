# ADR 0001: Rank-based fusion for hybrid search

## Status

Accepted

## Context

Rankwise combines keyword and vector retrieval for each hybrid query.
The two retrieval methods return scores with different meanings and scales.
Directly adding raw scores would let one side dominate because of its score range.
Keyword retrieval uses PostgreSQL `ts_rank_cd` over a generated `tsvector`.
`ts_rank_cd` is not BM25; it provides the project's BM25-style keyword ranking.
Vector retrieval orders chunks by cosine distance to the query embedding.
The project needs a default that can combine these lists without equating their scores.
It also needs a way to compare fusion choices on the same evaluation set.
The search API must expose both the selected fusion and the side contributions.

## Decision

Use Reciprocal Rank Fusion (RRF) as the default hybrid fusion method.
Retrieve up to 50 candidates from each side before fusion.
Assign ranks starting at 1 within each side's candidate list.
For each chunk, add `1 / (60 + rank)` for every side that returned it.
Use zero contribution for a side that did not return the chunk.
Sort by the fused score, then by chunk key to make ties deterministic.
Return the requested number of results after fusion.
Keep weighted fusion as a selectable comparison method.
For weighted fusion, min-max normalise scores separately over each side's candidates.
Combine the normalised values as `alpha * vector + (1 - alpha) * keyword`.
Use `alpha = 0.5` by default; if a side's candidates share one score, assign 1.0.
Expose each side's rank, raw score, and contribution in the result explanation.
Treat fusion settings as experiment variant configuration so evaluation can compare them.

Run both sides with a candidate limit that the vector index can fill, so `candidates` never exceeds
`ef_search`.

## One-sided and two-sided hits

RRF with these defaults has a property that is easy to miss. Let `k` be the RRF constant and `n` the
number of candidates per side.

- The best possible one-sided hit has rank 1 on its side: `1 / (k + 1)`.
- The worst possible two-sided hit has rank `n` on both sides: `2 / (k + n)`.

With `k = 60` and `n = 50` these are `1/61 = 0.0164` and `2/110 = 0.0182`.
So every chunk that both sides returned ranks above every chunk that only one side returned, whatever
the individual ranks are.

In general, `2 / (k + n) > 1 / (k + 1)` holds exactly when `n < k + 2`:

| `k` | `n` | Best one-sided | Worst two-sided | Can a one-sided hit come first? |
| --- | --- | -------------- | --------------- | ------------------------------- |
| 60  | 50  | 1/61 = 0.0164  | 2/110 = 0.0182  | No                              |
| 60  | 62  | 1/61 = 0.0164  | 2/122 = 0.0164  | Equal score, chunk key decides  |
| 60  | 100 | 1/61 = 0.0164  | 2/160 = 0.0125  | Yes                             |
| 10  | 50  | 1/11 = 0.0909  | 2/60 = 0.0333   | Yes                             |

What this implies:

- With the defaults, the fused list is the intersection of the two candidate lists followed by the
  rest. Agreement between the sides counts first and the ranks only order chunks within each group.
- A chunk that one side ranks first and the other side does not return is placed after the whole
  intersection. If the intersection has at least as many chunks as the requested number of results,
  that chunk does not appear at all.
- Hybrid search therefore cannot lift a relevant chunk that only the vector side finds above a
  mediocre chunk that both sides find. It can come first only if the candidate lists are disjoint.
- Plain query terms are alternatives, so the keyword side often fills its list. That makes a large
  intersection more likely.
- Raising `candidates` above `k + 2`, or lowering `k` below `candidates - 2`, makes the opposite order
  possible. It does not make it likely: the one-sided hit still has to rank near the top and the
  two-sided one near the bottom of both lists.
- Weighted fusion has no such bound. A two-sided hit that is last on both sides scores 0, while a
  one-sided hit that is first on its side scores `alpha` or `1 - alpha`.

Whether the property helps or hurts depends on the corpus and the queries, and this record does not
claim either. `rrf_k` and `candidates` are experiment parameters so that the evaluation can measure it.

## Consequences

RRF avoids treating keyword scores and vector similarities as directly comparable.
Its behavior depends on ranks, so score gaps within one candidate list do not affect fusion.
The fixed candidate limit can omit a relevant chunk ranked below position 50 on either side.
The constant 60 is a chosen default, not a measured optimum.
Weighted fusion can respond to score gaps, but its min-max values depend on each result set.
An outlier score can compress the other candidates' normalised values.
The constant-score rule gives every candidate on that side a full value of 1.0.
That rule can give a flat side substantial influence even when its scores carry no ordering signal.
Both options can be evaluated on the same binary relevance sets and reported separately.
No retrieval quality or latency result is assumed by this decision.

## Measured

14 December 2026: 53 labelled queries over the demo corpus of 1,425 chunks, six variants fixed before the first
run. The method and all numbers are in [benchmarks.md](../benchmarks.md).

| Variant             | nDCG@10 | Difference to vector search, 95% interval |
| ------------------- | ------- | ----------------------------------------- |
| Vector              | 0.6057  |                                           |
| Hybrid RRF, `k` 60  | 0.6058  | +0.0001 (-0.0705 to +0.0717)              |
| Hybrid weighted 0.3 | 0.5841  | -0.0216 (-0.1137 to +0.0764)              |
| Hybrid weighted 0.5 | 0.6416  | +0.0359 (-0.0271 to +0.1042)              |
| Hybrid weighted 0.7 | 0.6731  | +0.0674 (+0.0252 to +0.1155)              |
| Keyword             | 0.4933  | -0.1124 (-0.2261 to +0.0040)              |

- RRF ties with vector search. It ranks 19 queries better, 17 worse and 17 the same.
- The property described above costs results. For `ready-made logger that reports the error and how long until the
  next try`, vector search has a right answer in second place and keyword search does not return it. RRF
  puts it 14th, behind chunks that both sides returned.
- Only weighted fusion with `alpha = 0.7` is shown to be better than vector search. The intervals are per comparison,
  from one corpus.

What follows for the default: it stays RRF, although RRF is not the best variant here. It has no weight that has to
be tuned for each corpus, and 0.7 was the best of three weights on the same queries that it was judged by. A
second corpus with the same result would be a reason to look at this again. Whoever has labelled queries should
measure, and choose weighted fusion if it wins. Other values of `k` and other numbers of candidates have not been measured.

## Alternatives considered

- Add raw keyword and vector scores directly: rejected because their scales differ.
- Use weighted fusion as the only method: rejected because min-max scores vary by candidate set.
- Use a learned fusion model: deferred because the project has no training data for it.
- Use RRF only and omit weighted fusion: rejected because comparison is a project requirement.
