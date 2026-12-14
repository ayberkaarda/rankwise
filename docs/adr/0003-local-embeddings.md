# ADR 0003: Local embeddings with ONNX on CPU

## Status

Accepted

## Context

Rankwise uses dense vectors as one side of hybrid code and document retrieval.
The demo must run offline and must not require an embedding service API key.
The embedding model has to be available in the deployed backend image.
Document and query vectors must use one compatible model and dimension.
The project needs a repeatable setup for local development and review.
Runtime downloads would make startup depend on network access and external availability.

## Decision

Run embeddings with ONNX Runtime on CPU.
Use `BAAI/bge-small-en-v1.5` as the embedding model.
Bake the model files into the backend image during image build.
Do not download model files during application startup or query handling.
Produce 384-dimensional float32 vectors and normalise them.
Apply the model's query instruction to queries only; do not add it to document text.
Provide an `Embedder` interface for document batches and single queries.
Use a deterministic hash embedder only in tests, never as a silent runtime fallback.
Report embedder readiness through the service health response.

## Consequences

The demo can embed text without a remote service or API key at runtime.
Baking model files into the image increases image size and build time.
CPU inference uses local compute and may add query latency under load.
The model choice, pooling, normalisation, and query instruction become part of index compatibility.
Changing the model or preprocessing requires re-embedding stored chunks for consistent search.
Offline operation depends on the model being present in the built image.
A failed model build or load should be visible as an embedder health failure.
CPU execution avoids a GPU requirement but does not guarantee a particular throughput.
No embedding quality or latency measurements have been made yet.

## Alternatives considered

- Call a hosted embedding API: rejected because runtime access would violate offline operation.
- Download model files on first startup: rejected because startup would depend on network access.
- Run a larger transformer model: rejected for the initial project because image and CPU costs rise.
- Use a hash vectoriser in production: rejected because it does not provide semantic embeddings.
- Use GPU-only inference: rejected because a GPU would be required for the demo environment.
