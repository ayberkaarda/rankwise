# ADR 0002: Syntax-aware code chunks

## Status

Accepted

## Context

Rankwise indexes source code alongside prose for keyword and vector retrieval.
Fixed line windows can split a function or class across separate chunks.
That can hide a symbol's signature, docstring, or enclosing scope from a result.
Evaluation sets need chunk identities that remain understandable across re-ingestion.
They should not depend on database-generated row IDs.
The project supports Python, TypeScript, Go, and Java at minimum.
Tree-sitter provides syntax trees for these languages and identifies code units.

## Decision

Use tree-sitter to create code chunks from function, method, and class units.
Do not use fixed line windows as the code chunking strategy.
Keep each selected syntax unit's source text as the chunk body.
Attach a context header with the file path, enclosing scope, and symbol signature.
Include a docstring in the indexed context when the unit has one.
Store start and end line numbers for locating the unit in its source file.
Build a stable key from the path and qualified symbol name: `path#Scope.symbol`.
Join nested scope names with periods in the qualified symbol name.
When a qualified symbol key repeats in one file, suffix later occurrences with `~2`, `~3`, and so on.
Assign duplicate suffixes in source order so re-ingestion yields the same keys.
Keep keys unique per source and chunking strategy.
Use a separate heading-based key scheme for prose chunks.
Record the chunk strategy so future strategies can coexist and be evaluated.

## Consequences

Syntax-aligned chunks keep code units together and provide useful location context.
Stable keys let evaluation relevance judgments refer to symbols rather than row IDs.
The context header adds indexed text and can affect both keyword and vector retrieval.
Large classes may still produce broad chunks that contain more than one useful behavior.
Nested or generated syntax can create chunks whose boundaries are technically valid but noisy.
Tree-sitter grammars and language-specific parsing behavior must be maintained.
Unsupported or malformed source may not yield the intended units and needs an ingestion policy.
Renaming a file or symbol changes its key, so existing relevance judgments may need updates.
Duplicate suffixes are stable only while duplicate symbols retain their source order.
No chunking quality results have been measured yet.

## Alternatives considered

- Fixed-size line windows: rejected because they can cut across syntax units.
- One chunk per file: rejected because retrieval would return overly broad code context.
- AST units without context headers: rejected because nested scope and signatures aid interpretation.
- Database IDs as evaluation keys: rejected because IDs do not survive re-ingestion reliably.
- Content hashes as keys: rejected because small edits would change identity for the whole unit.
