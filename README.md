# AI-ассистент поддержки (concierge_bot)

Telegram-бот поддержки клиентов на базе **RAG** (Retrieval-Augmented Generation):
отвечает на вопросы по загруженной базе знаний (текст, PDF, URL), не выдумывает
факты и передаёт вопрос оператору, если ответа в базе нет.

Проект самодостаточен: весь код, тесты, миграции и инструменты качества
(ruff / mypy / pytest / CI) находятся внутри этого каталога.

> **Как пользоваться ботом и наполнять базу знаний** — см.
> [USER_GUIDE.md](USER_GUIDE.md) (инструкция для пользователей и операторов).

> **Полная документация проекта** — в каталоге [`docs/`](docs/README.md):
> обзорная архитектура, API и интерфейсы, пользовательская инструкция,
> руководство разработчика, эксплуатация и деплой, диагностика и ADR
> (обоснование архитектурных решений).

## Возможности

- Ответы только на основе базы знаний (защита от галлюцинаций).
- Если в базе знаний нет ответа — свободный ответ ИИ с пометкой
  (режим `RAG_FALLBACK_TO_LLM`, по умолчанию включён; можно вернуть
  прежнее поведение «передаю оператору»).
- Загрузка источников: `.txt`, `.md`, `.pdf`, веб-страницы по URL.
- Инкрементальное обновление индекса (без полной переиндексации).
- Переключение LLM между **OpenAI** и локальной **Ollama** через `.env`.
- Эмбеддинги: **GigaChat** (облако) или **fastembed** (локально).
- Векторная БД: **ChromaDB** (встроенная или по HTTP).
- Кэширование ответов и rate limiting через **Redis**.
- История запросов и метрики в **PostgreSQL** (или SQLite для разработки).
- Админ-панель внутри бота: статистика, загрузка документов, очистка кэша.

## Архитектура

```text
concierge_bot/                 # корень проекта
├── concierge_bot/             # Python-пакет
│   ├── main.py              # точка входа: CLI run/index
│   ├── app/
│   │   ├── config.py        # pydantic-settings, fail-fast валидация env
│   │   ├── exceptions.py    # доменные исключения
│   │   └── logging_setup.py # JSON-логи в stdout
│   ├── llm/
│   │   ├── base.py          # Protocol LlmClient + circuit breaker
│   │   ├── factory.py       # выбор OpenAI / Ollama
│   │   ├── openai_client.py # httpx.AsyncClient + AsyncRetrying
│   │   └── ollama_client.py # локальная модель
│   ├── rag/
│   │   ├── loaders.py       # текст / PDF / URL
│   │   ├── chunking.py      # чанкинг с перекрытием
│   │   ├── embeddings.py    # GigaChat / fastembed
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
│   │   ├── models.py        # SQLAlchemy-модели (query_log, document_meta)
│   │   └── repository.py    # async-репозиторий
│   └── bot/
│       ├── main.py          # сборка Dispatcher + polling
│       ├── handlers.py      # пользовательские обработчики
│       ├── admin.py         # админ-панель
│       ├── filters.py       # IsAdmin
│       └── context.py       # DI-контейнер
├── tests/                   # pytest (96 тестов)
├── alembic/                 # миграции схемы БД
├── alembic.ini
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
    H --> RL{rate limit?}
    RL -->|нет| Conv[ConversationService]
    Conv --> Cache{Redis cache?}
    Cache -->|hit| Ans[Ответ]
    Cache -->|miss| Ret[Retriever]
    Ret -->|similarity < threshold| FB[Fallback: оператор]
    Ret -->|ok| LLM[LLM generate]
    LLM --> Ans
    Ans --> TG
    FB --> Admin[Уведомление оператору]
```

## Быстрый старт (Docker)

Из корня проекта (`concierge_bot/`):

```bash
cp .env.example .env
# заполните TELEGRAM_TOKEN, TELEGRAM_ADMIN_ID и ключи LLM/эмбеддингов
docker compose up --build
```

Поднимаются сервисы: `bot`, `redis`, `postgres`, `chroma`.
Бот запустится в режиме long polling.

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

## Как переключить LLM на локальную модель

Установите [Ollama](https://ollama.com) и загрузите модель:

```bash
ollama pull llama3.1
```

В `.env`:

```dotenv
LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1
```

Для полностью локального режима без облачных эмбеддингов:

```dotenv
EMBEDDING_PROVIDER=local
LOCAL_EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
```

Перезапустите бота — фабрика `llm/factory.py` соберёт нужный клиент.

## Как защищены ключи

- Все секреты задаются **только через `.env`** и читаются через `pydantic-settings`;
  в коде ключей нет.
- В `config.py` секреты хранятся в `SecretStr` — не попадают в логи и `repr`.
- `.env` исключён из Git (`.gitignore`) и из Docker-контекста (`.dockerignore`).
  В репозитории есть только `.env.example` без реальных значений.
- В CI (`.github/workflows/ci.yml`) ключи не хранятся в файлах — секреты
  передаются через **GitHub Actions Secrets** (`${{ secrets.* }}`).
- Fail-fast валидация: при `LLM_PROVIDER=openai` без `OPENAI_API_KEY` процесс
  падает на старте с понятной ошибкой.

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
python -m pytest --cov=concierge_bot --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Тесты не обращаются к внешним сервисам: LLM, БД, Redis, ChromaDB и эмбеддинги
замоканы (включая проверку чанкинга, порога similarity и fallback).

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
| `LLM_PROVIDER` | `openai` | `openai` или `ollama` |
| `OPENAI_API_KEY` | — | Ключ OpenAI |
| `OPENAI_MODEL` | `gpt-4o-mini` | Модель OpenAI |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Адрес Ollama |
| `OLLAMA_MODEL` | `llama3.1` | Локальная модель |
| `EMBEDDING_PROVIDER` | `gigachat` | `gigachat` или `local` |
| `GIGACHAT_API_KEY` | — | Ключ GigaChat |
| `VECTOR_BACKEND` | `local` | Бэкенд: `local` или `chroma` |
| `VECTOR_STORE_PATH` | `./data/local_vectors.json` | Путь локального бэкенда |
| `CHROMA_PATH` | `./data/chroma` | Путь встроенной ChromaDB |
| `CHROMA_HOST` | — | Если задан — ChromaDB по HTTP |
| `RAG_TOP_K` | `5` | Число чанков для поиска |
| `RAG_SIMILARITY_THRESHOLD` | `0.7` | Порог отсечения |
| `RAG_CHUNK_SIZE` | `500` | Размер чанка (символы) |
| `RAG_CHUNK_OVERLAP` | `50` | Перекрытие чанков |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/concierge_bot.db` | БД истории |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis |
| `ANSWER_CACHE_TTL` | `3600` | TTL кэша ответов, сек |
| `RATE_LIMIT_REQUESTS` | `10` | Лимит запросов на окно |
| `RATE_LIMIT_WINDOW` | `60` | Окно rate limit, сек |
| `LOG_LEVEL` | `INFO` | Уровень логирования |
| `LOG_JSON` | `true` | JSON-логи |

## Лицензия

MIT (см. `LICENSE`).
