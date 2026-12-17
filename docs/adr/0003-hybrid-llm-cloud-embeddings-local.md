# ADR-0003: Hybrid setup — GigaChat LLM, local embeddings

## Status
Accepted (2026-12-17)

## Context
Previously supported OpenAI and Ollama for LLM. GigaChat was chosen as the
LLM provider: best quality for Russian, single vendor contract, no local GPU
needed.

Embeddings were initially switched to GigaChat API too, but this turned out
to be a mistake: indexing is an offline batch process, and the embeddings
endpoint requires a paid balance (HTTP 402 blocks indexing entirely).
Embeddings are a commodity: a local model gives sufficient quality.

## Decision
- **LLM — GigaChat (cloud):** quality for Russian, no local GPU.
- **Embeddings — local (fastembed, default `intfloat/multilingual-e5-large`,
  1024 dim):** cheap, offline, private. Cloud embeddings stay available as an
  option (`EMBEDDING_PROVIDER=gigachat`).
- Provider abstraction layer (`LlmClient` Protocol, `EmbeddingProvider`
  Protocol) is kept — for testability and future extensibility.

## Asymmetric prefixes (e5)
`multilingual-e5-large` is an asymmetric model: documents are indexed with the
`passage: ` prefix, queries with the `query: ` prefix. fastembed does not add
these prefixes automatically, so they are added in `LocalEmbeddingProvider`:
`embed()` — `passage: `, `embed_query()` — `query: `.

## Consequences
- `GIGACHAT_CREDENTIALS` is required for `run` (LLM) and for
  `EMBEDDING_PROVIDER=gigachat`; the `index` command works without it.
- Indexing does not depend on external API availability or balance.
- The embedding model is downloaded once on first start (~2.2 GB).
- Changing `EMBEDDING_MODEL` changes vector dimension: the old vector index
  is incompatible, `/reindex` is required.
- Business risk: GigaChat availability = answer generation availability.
  Mitigation: circuit breaker, fallback to operator (ADR-0004).
