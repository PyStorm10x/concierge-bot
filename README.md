# Concierge Bot — AI-ассистент поддержки (RAG)

**Версия:** v1.0.0

**Concierge Bot** — Telegram-бот поддержки клиентов на базе **RAG**
(Retrieval-Augmented Generation): отвечает на вопросы по загруженной базе
знаний (текст, PDF, URL), не выдумывает факты и передаёт вопрос оператору,
если ответа в базе нет.

Проект самодостаточен: весь код, тесты, миграции и инструменты качества
(ruff / mypy / pytest / CI) находятся внутри этого каталога.

[![CI/CD](https://github.com/PyStorm10x/concierge-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/PyStorm10x/concierge-bot/actions/workflows/ci.yml)

## 🚀 Попробовать за 1 минуту

1. Откройте бота в Telegram: **[@pysupport_bot](https://t.me/pysupport_bot)**.
2. Нажмите **/start**.
3. Задайте вопрос из базы знаний — бот ответит по документам, без выдумок.
4. Если ответа в базе нет — вопрос автоматически уйдёт оператору.
5. Демо-база уже наполнена: в неё загружены правила дорожного движения.
   Спросите, например: «Разрешён ли обгон через сплошную?» — получите
   ответ по документу. Затем спросите что-то вне ПДД (например,
   «сколько лет pitcher'у в бейсболе») — вопрос уйдёт оператору.

Никаких настроек, установки и токенов на вашей стороне не требуется —
всё уже работает на сервере.

![Иконка бота](docs/img/logo.png)

> **Как пользоваться ботом и наполнять базу знаний** — см.
> [USER_GUIDE.md](USER_GUIDE.md) (инструкция для пользователей и операторов).

> **Полная документация проекта** — в каталоге [`docs/`](docs/README.md):
> обзорная архитектура, API и интерфейсы, пользовательская инструкция,
> руководство разработчика, эксплуатация и деплой, диагностика и ADR
> (обоснование архитектурных решений — [`docs/adr/`](docs/adr/README.md)).
> Типовые инциденты — [docs/07-runbook.md](docs/07-runbook.md),
> цели надёжности — [docs/SLOs.md](docs/SLOs.md).

**LLM — GigaChat (облако); embeddings — локально (fastembed).**

## Возможности

- RAG по загруженной документации (`.txt`, `.md`, `.pdf`, веб-страницы по URL),
  защита от галлюцинаций через порог similarity и строгий system prompt.
- Четыре уровня ответа: `kb` → `kb_weak` → `llm` → `operator` (передача
  вопроса оператору, если в базе нет уверенного ответа).
- Инкрементальное обновление индекса (без полной переиндексации).
- Кэширование ответов и rate limiting через **Redis** (per-user и глобальный
  лимит, fail-open при недоступности Redis).
- Circuit breaker для GigaChat LLM; локальные embeddings без зависимости
  от внешнего API.
- Векторная БД: **ChromaDB** (по HTTP или встроенная) либо локальный JSON-бэкенд.
- История запросов, метаданные документов и `audit_log` в **PostgreSQL**
  (или SQLite для разработки).
- Админ-панель внутри бота: статистика, загрузка документов, очистка кэша,
  переиндексация; аудит действий администратора.
- HTTP-эндпоинты `/healthz`, `/readyz`, `/metrics` (Prometheus) на порту 8080.
- Structured JSON-логи с `correlation_id` и метриками запросов.
- PII retention: CLI-команда `purge` удаляет старые записи `query_log`.

## Скриншоты

| Диалог с ботом | Загрузка документа | Админ-панель |
|-------|--------|----------|
| ![Диалог](docs/img/chat.png) | ![Загрузка](docs/img/upload.png) | ![Админ-панель](docs/img/admin.png) |

## Команды

| Команда | Кто | Что делает |
|---|---|---|
| `/start` | все | Приветствие и краткая справка |
| `/help` | все | Как задавать вопросы и что умеет бот |
| *(файл)* | админ | Отправьте `.txt` / `.md` / `.pdf` — бот проиндексирует документ |
| `/index <url\|путь>` | админ | Проиндексировать веб-страницу или файл |
| `/documents` | админ | Список проиндексированных документов |
| `/reindex` | админ | Переиндексация всех документов из БД |
| `/stats` | админ | Статистика запросов к базе данных |
| `/reset` | админ | Полная очистка базы знаний, истории и кэша |
| `/clearcache` | админ | Очистка только кэша ответов |

## Краткая шпаргалка

- Клиент: `/start`, `/help`, затем просто пишет вопрос.
- Админ: `/index`, файл в чат, `/documents`, `/reindex`, `/stats`, `/reset`,
  `/clearcache`.

## Архитектура

```text
concierge_bot/                 # корень проекта
├── concierge_bot/             # Python-пакет
│   ├── main.py              # точка входа: CLI run / index / reset / purge
│   ├── app/
│   │   ├── config.py        # pydantic-settings, fail-fast валидация env
│   │   ├── correlation.py   # correlation_id (contextvars)
│   │   ├── exceptions.py    # доменные исключения
│   │   ├── logging_setup.py # JSON-логи в stdout
│   │   └── metrics.py       # Prometheus-метрики
│   ├── health/
│   │   └── server.py        # FastAPI: /healthz, /readyz, /metrics
│   ├── llm/
│   │   ├── base.py          # Protocol LlmClient + CircuitBreaker
│   │   ├── factory.py       # создание GigaChatClient
│   │   ├── gigachat_auth.py # OAuth2-токен GigaChat
│   │   └── gigachat_client.py # chat completions + retry + circuit breaker
│   ├── rag/
│   │   ├── loaders.py       # текст / PDF / URL
│   │   ├── chunking.py      # чанкинг с перекрытием
│   │   ├── embeddings.py    # LocalEmbeddingProvider (fastembed; e5:
│   │   │                    #   embed=passage:, embed_query=query:) +
│   │   │                    #   GigaChatEmbeddingProvider + фабрика
│   │   ├── store_protocol.py # интерфейс векторного хранилища
│   │   ├── vector_store.py  # ChromaDB (async-обёртка)
│   │   ├── local_store.py   # локальный бэкенд (без нативных сборок)
│   │   ├── store_factory.py # выбор бэкенда (VECTOR_BACKEND)
│   │   ├── retriever.py     # top-k + порог similarity
│   │   ├── prompt.py        # system prompt, защита от галлюцинаций
│   │   └── indexing.py      # load → chunk → embed → upsert
│   ├── services/
│   │   ├── conversation.py  # RAG-пайплайн + fallback + кэш
│   │   ├── cache.py         # Redis-кэш и rate limiter
│   │   └── stats.py         # метрики для админ-панели
│   ├── storage/
│   │   ├── models.py        # SQLAlchemy-модели (query_log, document_meta, audit_log)
│   │   └── repository.py    # async-репозиторий
│   └── bot/
│       ├── main.py          # сборка Dispatcher + polling + health server
│       ├── handlers.py      # пользовательские обработчики
│       ├── admin.py         # админ-панель
│       ├── filters.py       # IsAdmin
│       ├── validation.py    # валидация загружаемых файлов
│       └── context.py       # DI-контейнер
├── tests/                   # pytest (172 теста)
├── alembic/                 # миграции схемы БД
├── alembic.ini
├── deploy/prometheus/       # alerts.yml
├── docs/                    # документация и ADR
├── pyproject.toml           # зависимости + ruff/mypy/pytest
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .github/workflows/ci.yml
└── README.md
```

Поток обработки вопроса:

```mermaid
flowchart LR
    TG[Telegram] --> H[handlers.handle_question]
    H --> RL{per-user rate limit?}
    RL -->|превышен| TG
    RL -->|ok| GL{global rate limit?}
    GL -->|превышен| TG
    GL -->|ok| Conv[ConversationService]
    Conv --> Cache{Redis cache?}
    Cache -->|hit| Ans[Ответ]
    Cache -->|miss| Ret[Retriever]
    Ret -->|низкий similarity| FB[Fallback: оператор]
    Ret -->|ok| LLM[GigaChat generate]
    LLM --> Ans
    Ans --> TG
    FB --> Admin[Уведомление оператору]
```

Подробная архитектура — [docs/01-architecture.md](docs/01-architecture.md).

## Быстрый старт (Docker)

Из корня проекта (`concierge_bot/`):

```bash
cp .env.example .env
# заполнить: TELEGRAM_TOKEN, TELEGRAM_ADMIN_ID, GIGACHAT_CREDENTIALS
docker compose up --build -d
```

Поднимаются сервисы: `bot`, `redis`, `postgres`, `chroma`.
Бот запустится в режиме long polling, HTTP-эндпоинты — на порту 8080.
`GIGACHAT_CREDENTIALS` — это `base64(client_id:client_secret)`:
`echo -n "id:secret" | base64`.

## Локальный запуск без Docker

Требуется Python 3.11+. Все команды выполняются из корня проекта (`concierge_bot/`).

```bash
python -m venv .venv
source .venv/Scripts/activate          # Windows
# source .venv/bin/activate            # Linux/macOS
python -m pip install -e ".[dev]"
cp .env.example .env
python -m concierge_bot.main run
```

Для разработки без внешних сервисов подойдут значения по умолчанию:
SQLite (`DATABASE_URL`) и локальное векторное хранилище
(`VECTOR_BACKEND=local`, файл `VECTOR_STORE_PATH`) — без нативных сборок.

Чтобы использовать ChromaDB локально, установите extra и задайте бэкенд:

```bash
python -m pip install -e ".[dev,chroma]"
# в .env: VECTOR_BACKEND=chroma
```

На Windows для ChromaDB нужны MSVC C++ Build Tools (иначе `chroma-hnswlib`
не собирается). Проще запускать Chroma в Docker (`docker compose up`).

## Как обновлять базу знаний

Индексация источников из CLI:

```bash
python -m concierge_bot.main index ./docs/faq.txt https://example.com/help
```

Из Telegram (только администратор):

- `/index <url|путь>` — проиндексировать источник;
- отправить боту файл `.txt` / `.md` / `.pdf` — он будет проиндексирован;
- `/documents` — список проиндексированных документов;
- `/reindex` — переиндексация всех документов из БД.

Инкрементальность: при повторной индексации источника его прежние чанки
удаляются и заменяются новыми (`delete_by_source` + `upsert`), остальная база
не переиндексируется.

## Как очистить базу данных

Полная очистка (векторное хранилище, история запросов, метаданные документов
и кэш ответов) из CLI:

```bash
# с интерактивным подтверждением
python -m concierge_bot.main reset

# без подтверждения
python -m concierge_bot.main reset --yes

# оставить кэш ответов
python -m concierge_bot.main reset --yes --keep-cache
```

Из Telegram (только администратор):

- `/reset` — полная очистка базы знаний, истории и кэша;
- `/clearcache` — очистка только кэша ответов.

Что именно удаляется:

| Хранилище | Путь / где | Чистится командой `reset` |
| --- | --- | --- |
| Векторная БД (local) | `data/local_vectors.json` | да |
| Векторная БД (ChromaDB) | `data/chroma/` | да |
| История запросов и документы (SQLite) | `data/concierge_bot.db` | да |
| Кэш ответов (Redis) | `REDIS_URL` | да (`--keep-cache` — нет) |
| Загруженные файлы | `data/uploads/` | нет (удалите вручную) |

Альтернатива без команд — «жёсткий» сброс: остановить бота и удалить каталог
данных, затем запустить снова (каталоги и таблицы создаются автоматически):

```bash
# остановите бота (Ctrl+C), затем:
rm -rf data/           # Linux/macOS
# rmdir /s /q data     # Windows cmd
python -m concierge_bot.main run
```

Чтобы очистить только историю запросов, не трогая базу знаний, удалите файл
SQLite `data/concierge_bot.db`.

## Как переключить модель

LLM переключается через `GIGACHAT_LLM_MODEL`, эмбеддинги — через
`EMBEDDING_MODEL` и `EMBEDDING_DIM` (локальная модель по умолчанию:
`intfloat/multilingual-e5-large`, 1024 dim).

```dotenv
GIGACHAT_LLM_MODEL=GigaChat           # или GigaChat-Pro / GigaChat-Max

EMBEDDING_PROVIDER=local
EMBEDDING_MODEL=intfloat/multilingual-e5-large
EMBEDDING_DIM=1024
```

После изменения — `docker compose up -d bot` (rolling restart). При смене
модели эмбеддингов размерности меняется — нужна переиндексация (`/reindex`).
Модель e5 требует префиксов (`passage: ` для документов, `query: ` для
запросов) — они добавляются автоматически, менять вручную не нужно. При
первом запуске модель скачивается один раз (~2.2 ГБ).

## Как защищены ключи

- Все секреты задаются **только через `.env`** и читаются через `pydantic-settings`;
  в коде ключей нет.
- В `config.py` секреты хранятся в `SecretStr` — не попадают в логи и `repr`.
- `.env` исключён из Git (`.gitignore`) и из Docker-контекста (`.dockerignore`).
  В репозитории есть только `.env.example` без реальных значений.
- В CI (`.github/workflows/ci.yml`) ключи не хранятся в файлах — секреты
  передаются через **GitHub Actions Secrets** (`${{ secrets.* }}`).
- Fail-fast валидация: `GIGACHAT_CREDENTIALS` должен быть
  `base64(client_id:secret)` — иначе процесс падает на старте с понятной
  ошибкой.

## Как решена проблема галлюцинаций

1. **Порог similarity.** Retriever возвращает `has_answer=False`, если
   максимальное косинусное сходство ниже `RAG_SIMILARITY_THRESHOLD` (по умолчанию
   0.7). В этом случае LLM не вызывается вообще.
2. **Строгий system prompt.** Модели передаётся инструкция отвечать ТОЛЬКО по
   контексту; при отсутствии ответа — вежливо сообщить «не нашёл» и передать
   вопрос оператору.
3. **Fallback.** Если порог не пройден или LLM вернула ошибку, пользователю
   уходит сообщение о передаче оператору, а администратор получает уведомление.
4. **Логирование.** Каждый запрос (вопрос, ответ, признак fallback, источники)
   пишется в БД (`query_log`) для анализа доли fallback.
5. **Ограничение контекста.** LLM получает только чанки, прошедшие порог, — не
   всю базу знаний.

## Тесты и качество

Все команды — из корня проекта (`concierge_bot/`):

```bash
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
pre-commit run --all-files
```

Тесты не обращаются к внешним сервисам: GigaChat, БД, Redis, ChromaDB и
эмбеддинги замоканы (включая проверку чанкинга, порога similarity, retry,
circuit breaker и fallback).

## Миграции БД (Alembic)

```bash
alembic upgrade head
alembic revision --autogenerate -m "msg"
```

При первом запуске бот также создаёт таблицы автоматически (`init_models`),
если миграции не применялись.

## Переменные окружения

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `TELEGRAM_TOKEN` | — | Токен бота от `@BotFather` |
| `TELEGRAM_ADMIN_ID` | — | Telegram ID администратора |
| `GIGACHAT_CREDENTIALS` | — | `base64(client_id:client_secret)` из ЛК GigaChat |
| `GIGACHAT_SCOPE` | `GIGACHAT_API_PERS` | Scope OAuth GigaChat |
| `GIGACHAT_AUTH_URL` | `https://ngw.devices.sberbank.ru:9443/api/v2/oauth` | OAuth URL |
| `GIGACHAT_API_URL` | `https://gigachat.devices.sberbank.ru/api/v1` | Базовый URL API |
| `GIGACHAT_LLM_MODEL` | `GigaChat` | Модель генерации |
| `GIGACHAT_EMBEDDING_MODEL` | `Embeddings` | Модель эмбеддингов GigaChat |
| `GIGACHAT_VERIFY_SSL` | `true` | Проверять TLS-сертификат |
| `GIGACHAT_TIMEOUT` | `60` | Таймаут запроса к GigaChat, сек |
| `EMBEDDING_PROVIDER` | `local` | Провайдер эмбеддингов: `local` или `gigachat` |
| `EMBEDDING_MODEL` | `intfloat/multilingual-e5-large` | Модель локальных эмбеддингов (fastembed) |
| `EMBEDDING_DIM` | `1024` | Размерность векторов (должна совпадать с моделью) |
| `CB_FAILURE_THRESHOLD` | `3` | Порог ошибок circuit breaker |
| `CB_RECOVERY_TIMEOUT` | `600` | Пауза перед half-open, сек |
| `VECTOR_BACKEND` | `local` | Бэкенд: `local` или `chroma` |
| `VECTOR_STORE_PATH` | `./data/local_vectors.json` | Путь локального бэкенда |
| `CHROMA_PATH` | `./data/chroma` | Путь встроенной ChromaDB |
| `CHROMA_HOST` | — | Если задан — ChromaDB по HTTP |
| `CHROMA_PORT` | `8000` | Порт ChromaDB по HTTP |
| `RAG_TOP_K` | `5` | Число чанков для поиска |
| `RAG_SIMILARITY_THRESHOLD` | `0.7` | Порог отсечения |
| `RAG_CHUNK_SIZE` | `500` | Размер чанка (символы) |
| `RAG_CHUNK_OVERLAP` | `50` | Перекрытие чанков |
| `RAG_FALLBACK_TO_LLM` | `true` | Свободный ответ LLM при промахе базы |
| `RAG_MIN_SCORE_FOR_LLM` | `0.45` | Нижний порог для использования контекста |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/concierge_bot.db` | БД истории |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis |
| `ANSWER_CACHE_TTL` | `3600` | TTL кэша ответов, сек |
| `RATE_LIMIT_REQUESTS` | `10` | Лимит запросов на окно (per-user) |
| `RATE_LIMIT_WINDOW` | `60` | Окно rate limit, сек |
| `GLOBAL_RATE_LIMIT_PER_MINUTE` | `120` | Глобальный лимит запросов/мин |
| `MAX_QUESTION_LENGTH` | `2000` | Максимальная длина вопроса |
| `MAX_UPLOAD_SIZE_MB` | `20` | Максимальный размер файла, МБ |
| `ALLOWED_EXTENSIONS` | `.txt,.md,.pdf` | Разрешённые расширения |
| `PII_RETENTION_DAYS` | `90` | Срок хранения истории запросов, дни |
| `LOG_LEVEL` | `INFO` | Уровень логирования |
| `LOG_JSON` | `true` | JSON-логи |

Полная таблица — в [docs/02-api.md](docs/02-api.md#3-переменные-окружения).

## Лицензия

MIT (см. [LICENSE](LICENSE)).
