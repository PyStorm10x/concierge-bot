# Architecture Decision Records (ADR)

Этот каталог фиксирует **ключевые архитектурные решения** проекта: что решили,
почему и какие у этого последствия. ADR помогают новым участникам понять
«почему сделано именно так» и не переделывать осознанные компромиссы.

## Что такое ADR

ADR (Architecture Decision Record) — короткий документ об одном решении.
Формат (упрощённый [Michael Nygard](https://adr.github.io/)):

```markdown
# NNNN. Краткое название решения

- **Статус:** Proposed | Accepted | Deprecated | Superseded by ADR-XXXX
- **Дата:** YYYY-MM-DD
- **Контекст:** какая проблема/силы влияли на решение

## Решение
Что именно решили сделать.

## Последствия
Что становится лучше / хуже / чем придётся платить.

## Альтернативы
Что рассматривали и почему отвергли.
```

## Индекс решений

| № | Решение | Статус |
| --- | --- | --- |
| [0001](0001-rag-instead-of-finetuning.md) | RAG вместо дообучения (fine-tuning) модели | Accepted |
| [0002](0002-vector-store-abstraction.md) | Абстракция векторного хранилища (Protocol) + локальный бэкенд | Accepted |
| [0003](0003-hybrid-llm-cloud-embeddings-local.md) | Гибрид: LLM — GigaChat, эмбеддинги — локально (fastembed) | Accepted |
| [0004](0004-circuit-breaker-for-llm.md) | Circuit breaker для LLM | Accepted |
| [0005](0005-redis-fail-open-with-circuit.md) | Redis fail-open + предохранитель `_RedisGate` | Accepted |
| [0006](0006-telegram-long-polling.md) | Telegram long polling вместо webhook | Accepted |
| [0007](0007-fallback-to-llm.md) | Fallback на свободный ответ LLM с пометкой | Accepted |
| [0008](0008-single-pass-markdown-to-html.md) | Однопроходная конвертация Markdown→HTML | Accepted |
| [0009](0009-pdf-cryptography-dependency.md) | Зависимость `cryptography` для чтения AES-PDF | Accepted |

## Как добавить новый ADR

1. Создайте файл `docs/adr/NNNN-краткое-название.md` (NNNN — следующий номер).
2. Используйте шаблон выше.
3. Добавьте строку в таблицу индекса.
4. Если решение заменяет прежнее — пометьте старое как
   `Superseded by ADR-NNNN` и укажите это в новом.
