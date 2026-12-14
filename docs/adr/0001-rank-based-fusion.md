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

## Alternatives considered

- Add raw keyword and vector scores directly: rejected because their scales differ.
- Use weighted fusion as the only method: rejected because min-max scores vary by candidate set.
- Use a learned fusion model: deferred because the project has no training data for it.
- Use RRF only and omit weighted fusion: rejected because comparison is a project requirement.
