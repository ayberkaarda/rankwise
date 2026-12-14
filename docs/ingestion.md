# Ingestion

How a repository or document becomes searchable chunks: what is accepted, how it is split, how chunks are named and
which limits apply. The code is in [`rankwise/ingest`](../backend/src/rankwise/ingest); the threat model is in
[ARCHITECTURE.md](ARCHITECTURE.md#untrusted-input).

- [Submitting a source](#submitting-a-source)
- [Stages and status](#stages-and-status)
- [Submitting a source again](#submitting-a-source-again)
- [What is indexed](#what-is-indexed)
- [Code chunks](#code-chunks)
- [Prose chunks](#prose-chunks)
- [Chunk keys](#chunk-keys)
- [Embedding](#embedding)
- [Limits and settings](#limits-and-settings)
- [Errors](#errors)

## Submitting a source

A repository is named by its URL. A document is uploaded as the form field `file`:

```sh
TOKEN="$(docker compose -f deploy/docker-compose.yml exec -T db access-token </dev/null)"
api() { curl -s --config - "$@" <<<"oauth2-bearer = $TOKEN"; }
api http://localhost:8480/api/sources -H 'Content-Type: application/json' \
  -d '{"kind": "repo", "uri": "https://github.com/sethvargo/go-retry"}'
api http://localhost:8480/api/sources -F file=@docs/ARCHITECTURE.md
```

Both answer `202` with the id and status of the source. The work is done by the worker process.

A repository URL must use `https`, name a public host and carry no credentials, query or fragment. The commit at the tip of
the default branch is read. There is no way to choose another branch or to sign in to a private repository.

The bundled demo corpus is queued by `rankwise seed-demo`, which Compose runs on every start. An unchanged corpus is left
alone. It appears as one repository source named `resilience`. The command also stores the golden set of the corpus and
queues the default experiment, once.

## Stages and status

A source is `queued`, `running`, `ready` or `failed`. While it runs, `GET /api/sources/{id}/status` reports the stage:

| Stage | Work | `processed` and `total` count |
|---|---|---|
| `fetch` | Find the latest commit and download it, or read the uploaded file | nothing |
| `parse` | Split every file into chunks | files |
| `embed` | Compute a vector for every chunk | chunks |
| `store` | Replace the chunks of the source in one transaction | chunks |

The status is about the latest run, not about what can be searched. A source that is submitted again is searched as it was
before until its run has finished, and then appears with all of its new chunks at once. If the run fails, the earlier chunks
stay. `chunk_count` and `chunks_by_kind` count what is stored now.

A source can be `ready` and still have an `error`: it is searchable, but some files could not be processed in time. Submitting it
again processes them again. The list and the details of sources contain `error`, and the sources page shows it.

## Submitting a source again

A repository is identified by its URL, without `.git`, and a document by its file name. Submitting one again updates it:

- If the content, the chunking settings, the parser versions and the model are all the same, nothing is done.
- Otherwise all chunks of the source are replaced. If the update fails, the source is `failed`, and searches
  keep using the old chunks until an update succeeds.
- A source that is submitted while it runs gets one more run afterwards.

## What is indexed

| Files | Split by |
|---|---|
| `.py`, `.pyi` | Python syntax tree |
| `.ts`, `.mts`, `.cts`, `.tsx` | TypeScript syntax tree |
| `.go` | Go syntax tree |
| `.java` | Java syntax tree |
| `.md`, `.markdown` | Headings, then size |
| `.txt` | Size |
| `.pdf` (uploads only) | Size, over the extracted text |

In a repository these are left out: all other file types, symbolic links, submodules, everything under `node_modules` or `vendor`,
files over 512 KiB, files that are not UTF-8 text, code with syntax errors and code that looks minified. What is skipped while
parsing is counted by reason in the worker log. An uploaded document that cannot be used fails instead, with the reason.

Text is read from PDFs that have a text layer. Scanned pages are not recognised, and encrypted files are refused.

## Code chunks

There is one chunk for each function, method and type, and fixed line windows are not used.

- **Text.** Always a run of whole source lines, so line numbers are exact. Comments, decorators and annotations directly above a
  symbol belong to its chunk.
- **Types.** The chunk of a class, interface, struct or enum ends before its first method. A type without methods is one chunk.
- **Context header.** The path, the enclosing types and the signature, for example:

  ```text
  failsafe/core/src/main/java/dev/failsafe/RetryPolicyBuilder.java
  in RetryPolicyBuilder
  public RetryPolicyBuilder<R> withJitter(double jitterFactor)
  ```

  It is searched with a higher weight than the text and is embedded together with it.
- **Very large symbols.** A chunk over 100,000 characters is left out.
- **No chunk of their own.** Constants, variables, type aliases and functions inside functions. A nested function is part of the
  text of the outer one. Fields that a type declares after its first method are in no chunk.

In TypeScript, a function assigned to a top-level `const` counts as a function. Kinds are `function`, `method` and `class`; every type has the
kind `class`.

## Prose chunks

Markdown is split at headings, and a chunk never spans two sections. A section longer than 1800 characters is split further,
between paragraphs, list items and code blocks where possible, and neighbouring chunks share up to 200 characters. Lines are never cut.
A single line that is longer than the limit becomes a chunk by itself.

The first chunk of a section has the kind `section` and the following ones `paragraph`. The context header is the path and the trail
of headings: `go-retry/README.md > Retry > Modifiers (Middleware) > MaxRetries`.

Plain text and PDF text have no headings, so the whole file is one section.

## Chunk keys

Every chunk has a readable key that is unique within its source and stays the same when the source is ingested again. Evaluation
queries refer to chunks by these keys.

| Key | Chunk |
|---|---|
| `go-retry/backoff.go#WithJitter` | A function |
| `tenacity/tenacity/stop.py#stop_after_attempt.__call__` | A method, after the types that enclose it |
| `failsafe/…/RetryPolicyBuilder.java#RetryPolicyBuilder.withJitter~2` | The second definition with the same name, in source order |
| `go-retry/README.md#maxretries#1` | The first chunk below a heading, named by its slug |
| `notes.txt#document#1` | Text without a heading |

- For a Go method, the scope is the receiver type without pointer or type parameters.
- A `~` that is part of a name is doubled, so it cannot be taken for a number.
- If a heading occurs twice in a file, the numbers continue across both sections.
- A key changes when the file, the symbol or the heading is renamed.

## Embedding

The model is [`BAAI/bge-small-en-v1.5`](https://huggingface.co/BAAI/bge-small-en-v1.5), with 384 dimensions. Header and text are embedded
together and the vector is normalised.

The model reads 512 tokens. A longer chunk is stored and searched by keyword in full, but its vector covers only the beginning. In
the demo corpus this concerns 39 of 1,425 chunks.

## Limits and settings

| Variable | Default | Limit |
|---|---|---|
| `RANKWISE_CHUNK_MAX_CHARS` | `1800` | Size of a prose chunk, in characters |
| `RANKWISE_CHUNK_OVERLAP` | `200` | Characters shared by neighbouring prose chunks |
| `RANKWISE_MAX_UPLOAD_BYTES` | 20 MiB | One uploaded document |
| `RANKWISE_MAX_STORED_UPLOAD_BYTES` | 1 GiB | All stored documents together |
| `RANKWISE_MAX_CONCURRENT_UPLOADS` | `8` | Uploads that arrive at the same time. nginx has the same limit, in `deploy/nginx.conf` |
| `RANKWISE_UPLOAD_TIMEOUT_SECONDS` | `120` | Time for one upload to arrive |
| `RANKWISE_MAX_INDEX_CHUNKS` | `250000` | Chunks of all sources together |
| `RANKWISE_MAX_INDEX_BYTES` | 1 GiB | Text, keys and headers of all chunks together |
| `RANKWISE_STATEMENT_TIMEOUT_SECONDS` | `10` | One statement of an API request. Searches have a [limit of their own](search.md#settings) |
| `RANKWISE_MAX_UNFINISHED_JOBS` | `100` | Sources that wait or run |
| `RANKWISE_MAX_PDF_PAGES` | `500` | Pages of a PDF |
| `RANKWISE_MAX_REPO_BYTES` | 200 MiB | Download of a repository |
| `RANKWISE_MAX_REPO_FILES` | `5000` | Files to index in a repository |
| `RANKWISE_MAX_REPO_TEXT_BYTES` | 50 MiB | Text to index in a repository |
| `RANKWISE_MAX_REPO_FILE_BYTES` | 512 KiB | One file of a repository. Larger ones are skipped |
| `RANKWISE_MAX_SOURCE_CHUNKS` | `50000` | Chunks of a source |
| `RANKWISE_MAX_SOURCE_BYTES` | 100 MiB | Text, keys and headers of all chunks of a source |
| `RANKWISE_FETCH_TIMEOUT_SECONDS` | `300` | Reading a repository |
| `RANKWISE_PARSE_TIMEOUT_SECONDS` | `60` | Parsing one file, tried up to three times |
| `RANKWISE_JOB_TIMEOUT_SECONDS` | `3600` | One ingestion |
| `RANKWISE_WORKER_LEASE_SECONDS` | `60` | Time after which the source of a vanished worker is taken over |
| `RANKWISE_WORKER_MAX_ATTEMPTS` | `3` | Attempts before a source whose worker keeps vanishing fails |

Byte values are given to the variables as plain numbers. The limits on uploads, the queue and statements are read by the API, all others by the worker. A changed chunk size applies to a
source the next time it is submitted. In Compose, add the variables to the `environment` of the service.

## Errors

| Status | When |
|---|---|
| 413 | The upload is too large |
| 415 | The document is not Markdown, PDF or text, or the request is neither JSON nor a form |
| 422 | The URL is not acceptable, or the file is empty, binary or not a PDF despite its name |
| 401 | The access token is missing or wrong, or the session has ended ([Sign-in](ARCHITECTURE.md#sign-in)) |
| 408 | The upload took too long to arrive |
| 429 | Too many sources are unfinished, or too many documents are being uploaded. `Retry-After` says when to try again |
| 503 | The database took too long to answer. `Retry-After` says when to try again |
| 507 | The stored documents would take too much space |

**A full index.** The worker adds up the index in the transaction that replaces the chunks of a source. The chunks that are replaced
do not count. If the new version does not fit, the source becomes `failed`, `error` gives the numbers, and the version that was
indexed before stays searchable. A source may always be replaced by a smaller version, also after a limit was lowered.

Problems that only the worker can find, such as a repository that does not exist, make the source `failed`, with the reason in `error`.
