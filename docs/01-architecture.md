# Архитектура `concierge_bot`

> **Аудитория:** разработчики, аналитики, тимлиды.
> **Цель:** за 15–20 минут понять, из чего состоит система и как проходит запрос.

## Содержание
1. [Что делает система](#1-что-делает-система)
2. [Контекст системы (уровень 1)](#2-контекст-системы-уровень-1)
3. [Компоненты (уровень 2)](#3-компоненты-уровень-2)
4. [Слои и зависимости](#4-слои-и-зависимости)
5. [Поток обработки вопроса](#5-поток-обработки-вопроса)
6. [Поток индексации знаний](#6-поток-индексации-знаний)
7. [Данные: что и где хранится](#7-данные-что-и-где-хранится)
8. [Защита от галлюцинаций](#8-защита-от-галлюцинаций)
9. [Надёжность и деградация](#9-надёжность-и-деградация)
10. [Конфигурация](#10-конфигурация)
11. [Точки расширения](#11-точки-расширения)
12. [Карта кода](#12-карта-кода)

---

## 1. Что делает система

`concierge_bot` — Telegram-бот поддержки, который отвечает на вопросы клиентов
**на основе загруженной базы знаний** (RAG). Ключевые свойства:

- **Опора на базу знаний.** Ответ строится по найденным фрагментам документов,
  а не по «памяти» модели — это снижает риск выдуманных фактов.
- **Честный fallback.** Если в базе нет уверенного ответа, бот либо отвечает
  общими знаниями LLM с явной пометкой, либо передаёт вопрос оператору.
- **Инкрементальная база знаний.** Документы (`.txt`, `.md`, `.pdf`, URL)
  индексируются и обновляются поштучно, без полной переиндексации.
- **Гибридная архитектура.** embeddings — локально (fastembed), GigaChat —
  только LLM; векторное хранилище (ChromaDB/локальное) выбирается через `.env`.
- **Устойчивость.** Недоступность LLM, Redis или БД не «роняет» бота
  (см. [Надёжность](#9-надёжность-и-деградация)).

Точка входа — `concierge_bot/main.py`: одна команда запускает бота, индексацию или
очистку данных.

---

## 2. Контекст системы (уровень 1)

Кто и что взаимодействует с системой:

```mermaid
flowchart LR
    Client[Клиент в Telegram] -->|вопрос| Bot[concierge_bot]
    Admin[Оператор/админ] -->|команды, файлы| Bot
    Bot -->|ответ, уведомление| Client
    Bot -->|ответ, уведомление| Admin

    Bot -->|OAuth2 + генерация| LLM[(GigaChat API: LLM)]
    Bot -->|эмбеддинги локально| EMB[(fastembed)]
    Bot -->|векторы| VDB[(Векторное хранилище)]
    Bot -->|кэш, лимиты| Redis[(Redis)]
    Bot -->|история, метаданные, аудит| DB[(PostgreSQL / SQLite)]
    Bot -->|загрузка| SRC[(Файлы / веб-страницы)]
    OPS[Мониторинг] -->|/healthz, /readyz, /metrics| Bot
```

- **Клиент** — задаёт вопросы обычными сообщениями.
- **Оператор/администратор** — наполняет базу знаний и смотрит статистику.
- **Мониторинг** — снимает health-статус и Prometheus-метрики с порта 8080.

### Внешние зависимости

| Зависимость | Назначение | При сбое |
| --- | --- | --- |
| **GigaChat** | Генерация ответов (LLM) | Circuit breaker → fallback оператору |
| **PostgreSQL / SQLite** | `query_log`, `document_meta`, `audit_log` | Fail-safe: история не пишется, ответы работают |
| **Redis** | Кэш ответов и rate limiting | Fail-open: кэш и лимиты отключаются |
| **ChromaDB** (или local JSON) | Векторное хранилище | Fallback оператору |

---

## 3. Компоненты (уровень 2)

Внутреннее устройство (слоистое):

```mermaid
flowchart TB
    subgraph Bot["bot/ — Telegram (aiogram 3)"]
        H[handlers.py]
        A[admin.py]
        F[filters.py IsAdmin]
        FM[formatter.py]
        C[context.py BotContext]
    end

    subgraph Services["services/ — бизнес-логика"]
        CONV[conversation.py ConversationService]
        CACHE[cache.py AnswerCache / RateLimiter]
        STATS[stats.py StatsService]
    end

    subgraph RAG["rag/ — поиск и знания"]
        IDX[indexing.py]
        RET[retriever.py]
        CH[chunking.py]
        LD[loaders.py]
        EMB[embeddings.py]
        PR[prompt.py]
        SF[store_factory.py]
        VS[vector_store.py / local_store.py]
    end

    subgraph LLM["llm/ — генерация"]
        FB[base.py LlmClient + CircuitBreaker]
        FA[factory.py]
        GA[gigachat_auth.py GigaChatAuth]
        GC[gigachat_client.py GigaChatClient]
    end

    subgraph Storage["storage/ — данные"]
        MOD[models.py]
        REP[repository.py Database]
    end

    subgraph Health["health/ — HTTP"]
        HS[server.py /healthz /readyz /metrics]
    end

    subgraph App["app/ — инфраструктура"]
        CFG[config.py Settings]
        EXC[exceptions.py]
        LOG[logging_setup.py]
        MET[metrics.py Prometheus]
        COR[correlation.py]
    end

    H --> CONV
    A --> IDX
    A --> STATS
    H --> FM
    H --> CACHE
    CONV --> RET
    CONV --> FB
    CONV --> CACHE
    CONV --> REP
    IDX --> LD
    IDX --> CH
    IDX --> VS
    RET --> VS
    VS --> EMB
    SF --> VS
    SF --> EMB
    FB --> PR
    GC --> FB
    GC --> GA
    FA --> GC
    STATS --> VS
    STATS --> REP
    STATS --> CACHE
    C --> CONV
    C --> IDX
    C --> STATS
    C --> FA
    C --> EMB
    C --> CACHE
    C --> REP
    HS --> REP
    HS --> CACHE
    HS --> FA
    HS --> MET
    CONV --> MET
    GC --> MET
```

Каждый компонент подробно описан в [API-документе](02-api.md).

---

## 4. Слои и зависимости

Проект разделён на слои. **Зависимости направлены «вниз»** — верхние слои знают
о нижних, но не наоборот:

```
bot/        (транспорт: Telegram)
  ↓
services/   (бизнес-логика: ответ, кэш, статистика)
  ↓
rag/  llm/  (доменные интеграции: поиск, генерация)
  ↓
storage/    (данные)
  ↓
app/        (инфраструктура: конфиг, исключения, логи)
```

| Слой | Ответственность | Каталог |
| --- | --- | --- |
| **app** | Конфигурация (`Settings`), доменные исключения, логирование | `concierge_bot/app/` |
| **storage** | Модели БД и async-репозиторий | `concierge_bot/storage/` |
| **rag** | Загрузка → чанкинг → эмбеддинги → хранилище → поиск | `concierge_bot/rag/` |
| **llm** | Клиент GigaChat (OAuth2, chat completions, retry) + circuit breaker | `concierge_bot/llm/` |
| **health** | HTTP-эндпоинты `/healthz`, `/readyz`, `/metrics` | `concierge_bot/health/` |
| **services** | Пайплайн ответа, кэш/лимиты, метрики | `concierge_bot/services/` |
| **bot** | Обработчики aiogram, форматирование, DI-контейнер | `concierge_bot/bot/` |

### Слои подробно

- **bot/** — транспортный слой Telegram: `handlers.py` обрабатывает вопросы
  пользователей (валидация длины, rate limit, вызов `ConversationService`),
  `admin.py` — админ-команды с записью в `audit_log`, `validation.py` проверяет
  загружаемые файлы, `context.py` хранит `BotContext` (DI-контейнер).
- **services/** — бизнес-логика: `ConversationService` оркестрирует RAG-пайплайн
  (кэш → retriever → kb/kb_weak/llm/operator), `cache.py` реализует Redis-кэш
  и rate limiter с fail-open `_RedisGate`, `stats.py` — статистику для админки.
- **rag/** — работа со знаниями: загрузчики (`loaders.py`), чанкинг,
  эмбеддинги локально (fastembed), векторное хранилище (ChromaDB или локальный JSON),
  retriever с порогом similarity, промпты и индексация.
- **llm/** — интеграция с GigaChat: `GigaChatAuth` получает и кэширует OAuth2-токен,
  `GigaChatClient` выполняет chat completions с retry и circuit breaker,
  `base.py` определяет `LlmClient` Protocol и `CircuitBreaker`.
- **storage/** — данные: SQLAlchemy-модели (`query_log`, `document_meta`,
  `audit_log`) и async-репозиторий `Database` с fail-safe методами.

### Внедрение зависимостей

Все зависимости собираются **в одном месте** — `build_context()` в
`concierge_bot/main.py` — и складываются в dataclass `BotContext`
(`concierge_bot/bot/context.py`). Обработчики получают его как аргумент `ctx`.
Это упрощает тестирование: в тестах `ctx` подменяется моком.

```
main.build_context()
  ├── create_embedding_provider(...)   → EmbeddingProvider (local/GigaChat)
  ├── create_vector_store(...)         → VectorStoreProtocol
  ├── Retriever(...)
  ├── AnswerCache(...) / RateLimiter(...) / RateLimiter(global)
  ├── create_llm_client(settings)      → LlmClient (GigaChat)
  ├── Database(...)
  ├── IndexingService(...)
  ├── ConversationService(...)
  ├── StatsService(...)
  └── BotContext(...)
```

---

## 5. Поток обработки вопроса

Путь одного вопроса от сообщения в Telegram до ответа:

```mermaid
sequenceDiagram
    autonumber
    participant U as Клиент (Telegram)
    participant H as handlers.handle_question
    participant RL as RateLimiter (Redis)
    participant CS as ConversationService
    participant CA as AnswerCache (Redis)
    participant R as Retriever
    participant VS as Векторное хранилище
    participant L as LLM-клиент
    participant DB as Database
    participant F as formatter
    participant AD as Админ

    U->>H: текстовое сообщение
    H->>RL: is_allowed(user_id)?
    alt per-user лимит превышен
        RL-->>H: нет
        H-->>U: «слишком много запросов»
    else разрешено / Redis недоступен
        H->>H: strip + проверка длины вопроса
        H->>RL: check_global()
        alt глобальный лимит превышен
            RL-->>H: нет
            H-->>U: «сервис перегружен»
        else разрешено
        H->>CS: process(user_id, question)
        CS->>CA: get(question)
        alt кэш-хит
            CA-->>CS: ответ
            CS-->>H: AnswerResult(from_cache)
        else кэш-промах
            CS->>R: retrieve(question)
            R->>VS: search(query, top_k)
            VS-->>R: чанки + distance
            R-->>CS: RetrievalResult(has_answer)
            alt has_answer (уверенно)
                CS->>L: generate(question, context)
                L-->>CS: ответ по базе
                CS->>CA: set(question, ответ)
            else база не помогла и fallback включён
                CS->>L: generate(question, "", GENERAL_SYSTEM_PROMPT)
                L-->>CS: свободный ответ + пометка
            else fallback выключен
                CS-->>CS: FALLBACK_MESSAGE (оператор)
            end
            CS->>DB: log_query(...)
        end
        CS-->>H: AnswerResult
        H->>F: format_answer(...)
        F-->>H: HTML + клавиатура источников
        H-->>U: ответ (parse_mode=HTML)
        opt fallback
            H->>AD: уведомление «вопрос без ответа»
        end
        end
    end
```

Режимы ответа задаются константами в `concierge_bot/services/conversation.py`:

| `answer_source` | Когда | Кэшируется |
| --- | --- | --- |
| `kb` | уверенное совпадение с базой | да |
| `kb_weak` | частичное совпадение (ответ LLM + оговорка) | нет |
| `llm` | база ничего не дала (свободный ответ) | нет |
| `operator` | fallback выключен или LLM упала | нет |
| `cache` | ответ из кэша | — |

Подробный разбор логики — в [ADR-0007](adr/0007-fallback-to-llm.md) и
[ADR-0008](adr/0008-single-pass-markdown-to-html.md).

---

## 6. Поток индексации знаний

Как документ попадает в базу знаний (CLI, команда `/index` или отправка файла):

```mermaid
sequenceDiagram
    autonumber
    participant SRC as Источник (файл/URL)
    participant LD as get_loader()
    participant CH as chunk_document()
    participant EMB as EmbeddingProvider
    participant VS as Векторное хранилище
    participant DB as Database

    SRC->>LD: load(source)
    LD-->>SRC: Document(content, metadata)
    LD->>CH: chunk_document(document)
    CH-->>VS: список Chunk[]
    Note over VS: delete_by_source(source) — заменяем старые чанки
    VS->>EMB: embed(texts)
    EMB-->>VS: векторы
    VS->>VS: upsert(ids, texts, embeddings, metadatas)
    VS-->>DB: upsert_document(source, doc_type, chunks)
```

**Инкрементальность.** При повторной индексации того же источника его прежние
чанки удаляются (`delete_by_source`) и заменяются новыми. Остальная база не
переиндексируется. ID чанка — `"{source}:{chunk_index}"`.

---

## 7. Данные: что и где хранится

| Данные | Где | Формат | Чистится `reset` |
| --- | --- | --- | --- |
| Векторы (local) | `data/local_vectors.json` | JSON | да |
| Векторы (ChromaDB) | `data/chroma/` | каталог Chroma | да |
| История запросов | БД, таблица `query_log` | SQL | да |
| Метаданные документов | БД, таблица `document_meta` | SQL | да |
| Аудит админ-действий | БД, таблица `audit_log` | SQL | да |
| Кэш ответов | Redis (`answer:*`) | строки | да (`--keep-cache` — нет) |
| Загруженные файлы | `data/uploads/` | файлы | нет |

### Схема БД

```mermaid
erDiagram
    QUERY_LOG {
        int id PK
        string user_id
        text question
        text answer
        bool fallback
        bool from_cache
        text sources
        datetime created_at
    }
    DOCUMENT_META {
        int id PK
        string source UK
        string doc_type
        int chunks
        datetime added_at
    }
    AUDIT_LOG {
        int id PK
        bigint admin_id
        string action
        text details
        string result
        datetime created_at
    }
```

- `query_log` — каждая обработанная реплика (для анализа доли fallback);
  старые записи удаляются командой `purge` (PII retention).
- `document_meta` — какие источники проиндексированы и сколько в них чанков.
- `audit_log` — действия администратора (`clearcache`, `reset`, `index`,
  `reindex`, `upload`) с результатом `ok`/`error`.

Модели — `concierge_bot/storage/models.py`, репозиторий —
`concierge_bot/storage/repository.py`, миграции — `alembic/versions/`.

---

## 8. Защита от галлюцинаций

Механизм состоит из четырёх уровней:

1. **Порог similarity** (`RAG_SIMILARITY_THRESHOLD`, по умолчанию 0.7).
   Если лучший найденный чанк менее похож — считается, что ответа в базе нет.
   Реализация — `concierge_bot/rag/retriever.py`.
2. **Строгий system prompt.** Модели передаётся инструкция отвечать ТОЛЬКО по
   контексту; иначе сказать «не нашёл». Текст — `concierge_bot/rag/prompt.py`.
3. **Ограничение контекста.** В LLM попадают только чанки, прошедшие порог,
   а не вся база знаний.
4. **Разделение режимов.** Свободный ответ ИИ помечается строкой «в базе знаний
   нет информации», чтобы пользователь понимал источник ответа.

Порог можно настраивать; рекомендации — в
[пользовательской инструкции](03-user-guide.md#4-как-бот-отвечает-когда-в-базе-нет-ответа).

---

## 9. Надёжность и деградация

Система спроектирована так, чтобы **частичный сбой не останавливал обслуживание**:

| Зависимость | При сбое | Механизм |
| --- | --- | --- |
| **LLM (GigaChat)** | Ответ-заглушка «передаю оператору», админ получает уведомление | Circuit breaker (`gigachat-llm`) + retry + обработка в `ConversationService` |
| **Эмбеддинги (локально, fastembed)** | `retrieve()` бросает `EmbeddingError` → fallback оператору | try/except в `ConversationService` |
| **Redis** | Кэш и rate limit отключаются (fail-open) | «Предохранитель» `_RedisGate` в `services/cache.py` |
| **БД** | История не пишется, остальное работает | try/except в `storage/repository.py` |
| **Векторное хранилище** | Ответить не получится → fallback | try/except + fallback в `ConversationService` |
| **Telegram API (разметка)** | Ответ отправляется без `parse_mode` | fallback в `bot/handlers.py` |

### Circuit breaker (LLM)

Конечный автомат в `concierge_bot/llm/base.py`:

```
closed  ──(N ошибок подряд)──►  open
  ▲                              │
  │                        (recovery_timeout)
  │                              ▼
  └────(успешный тест)──── half-open
```

Пока цепь `open`, вызовы LLM блокируются мгновенно (`CircuitOpenError`) —
это экономит время ожидания таймаута. Подробно — в
[ADR-0004](adr/0004-circuit-breaker-for-llm.md).

### Health endpoints и метрики

FastAPI-сервер (`concierge_bot/health/server.py`) запускается в одном event loop
с long polling на порту 8080:

- `GET /healthz` — `200 {"status":"ok"}`: процесс жив.
- `GET /readyz` — `200`/`503`: проверяет database, redis, gigachat.
- `GET /metrics` — Prometheus text format.

Метрики — `concierge_bot/app/metrics.py` (`concierge_questions_total`,
`concierge_question_latency_seconds`, `concierge_cache_hits_total`,
`concierge_llm_errors_total`, `concierge_llm_retries_total` и др.).
Каждый запрос получает `correlation_id`, который попадает в structured-логи.

---

## 10. Конфигурация

Все настройки — в `concierge_bot/app/config.py` (класс `Settings`, библиотека
`pydantic-settings`). Значения читаются из `.env`. Секреты хранятся в
`SecretStr` — не попадают в логи и `repr`.

**Fail-fast:** при старте проверяется, что `GIGACHAT_CREDENTIALS` — это
корректный `base64(client_id:client_secret)`. Иначе процесс завершится с
понятной ошибкой ещё до подключения к Telegram.

Группы настроек: Telegram, GigaChat, circuit breaker, векторное хранилище,
RAG, БД, Redis, логирование, rate limiting, лимиты загрузки и PII retention.
Полная таблица — в [API-документе](02-api.md#3-переменные-окружения).

---

## 11. Точки расширения

Проект использует Protocol-интерфейсы и фабрики, поэтому зависимости заменяются
без правок ядра:

| Что расширяем | Интерфейс | Где выбрать | Как добавить |
| --- | --- | --- | --- |
| LLM | `LlmClient` (`llm/base.py`) | `llm/factory.py` | новый класс + ветка в фабрике (сейчас единственная реализация — `GigaChatClient`) |
| Эмбеддинги | `EmbeddingProvider` (`rag/embeddings.py`) | `create_embedding_provider()` | новый класс, реализующий Protocol (сейчас — `LocalEmbeddingProvider` / `GigaChatEmbeddingProvider`) |
| Векторное хранилище | `VectorStoreProtocol` (`rag/store_protocol.py`) | `rag/store_factory.py` | новый бэкенд + ветка |
| Загрузчики документов | `DocumentLoader` (`rag/loaders.py`) | `get_loader` | новый загрузчик по расширению |

Пошаговые примеры — в [руководстве разработчика](04-development.md#9-как-расширять-проект).

---

## 12. Карта кода

```
concierge_bot/concierge_bot/
├── main.py                 # CLI: run / index / reset / purge, сборка контекста
├── app/
│   ├── config.py           # Settings (pydantic-settings), fail-fast
│   ├── correlation.py      # correlation_id (contextvars)
│   ├── exceptions.py       # доменные исключения
│   ├── logging_setup.py    # JSON-логи в stdout
│   └── metrics.py          # Prometheus-метрики
├── health/
│   └── server.py           # FastAPI: /healthz, /readyz, /metrics
├── bot/
│   ├── main.py             # сборка Dispatcher + long polling + health server
│   ├── handlers.py         # пользовательские обработчики
│   ├── admin.py            # админ-команды + audit_log
│   ├── filters.py          # IsAdmin
│   ├── formatter.py        # Markdown → HTML, клавиатура источников
│   ├── validation.py       # валидация загружаемых файлов
│   └── context.py          # BotContext (DI)
├── llm/
│   ├── base.py             # Protocol LlmClient + CircuitBreaker
│   ├── factory.py          # создание GigaChatClient
│   ├── gigachat_auth.py    # OAuth2-токен GigaChat
│   └── gigachat_client.py  # chat completions + retry + circuit breaker
├── rag/
│   ├── loaders.py          # txt / md / pdf / url
│   ├── chunking.py         # чанкинг с перекрытием
│   ├── embeddings.py       # LocalEmbeddingProvider / GigaChatEmbeddingProvider + фабрика
│   ├── store_protocol.py   # интерфейс векторного хранилища
│   ├── vector_store.py     # ChromaDB
│   ├── local_store.py      # локальный JSON-бэкенд
│   ├── store_factory.py    # выбор бэкенда
│   ├── retriever.py        # top-k + порог
│   ├── prompt.py           # системные промпты
│   └── indexing.py         # load → chunk → embed → upsert
├── services/
│   ├── conversation.py     # RAG-пайплайн + fallback + кэш
│   ├── cache.py            # Redis-кэш, rate limiter
│   └── stats.py            # метрики, reset
└── storage/
    ├── models.py           # SQLAlchemy-модели
    └── repository.py       # async-репозиторий
```

Тесты зеркалят структуру пакета: `tests/` содержит `app/`, `bot/`, `llm/`,
`rag/`, `services/`, `storage/`.

---

## ADR

- [ADR-0001: RAG вместо fine-tuning](adr/0001-rag-instead-of-finetuning.md)
- [ADR-0002: Абстракция векторного хранилища](adr/0002-vector-store-abstraction.md)
- [ADR-0003: Гибрид — GigaChat LLM, локальные embeddings](adr/0003-hybrid-llm-cloud-embeddings-local.md)
- [ADR-0004: Circuit breaker для LLM](adr/0004-circuit-breaker-for-llm.md)
- [ADR-0005: Redis fail-open с circuit](adr/0005-redis-fail-open-with-circuit.md)
- [ADR-0006: Telegram long polling](adr/0006-telegram-long-polling.md)
- [ADR-0007: Fallback на свободный ответ LLM](adr/0007-fallback-to-llm.md)
- [ADR-0008: Single-pass Markdown → HTML](adr/0008-single-pass-markdown-to-html.md)
- [ADR-0009: PDF и зависимость cryptography](adr/0009-pdf-cryptography-dependency.md)
