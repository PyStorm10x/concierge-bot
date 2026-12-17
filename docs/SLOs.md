# Service Level Objectives

| SLI | Target | Measurement |
|-----|--------|-------------|
| Availability (bot responds) | 99.5% / month | `/readyz` 200 |
| p95 question latency | < 5s | `concierge_question_latency_seconds` |
| LLM error rate | < 2% | `concierge_llm_errors_total / concierge_questions_total` |
| Fallback rate (to operator) | < 20% | `answer_source=operator / total` |
| Cache hit rate | > 25% | `cache_hits / (hits + misses)` |

## Что делать при нарушении SLO

См. [07-runbook.md](07-runbook.md).
