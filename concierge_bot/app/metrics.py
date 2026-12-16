"""Метрики Prometheus для concierge-bot."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

QUESTIONS_TOTAL = Counter(
    "concierge_questions_total",
    "Total questions processed",
    ["answer_source"],  # kb | kb_weak | llm | operator | cache
)
QUESTION_LATENCY = Histogram(
    "concierge_question_latency_seconds",
    "Latency of question processing",
    buckets=[0.5, 1, 2, 5, 10, 30, 60],
)
CACHE_HITS_TOTAL = Counter(
    "concierge_cache_hits_total",
    "Cache hits",
)
CACHE_MISSES_TOTAL = Counter(
    "concierge_cache_misses_total",
    "Cache misses",
)
LLM_ERRORS_TOTAL = Counter(
    "concierge_llm_errors_total",
    "LLM errors",
    ["error_type"],
)
LLM_RETRIES_TOTAL = Counter(
    "concierge_llm_retries_total",
    "LLM request retries",
    ["reason"],  # connection | 5xx
)
INDEXED_DOCUMENTS = Gauge(
    "concierge_documents_indexed",
    "Documents in vector DB",
)
