# Runbook: типовые инциденты

> **Аудитория:** дежурные инженеры, администраторы.
> **Цель:** пошаговые действия при типовых инцидентах.
> Связанные документы: [05-operations.md](05-operations.md),
> [06-troubleshooting.md](06-troubleshooting.md), [SLOs.md](SLOs.md).

---

## Бот не стартует

1. `docker compose logs bot | tail -50`
2. Если `ValueError: GIGACHAT_CREDENTIALS must be base64(client_id:secret)` —
   исправить `.env`.
3. Если `ValueError: TELEGRAM_TOKEN...` — исправить `.env`.
4. Если `ConnectionError: postgres/redis/chroma` — `docker compose ps`,
   дождаться healthy.
5. `/readyz` через `curl localhost:8080/readyz` — покажет, какая зависимость
   красная.

---

## GigaChat недоступен

**Симптом:** `LLM circuit breaker OPEN`, вопросы уходят оператору.

1. Проверить статус GigaChat: `curl /api/v1/models` с валидным токеном.
2. Проверить в логах `GigaChatAuth` — не истёк ли token.
3. Если проблема на стороне GigaChat — мониторить статус-страницу,
   сообщить пользователям (в `/help` прописать «при технических сложностях
   пишите оператору»).
4. Если проблема в credentials — ротация (см. [05-operations.md](05-operations.md)
   → «Ротация GIGACHAT_CREDENTIALS»).
5. После восстановления circuit breaker закроется автоматически через
   `CB_RECOVERY_TIMEOUT` (600 с).

---

## Redis недоступен

**Симптом:** `rate_limiter_degraded=true` в `/stats`; кэш не работает.
Бот продолжает работать (fail-open). Не критично.

Действия: `docker compose ps redis`; рестарт → `docker compose restart redis`.
После восстановления Redis «предохранитель» `_RedisGate` сбросится сам
(30 секунд).

---

## Postgres недоступен

**Симптом:** ошибки `Database` в логах; история запросов не пишется.
Бот продолжает работать (`log_query` fail-safe).

Действия: проверить контейнер `docker compose ps postgres`;
рестарт → `docker compose restart postgres`.

---

## Высокий fallback rate

**Симптом:** alert `HighFallbackRate` (доля `answer_source="operator"` > 30%).

Причины: мало документов / плохое качество базы / промпт.

Действия: посмотреть топ вопросов без ответа в `/stats`, добавить документы
или понизить `RAG_SIMILARITY_THRESHOLD`. Пороги — в [SLOs.md](SLOs.md).

---

## Сброс базы знаний

`/reset` в админ-чате. Аудит действий — `audit_log`:

```sql
SELECT * FROM audit_log ORDER BY id DESC LIMIT 10;
```
