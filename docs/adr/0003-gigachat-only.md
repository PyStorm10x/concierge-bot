# ADR-0003: GigaChat as the only LLM and embeddings provider

## Status
Accepted (2026-12-17)

## Context
Previously supported OpenAI and Ollama. Removed in favor of single-provider
setup. Operational simplicity and single vendor contract.

## Decision
GigaChat is the only provider for LLM and embeddings. Ollama and
OpenAI code is removed entirely. Provider abstraction layer
(LlmClient Protocol, EmbeddingProvider Protocol) is kept — for
testability and future extensibility.

## Consequences
- Single external dependency: GigaChat API.
- Requires GIGACHAT_CREDENTIALS on every startup.
- Business risk: GigaChat availability = bot availability.
  Mitigation: circuit breaker, fallback to operator (Phase 4).
