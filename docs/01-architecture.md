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
- **Переключаемые зависимости.** LLM (OpenAI/Ollama), эмбеддинги
  (GigaChat/локальные), векторное хранилище (ChromaDB/локальное) — через `.env`.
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

    Bot -->|генерация| LLM[(LLM: OpenAI / Ollama)]
    Bot -->|эмбеддинги| EMB[(Embeddings: GigaChat / local)]
    Bot -->|векторы| VDB[(Векторное хранилище)]
    Bot -->|кэш, лимиты| Redis[(Redis)]
    Bot -->|история, метаданные| DB[(PostgreSQL / SQLite)]
    Bot -->|загрузка| SRC[(Файлы / веб-страницы)]
```

- **Клиент** — задаёт вопросы обычными сообщениями.
- **Оператор/администратор** — наполняет базу знаний и смотрит статистику.
- Внешние зависимости: LLM, эмбеддинги, векторное хранилище, Redis, БД.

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
        OA[openai_client.py]
        OL[ollama_client.py]
    end

    subgraph Storage["storage/ — данные"]
        MOD[models.py]
        REP[repository.py Database]
    end

    subgraph App["app/ — инфраструктура"]
        CFG[config.py Settings]
        EXC[exceptions.py]
        LOG[logging_setup.py]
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
    OA --> FB
    OL --> FB
    FA --> OA
    FA --> OL
    STATS --> VS
    STATS --> REP
    STATS --> CACHE
    C --> CONV
    C --> IDX
    C --> STATS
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
| **llm** | Клиенты генерации (OpenAI/Ollama) + circuit breaker | `concierge_bot/llm/` |
| **services** | Пайплайн ответа, кэш/лимиты, метрики | `concierge_bot/services/` |
| **bot** | Обработчики aiogram, форматирование, DI-контейнер | `concierge_bot/bot/` |

### Внедрение зависимостей

Все зависимости собираются **в одном месте** — `build_context()` в
`concierge_bot/main.py` — и складываются в dataclass `BotContext`
(`concierge_bot/bot/context.py`). Обработчики получают его как аргумент `ctx`.
Это упрощает тестирование: в тестах `ctx` подменяется моком.

```
main.build_context()
  ├── create_embedding_provider(...)   → EmbeddingProvider
  ├── create_vector_store(...)         → VectorStoreProtocol
  ├── Retriever(...)
  ├── AnswerCache(...) / RateLimiter(...)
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
    alt лимит превышен
        RL-->>H: нет
        H-->>U: «слишком много запросов»
    else разрешено / Redis недоступен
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
```

- `query_log` — каждая обработанная реплика (для анализа доли fallback).
- `document_meta` — какие источники проиндексированы и сколько в них чанков.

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
| **LLM** | Ответ-заглушка «передаю оператору», админ получает уведомление | Circuit breaker (`llm/base.py`) + обработка в `ConversationService` |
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

---

## 10. Конфигурация

Все настройки — в `concierge_bot/app/config.py` (класс `Settings`, библиотека
`pydantic-settings`). Значения читаются из `.env`. Секреты хранятся в
`SecretStr` — не попадают в логи и `repr`.

**Fail-fast:** при старте проверяется, что для выбранных провайдеров заданы
ключи. Например, `LLM_PROVIDER=openai` без `OPENAI_API_KEY` завершит процесс с
понятной ошибкой ещё до подключения к Telegram.

Группы настроек: Telegram, LLM, эмбеддинги, векторное хранилище, RAG,
БД, Redis, логирование, rate limiting. Полная таблица — в
[API-документе](02-api.md#3-переменные-окружения).

---

## 11. Точки расширения

Проект использует Protocol-интерфейсы и фабрики, поэтому зависимости заменяются
без правок ядра:

| Что расширяем | Интерфейс | Где выбрать | Как добавить |
| --- | --- | --- | --- |
| LLM | `LlmClient` (`llm/base.py`) | `llm/factory.py` | новый класс + ветка в фабрике |
| Эмбеддинги | `EmbeddingProvider` (`rag/embeddings.py`) | `create_embedding_provider` | новый провайдер + ветка |
| Векторное хранилище | `VectorStoreProtocol` (`rag/store_protocol.py`) | `rag/store_factory.py` | новый бэкенд + ветка |
| Загрузчики документов | `DocumentLoader` (`rag/loaders.py`) | `get_loader` | новый загрузчик по расширению |

Пошаговые примеры — в [руководстве разработчика](04-development.md#9-как-расширять-проект).

---

## 12. Карта кода

```
concierge_bot/concierge_bot/
├── main.py                 # CLI: run / index / reset, сборка контекста
├── app/
│   ├── config.py           # Settings (pydantic-settings), fail-fast
│   ├── exceptions.py       # доменные исключения
│   └── logging_setup.py    # JSON-логи в stdout
├── bot/
│   ├── main.py             # сборка Dispatcher + long polling
│   ├── handlers.py         # пользовательские обработчики
│   ├── admin.py            # админ-команды
│   ├── filters.py          # IsAdmin
│   ├── formatter.py        # Markdown → HTML, клавиатура источников
│   └── context.py          # BotContext (DI)
├── llm/
│   ├── base.py             # Protocol LlmClient + CircuitBreaker
│   ├── factory.py          # выбор OpenAI / Ollama
│   ├── openai_client.py
│   └── ollama_client.py
├── rag/
│   ├── loaders.py          # txt / md / pdf / url
│   ├── chunking.py         # чанкинг с перекрытием
│   ├── embeddings.py       # GigaChat / local (fastembed)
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

Тесты зеркалят структуру пакета: `tests/` содержит `bot/`, `llm/`, `rag/`,
`services/`, `storage/`.
