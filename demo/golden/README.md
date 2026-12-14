# Golden set: resilience

`resilience.yaml` holds 53 queries over [`demo/corpus`](../corpus/README.md) with the chunks that answer
them. It was written by reading the corpus before any search engine existed, so no label was chosen or
dropped because of what a retriever returned. Keep it that way: fix a label when reading the corpus shows
it is wrong, never because a strategy scores badly on it, and say why in the commit.

```
uv run --no-project --with pyyaml python demo/golden/validate.py
```

## Format

| Field | Meaning |
| --- | --- |
| `name`, `description` | Identify the set |
| `queries[].id` | Unique, kebab-case, stable; the prefix matches the category |
| `queries[].query` | The text typed into the search box |
| `queries[].category` | `identifier`, `keyword`, `paraphrase`, `mixed` or `docs` |
| `queries[].relevant_chunk_keys` | Every relevant chunk, at least one; order has no meaning |

Relevance is binary.

| Category | Count | What it stands for |
| --- | --- | --- |
| identifier | 10 | An exact symbol name, pasted from code or a stack trace |
| keyword | 10 | A rare literal term: a product, a constant, a command, a name |
| paraphrase | 13 | The intent, avoiding the key terms the code uses for it |
| mixed | 10 | Natural language with a symbol or domain term in it |
| docs | 10 | A question whose main answer is in the documentation |

The split follows what an engineer asks, not what a strategy is good at. Identifier and keyword queries
favour lexical search by nature and paraphrases favour vector search; report results per category.

## Chunk keys

Paths are relative to `demo/corpus`, with forward slashes: `go-retry/backoff.go#WithJitter`.

**Code: `path#Scope.symbol`**

- Scope is the chain of enclosing types. For a Go method it is the receiver type without pointer or type
  parameters: `CircuitBreaker.Execute`. The package or module name is not part of the key.
- Constructors are named as the language names them: `__init__`, `constructor`, and the class name in Java
  (`BulkheadImpl.BulkheadImpl`).
- The second and later definitions with the same key in a file get `~2`, `~3` in source order. This covers
  Java overloads, Python property setters (`success_threshold` is the getter, `success_threshold~2` the
  setter), and Python `@overload` and TypeScript overload signatures, which count as definitions.
- A literal `~` in a name is doubled (`run~2` becomes `run~~2`), so it cannot be mistaken for an overload suffix.
- A TypeScript arrow function assigned to a top-level `const` is a symbol: `fullJitterGenerator`.
- Keys are case-sensitive. `Limiter.Wait` and `Limiter.wait` are different chunks in `rate.go`.

**Prose: `path#heading-slug#n`**

- The slug is the GitHub one for the innermost heading only: drop markup and punctuation, lowercase, turn
  each space into a hyphen. Parent headings are not included. `### breaker.toJSON()` is `breakertojson`.
- A chunk belongs to the nearest heading above it; text before the first subheading belongs to the parent.
- `n` counts chunks within that section, from 1.

## Labelling rules

1. A chunk is relevant if someone who asked the query could stop at it, or could not complete the answer
   without it. Sharing vocabulary with the query is not enough, and lacking it is not a reason to leave a chunk
   out, in any category.
2. All libraries count unless the query names one. A correct answer in Go is correct for an unqualified query,
   and a reason to include or leave out a chunk in one library applies to its counterparts in the others.
3. A method key is used when the answer is in the method. The type key is added only when its own docstring or
   declaration answers the query.
4. For a bare symbol name the answer is its definition, with all overloads, plus a documentation section
   that is about that symbol. Other uses and mentions are not relevant. Case is ignored.
5. A sentence, parameter or table row in a chunk about something broader does not make it relevant when the same
   library has a chunk devoted to the point. When the library has no better place, the chunk is relevant if
   that passage alone tells the reader what to do.
6. A worked example is more than a mention: it counts when doing what the query asks is what the example sets
   out to show. One option among several unrelated examples does not. A sequence diagram counts when it shows
   the situation in the query.
7. Trivial delegating methods and getters are left out, unless they are the public entry point for the query.
8. Broad queries list the entry points of each library, not the helpers behind them.

Most queries have 1 to 5 relevant chunks. Seven have 6 to 9, because several libraries answer them.
`mx-exponential-backoff` ("retry with exponential backoff") has 25, because the corpus has many implementations
and examples of exactly that. Its Recall@5 and Recall@10 therefore cannot reach 1.0 for any strategy; read its
nDCG and MRR instead.

## Known ambiguities

- **Split sections.** All prose labels use `n = 1`, which assumes a section fits in one chunk or that its
  answer comes first. Labelled sections over 1,500 characters, where a small chunk size could move the answer
  to a later `n`:
  `circuit-breaker.md#wrapping-each-endpoint-with-a-circuit-breaker`, `fallback.md#usage`,
  `fallback.md#fallback-after-retries`, `hedging.md#usage`, `rate-limiter.md#partitioned-rate-limiter`,
  `cockatiel/readme.md#cockatiel` and `cockatiel/readme.md#exponentialbackoff`. Changing prose size or overlap
  does not need new labels as long as this holds.
- **Merged sections.** A chunker that joins short sections under one heading drops the keys of the others.
- **Module-level code.** The key format has no name for constants, variables and type aliases outside a
  type or function, such as the `ErrPermanent` block in `backoff-go/error.go` or `defaultOptions` in
  `cockatiel`. No label points there, even where such a block would also answer.
- **Nested functions.** Closures such as `wrapped_f` in `tenacity` are treated as part of the enclosing
  function and have no label.
- **Types and members.** Whether a type chunk holds the whole body or only its header is up to the chunker.
  Keys do not change, but how easy a type is to find does.
- **Overload numbering.** A chunker that skips `@overload` stubs or bodiless signatures shifts `~n`. The
  labelled suffixes belong to Java overloads with bodies and one Python property pair, which it does not affect.
- **Duplicate headings.** If a slug repeats within a file, `n` would have to continue across both sections.
  No labelled file repeats a labelled slug.

## Judgement calls

The labels were checked once by an independent reader working from the corpus text, again without search
results, and every proposed change was decided by the rules above. These are the calls another reader could
still reasonably make differently.

| Query | Call |
| --- | --- |
| `id-with-jitter` | Includes `WithJitter` from `go-retry`, which differs only in case |
| `kw-thundering-herd` | The term occurs once; chunks that state the same purpose in other words are in, jitter helpers that give no purpose are out |
| `pa-overall-time-budget` | Includes the `backoff` decorators, where `max_time` is the only documented way in that library |
| `pa-random-zero-to-delay` | Full jitter only; partial and symmetric jitter are out |
| `pa-cap-single-pause` | Caps applied to an existing schedule; strategies that merely accept their own maximum are out |
| `pa-too-many-in-flight` | Includes the factories whose default is immediate rejection |
| `pa-trial-call-after-outage` | Asks where the decision is made, so only the deciding code is in; settings, state diagrams and overviews are out |
| `pa-log-before-sleeping` | Ready-made log handlers only; hooks where the caller supplies the logging are out |
| `pa-expire-oldest-slice` | Time-based windows; the count-based windows are out |
| `mx-exponential-backoff` | Entry points, all four `withBackoff` overloads and full examples; internal delay arithmetic and lists of sample delays are out |
| `mx-success-threshold` | Settings and the code that closes the circuit. Cockatiel expresses the threshold as trial calls and a tolerated failure share |
| `mx-max-retries-attempts` | Includes Failsafe's `withMaxRetries` and its counterpart `withMaxAttempts`, which document the same distinction |

## What `validate.py` checks

Schema, unique ids and queries, manifest coverage, sizes and SHA-256 hashes, that each key's path is an
indexable corpus file, and that its scope, symbol or heading slug occurs there. It is a textual check:
it does not prove that a chunker emits the key. The ingestion tests should assert that every labelled key
exists among the produced chunks.
