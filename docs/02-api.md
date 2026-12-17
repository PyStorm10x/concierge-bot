# API и интерфейсы `concierge_bot`

> **Аудитория:** интеграторы, фронтендеры, тестировщики, разработчики.
> **Цель:** зафиксировать все контракты — команды, форматы данных, публичные
> классы и функции, переменные окружения и ошибки.

## Содержание
1. [CLI-интерфейс](#1-cli-интерфейс)
2. [Telegram-интерфейс](#2-telegram-интерфейс)
3. [Переменные окружения](#3-переменные-окружения)
4. [Форматы данных](#4-форматы-данных)
5. [Публичный API модулей](#5-публичный-api-модулей)
6. [Health endpoints](#health-endpoints)
7. [Исключения](#6-исключения)

---

## 1. CLI-интерфейс

Точка входа — `concierge_bot/main.py`, функция `main()`. Запуск:

```bash
python -m concierge_bot.main <команда> [аргументы]
```

Если команда не указана — выполняется `run`.

### `run` — запуск бота (long polling)

```bash
python -m concierge_bot.main run
```

- Собирает зависимости (`build_context`), инициализирует схему БД (`create_all`),
  запускает polling и HTTP-сервер health-эндпоинтов на порту 8080 в одном
  event loop.
- Останавливается по `Ctrl+C` (SIGINT) или SIGTERM (где поддерживается).
- Возвращает код `0` при корректном завершении.

### `index` — индексация источников

```bash
python -m concierge_bot.main index <source> [<source> ...]
```

| Аргумент | Описание |
| --- | --- |
| `sources` | Один или несколько источников: путь к файлу (`.txt`/`.md`/`.pdf`) или URL |

Примеры:

```bash
python -m concierge_bot.main index ./docs/faq.md
python -m concierge_bot.main index ./docs/price.pdf https://example.com/help
```

Поведение:
- для каждого источника: `load → chunk → embed → upsert`;
- при повторной индексации прежние чанки источника заменяются;
- пишет метаданные в БД (`document_meta`);
- выводит `✅ <source>: N чанков (replace=...)` или `❌ <source>: <ошибка>`;
- код возврата `1`, если хотя бы один источник не удалось проиндексировать.

### `reset` — очистка данных

```bash
python -m concierge_bot.main reset [-y|--yes] [--keep-cache]
```

| Флаг | Описание |
| --- | --- |
| `-y`, `--yes` | Не запрашивать интерактивное подтверждение |
| `--keep-cache` | Не очищать кэш ответов (Redis) |

Удаляет: векторные чанки, историю запросов, метаданные документов и (по
умолчанию) кэш. Печатает сводку. Код возврата `1`, если пользователь отменил.

### `purge` — удаление старой истории

```bash
python -m concierge_bot.main purge
```

Удаляет записи `query_log` старше `PII_RETENTION_DAYS` (по умолчанию 90).
Для cron: `0 3 * * * docker compose run --rm bot python -m concierge_bot.main purge`.
Печатает `✅ Удалено записей старше N дн.: M`, код возврата `0`.

### Таблица команд

| Команда | Назначение | Код возврата |
| --- | --- | --- |
| `run` | запустить бота | `0` |
| `index <sources...>` | проиндексировать | `0` / `1` при ошибке |
| `reset [-y] [--keep-cache]` | очистить данные | `0` / `1` при отмене |
| `purge` | удалить старые записи `query_log` | `0` |

---

## 2. Telegram-интерфейс

### Команды клиента (доступны всем)

| Команда | Ответ |
| --- | --- |
| `/start` | Приветствие и краткое описание |
| `/help` | Справка «просто напишите вопрос» |

Любое **текстовое сообщение** (не команда) обрабатывается как вопрос.
Ограничение: `RATE_LIMIT_REQUESTS` запросов за `RATE_LIMIT_WINDOW` секунд
(по умолчанию 10/60).

### Команды администратора (только `TELEGRAM_ADMIN_ID`)

Доступны только владельцу (`filters.IsAdmin`). Все команды роутера `admin`.

| Команда / действие | Что делает | Ответ |
| --- | --- | --- |
| `/admin` | Список админ-команд | текст справки |
| `/stats` | Статистика запросов и базы знаний | сводка (сессия + БД) |
| `/documents` | Список проиндексированных документов | `источник — N чанков (тип)` |
| `/index <url\|путь>` | Проиндексировать источник | `✅ Готово: N чанков (replace=...)` |
| (отправить файл `.txt/.md/.pdf`) | Скачать и проиндексировать | `✅ Файл проиндексирован: N чанков` |
| `/reindex` | Переиндексировать все документы из БД | `✅ ok=N, ошибок=M` |
| `/clearcache` | Очистить кэш ответов | `🧹 Кэш очищен. Удалено записей: N` |
| `/reset` | Полная очистка базы знаний, истории и кэша | сводка по удалённым записям |

### Уведомления оператору

При срабатывании fallback (нет уверенного ответа в базе) администратор получает
сообщение:

```
🔔 Вопрос без ответа в базе знаний
От: @username (id=123456)
Вопрос: <текст вопроса>
```

### Клавиатура источников

Для уверенных ответов по базе к сообщению прикрепляются кнопки-ссылки на
источники (до 8 кнопок, по 2 в строке). URL-источники — кнопки-ссылки,
файлы — кнопки с `callback_data=src:<filename>`.

---

## 3. Переменные окружения

Задаются в `.env` (см. `../.env.example`). Читаются классом `Settings`
(`concierge_bot/app/config.py`). Секреты — в `SecretStr`.

### Обязательные

| Переменная | Описание |
| --- | --- |
| `TELEGRAM_TOKEN` | токен бота от `@BotFather` |
| `TELEGRAM_ADMIN_ID` | числовой Telegram ID администратора |
| `GIGACHAT_CREDENTIALS` | `base64(client_id:client_secret)` из ЛК GigaChat |

### Полная таблица (со значениями по умолчанию)

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `GIGACHAT_CREDENTIALS` | — | `base64(client_id:client_secret)` |
| `GIGACHAT_SCOPE` | `GIGACHAT_API_PERS` | scope OAuth GigaChat |
| `GIGACHAT_AUTH_URL` | `https://ngw.devices.sberbank.ru:9443/api/v2/oauth` | OAuth URL |
| `GIGACHAT_API_URL` | `https://gigachat.devices.sberbank.ru/api/v1` | базовый URL API |
| `GIGACHAT_LLM_MODEL` | `GigaChat` | модель генерации |
| `GIGACHAT_EMBEDDING_MODEL` | `Embeddings` | модель эмбеддингов GigaChat (при `EMBEDDING_PROVIDER=gigachat`) |
| `EMBEDDING_PROVIDER` | `local` | провайдер эмбеддингов: `local` \| `gigachat` |
| `EMBEDDING_MODEL` | `intfloat/multilingual-e5-large` | модель локальных эмбеддингов (fastembed) |
| `EMBEDDING_DIM` | `1024` | размерность векторов (должна совпадать с моделью) |
| `GIGACHAT_VERIFY_SSL` | `true` | проверять TLS-сертификат |
| `GIGACHAT_TIMEOUT` | `60` | таймаут запроса, сек (1..300) |
| `CB_FAILURE_THRESHOLD` | `3` | ошибок подряд до размыкания цепи |
| `CB_RECOVERY_TIMEOUT` | `600` | сек до пробного запроса |
| `VECTOR_BACKEND` | `local` | `local` \| `chroma` |
| `VECTOR_STORE_PATH` | `./data/local_vectors.json` | путь локального бэкенда |
| `CHROMA_PATH` | `./data/chroma` | путь встроенной ChromaDB |
| `CHROMA_HOST` | — | если задан — ChromaDB по HTTP |
| `CHROMA_PORT` | `8000` | порт ChromaDB по HTTP |
| `UPLOAD_DIR` | `./data/uploads` | каталог загруженных файлов |
| `MAX_UPLOAD_SIZE_MB` | `20` | максимальный размер файла, МБ (1..200) |
| `ALLOWED_EXTENSIONS` | `.txt,.md,.pdf` | разрешённые расширения |
| `RAG_TOP_K` | `5` | число чанков для поиска (1..20) |
| `RAG_SIMILARITY_THRESHOLD` | `0.7` | порог уверенного совпадения (0..1) |
| `RAG_FALLBACK_TO_LLM` | `true` | свободный ответ LLM при отсутствии в базе |
| `RAG_MIN_SCORE_FOR_LLM` | `0.45` | нижний порог для передачи контекста |
| `RAG_CHUNK_SIZE` | `500` | размер чанка (символы, ≥100) |
| `RAG_CHUNK_OVERLAP` | `50` | перекрытие чанков (≥0) |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/concierge_bot.db` | строка подключения БД |
| `REDIS_URL` | `redis://localhost:6379/0` | строка подключения Redis |
| `ANSWER_CACHE_TTL` | `3600` | TTL кэша ответов, сек (60..86400) |
| `LOG_LEVEL` | `INFO` | уровень логирования |
| `LOG_JSON` | `true` | JSON-логи в stdout |
| `RATE_LIMIT_REQUESTS` | `10` | лимит запросов на окно (per-user) |
| `RATE_LIMIT_WINDOW` | `60` | окно rate limit, сек (≥10) |
| `GLOBAL_RATE_LIMIT_PER_MINUTE` | `120` | глобальный лимит запросов/мин |
| `MAX_QUESTION_LENGTH` | `2000` | максимальная длина вопроса (50..10000) |
| `PII_RETENTION_DAYS` | `90` | срок хранения `query_log`, дни (1..3650) |

> **Fail-fast.** Некорректное значение (например, `GIGACHAT_CREDENTIALS` не
> `base64(client_id:secret)` или отсутствующий обязательный ключ) приводит к
> завершению процесса на старте с сообщением в `stderr`.

---

## 4. Форматы данных

### `Document` (`rag/loaders.py`)

```python
@dataclass(frozen=True, slots=True)
class Document:
    content: str  # текст документа
    source: str  # путь к файлу или URL
    doc_type: str  # "text" | "pdf" | "url"
    metadata: dict[str, Any]  # напр. {"filename": ..., "pages": ...}
    chunk_id: int = 0
```

### `Chunk` (`rag/chunking.py`)

```python
@dataclass(frozen=True, slots=True)
class Chunk:
    text: str
    source: str
    doc_type: str
    chunk_index: int
    metadata: dict[str, Any]
```

### `IndexingResult` (`rag/indexing.py`)

```python
@dataclass(frozen=True, slots=True)
class IndexingResult:
    source: str
    doc_type: str
    chunks_indexed: int
    replaced: bool  # были ли удалены прежние чанки источника
```

### Результат поиска (`rag/retriever.py`)

```python
@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    text: str
    source: str
    distance: float  # 0 = идентично, 2 = максимально далеко (cosine)
    similarity: float  # 1 - distance/2  (0..1)
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    chunks: list[RetrievedChunk]
    has_answer: bool  # max(similarity) >= threshold
    # .context -> str     объединённые чанки для промпта
    # .sources -> list[str]  уникальные источники
```

### `AnswerResult` (`services/conversation.py`)

```python
@dataclass(frozen=True, slots=True)
class AnswerResult:
    answer: str
    has_context: bool  # ответ строился по контексту базы
    from_cache: bool
    fallback: bool  # ответ не из базы
    sources: list[str]
    answer_source: str  # kb | kb_weak | llm | operator | cache
```

### `FormattedAnswer` (`bot/formatter.py`)

```python
@dataclass(frozen=True, slots=True)
class FormattedAnswer:
    text: str  # HTML для Telegram
    keyboard: InlineKeyboardMarkup | None = None
    parse_mode: str = "HTML"
```

### Формат векторов и хранилища

Векторное хранилище реализует `VectorStoreProtocol`
(`rag/store_protocol.py`):

| Метод | Сигнатура | Возвращает |
| --- | --- | --- |
| `add_documents` | `(ids, texts, metadatas=None)` | `None` |
| `search` | `(query, top_k=5, where=None)` | `list[dict]` c `text`, `metadata`, `distance`, `id` |
| `delete_by_source` | `(source)` | `int` (удалено) |
| `count` | `()` | `int` |
| `clear` | `()` | `None` |

`distance` — в пространстве Chroma cosine (`1 - cos`, диапазон `0..2`), поэтому
порог similarity одинаков для ChromaDB и локального бэкенда.

---

## 5. Публичный API модулей

Ниже — ключевые контракты. Полные сигнатуры — в исходниках (ссылки указаны).

### `app.config` (`concierge_bot/app/config.py`)

- `Settings` — pydantic-settings-модель всех настроек.
- `get_settings() -> Settings` — кэшированный (через `lru_cache`) экземпляр.
- Валидаторы: `_normalize_admin_id`, `_normalize_log_level`,
  `_validate_provider_keys` (fail-fast).

```python
from concierge_bot.app.config import get_settings

settings = get_settings()
settings.rag_top_k  # int
settings.telegram_token.get_secret_value()  # str
```

### `app.exceptions` (`concierge_bot/app/exceptions.py`)

Дерево исключений — см. [раздел 6](#6-исключения).

### `bot.context` (`concierge_bot/bot/context.py`)

```python
@dataclass(slots=True)
class BotContext:
    settings: Settings
    conversation: ConversationService
    indexing: IndexingService
    stats: StatsService
    rate_limiter: RateLimiter
    global_limiter: RateLimiter
    cache: AnswerCache
    database: Database
    embedding_provider: EmbeddingProvider
    llm: LlmClient
```

Передаётся в обработчики как аргумент `ctx` (workflow data в aiogram);
экземпляр `Bot` доступен обработчикам как `bot` через `dp["bot"] = bot`.

### `services.conversation` (`concierge_bot/services/conversation.py`)

```python
class ConversationService:
    def __init__(
        self,
        llm_client: LlmClient,
        retriever: Retriever,
        answer_cache: AnswerCache | None = None,
        database: Database | None = None,
        *,
        fallback_to_llm: bool = False,
        min_score_for_llm: float = 0.45,
    ) -> None: ...

    async def process(self, user_id: str, question: str) -> AnswerResult: ...
    def get_stats(self) -> dict[str, Any]: ...
```

Константы режимов: `SOURCE_KB`, `SOURCE_KB_WEAK`, `SOURCE_LLM`,
`SOURCE_OPERATOR`, `SOURCE_CACHE`.

### `services.cache` (`concierge_bot/services/cache.py`)

```python
class AnswerCache:
    def __init__(self, redis_url: str, ttl: int = 3600) -> None: ...
    async def get(self, query: str) -> str | None: ...
    async def set(self, query: str, answer: str) -> None: ...
    async def invalidate_all(self) -> int: ...
    async def clear(self) -> int: ...


class RateLimiter:
    def __init__(
        self, redis_url: str, max_requests: int = 10, window_seconds: int = 60
    ) -> None: ...
    async def is_allowed(self, user_id: str) -> bool: ...  # fail-open: True при ошибке
    async def check_global(
        self,
    ) -> bool: ...  # глобальный лимит (__global_rate_limit__)
    def is_degraded(self) -> bool: ...  # Redis недоступен
    async def reset(self, user_id: str) -> None: ...
```

Обе реализации используют внутренний `_RedisGate` — после ошибки соединения
обращения к Redis пропускаются на 30 секунд (см.
[ADR-0005](adr/0005-redis-fail-open-with-circuit.md)). Для глобального лимита
используется отдельный экземпляр `RateLimiter` (`GLOBAL_RATE_LIMIT_PER_MINUTE`,
окно 60 с) с ключом `_GLOBAL_KEY = "__global_rate_limit__"`.

### `services.stats` (`concierge_bot/services/stats.py`)

```python
class StatsService:
    async def get_admin_stats(self) -> dict[str, Any]: ...
    async def clear_cache(self) -> int: ...
    async def reset_all(self, *, clear_cache: bool = True) -> dict[str, Any]: ...
```

`get_admin_stats()` возвращает in-memory метрики сессии, размер векторной БД
(`documents_in_vector_db`), агрегаты из БД (`db`) и `status`.

### `storage.repository` (`concierge_bot/storage/repository.py`)

```python
class Database:
    def __init__(self, database_url: str) -> None: ...
    async def init_models(self) -> None: ...  # create_all (dev/тесты)
    async def dispose(self) -> None: ...
    async def log_query(
        self,
        user_id,
        question,
        answer,
        *,
        fallback=False,
        from_cache=False,
        sources=None,
    ) -> None: ...
    async def upsert_document(self, source, doc_type, chunks) -> None: ...
    async def list_documents(self) -> list[dict[str, Any]]: ...
    async def clear_all(self) -> dict[str, int]: ...  # {"queries": N, "documents": M}
    async def get_stats(self) -> dict[str, Any]: ...
    async def ping(self) -> None: ...  # SELECT 1 (для /readyz)
    async def log_audit(
        self, admin_id: int, action: str, details: str = "", result: str = "ok"
    ) -> None: ...
    async def purge_old_queries(self, days: int) -> int: ...  # удалено записей
```

Все методы **устойчивы к недоступности БД** (логируют и не роняют бота).
`log_audit` — fail-safe (ошибка записи не прерывает админ-команду).

### `rag.loaders` (`concierge_bot/rag/loaders.py`)

```python
class DocumentLoader(ABC):
    async def load(self, source: str) -> Document: ...


class TextLoader(DocumentLoader): ...  # .txt/.md


class PdfLoader(DocumentLoader): ...  # .pdf (pypdf, требуется cryptography для AES)


class UrlLoader(DocumentLoader): ...  # http/https (httpx + BeautifulSoup)


def get_loader(source: str) -> DocumentLoader: ...
```

### `rag.chunking` (`concierge_bot/rag/chunking.py`)

```python
def chunk_document(
    document: Document, chunk_size: int = 500, chunk_overlap: int = 50
) -> list[Chunk]: ...
```

### `rag.embeddings` (`concierge_bot/rag/embeddings.py`)

```python
class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...
    @property
    def dimension(self) -> int: ...


class LocalEmbeddingProvider:
    async def embed(self, texts: list[str]) -> list[list[float]]: ...
    async def warmup(self) -> None: ...


class GigaChatEmbeddingProvider:
    dimension: int = 1536

    async def embed(self, texts: list[str]) -> list[list[float]]: ...
    async def aclose(self) -> None: ...


def create_embedding_provider(settings: Settings) -> EmbeddingProvider: ...
```

embeddings — локально (fastembed), GigaChat — только LLM. По умолчанию
`LocalEmbeddingProvider` (модель из `EMBEDDING_MODEL`, dim из `EMBEDDING_DIM`);
`GigaChatEmbeddingProvider` (dim 1536, OAuth2 через `GigaChatAuth`, circuit
breaker `gigachat-embeddings`) доступен при `EMBEDDING_PROVIDER=gigachat`.

### `rag.retriever` (`concierge_bot/rag/retriever.py`)

```python
class Retriever:
    def __init__(
        self,
        vector_store: VectorStoreProtocol,
        top_k: int = 5,
        similarity_threshold: float = 0.7,
    ) -> None: ...
    async def retrieve(self, query: str) -> RetrievalResult: ...
    def update_threshold(self, threshold: float) -> None: ...
```

### `rag.indexing` (`concierge_bot/rag/indexing.py`)

```python
class IndexingService:
    def __init__(
        self,
        vector_store: VectorStoreProtocol,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
    ) -> None: ...
    async def index_source(
        self, source: str, replace: bool = True
    ) -> IndexingResult: ...
    async def reindex_source(self, source: str) -> IndexingResult: ...
```

### `llm.base` (`concierge_bot/llm/base.py`)

```python
class LlmClient(Protocol):
    async def generate(
        self, prompt: str, context: str = "", *, system_prompt: str | None = None
    ) -> str: ...
    async def is_available(self) -> bool: ...
    async def aclose(self) -> None: ...


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 600.0,
        name: str = "llm",
    ) -> None: ...
    async def call(self, func, *args, **kwargs) -> Any: ...
    def reset(self) -> None: ...
```

### `llm.factory` (`concierge_bot/llm/factory.py`)

```python
def create_llm_client(settings: Settings) -> LlmClient: ...
```

### `llm.gigachat_auth` (`concierge_bot/llm/gigachat_auth.py`)

```python
class GigaChatAuth:
    def __init__(
        self,
        credentials: str,
        scope: str = "GIGACHAT_API_PERS",
        auth_url: str = ...,
        timeout: float = 30.0,
        verify_ssl: bool = True,
    ) -> None: ...
    async def get_token(self, force_refresh: bool = False) -> str: ...
    def invalidate(self) -> None: ...
    async def aclose(self) -> None: ...
```

OAuth2 `client_credentials`: `POST` на `auth_url` с `Authorization: Basic
<GIGACHAT_CREDENTIALS>`, `RqUID`, form-urlencoded; кэширует токен с запасом
30 секунд (`expires_at` в миллисекундах).

### `llm.gigachat_client` (`concierge_bot/llm/gigachat_client.py`)

```python
class GigaChatClient:
    def __init__(
        self,
        credentials: str,
        scope: str = ...,
        auth_url: str = ...,
        api_url: str = ...,
        model: str = "GigaChat",
        verify_ssl: bool = True,
        timeout: float = 60.0,
        circuit_breaker_threshold: int = 3,
        circuit_breaker_recovery: float = 600.0,
    ) -> None: ...
    async def generate(
        self, prompt: str, context: str = "", *, system_prompt: str | None = None
    ) -> str: ...
    async def is_available(self) -> bool: ...
    async def aclose(self) -> None: ...
```

`POST /chat/completions`, retry только на `LlmConnectionError` (5xx/сеть),
`401` → сброс токена и один повтор, `429` → `LlmRateLimitError` без retry,
circuit breaker `gigachat-llm`. Контекст оборачивается маркерами
`<<<CONTEXT>>>` / `<<<END_CONTEXT>>>`.

### `bot.formatter` (`concierge_bot/bot/formatter.py`)

```python
def format_answer(
    answer: str,
    sources: list[str] | None = None,
    *,
    has_context: bool = False,
    from_cache: bool = False,
    fallback: bool = False,
    answer_source: str = "kb",
) -> FormattedAnswer: ...
```

Конвертирует Markdown в HTML, ограничивает длину и формирует клавиатуру
источников (см. [ADR-0008](adr/0008-single-pass-markdown-to-html.md)).

---

---

## Health endpoints

FastAPI, порт 8080 (в docker-compose проброшен).

- `GET /healthz` → `200 {"status":"ok"}` — процесс жив.
- `GET /readyz` → `200` или `503` — проверяет database, redis, gigachat.
- `GET /metrics` → Prometheus text format.

---

## 6. Исключения

Все доменные исключения наследуются от `RagAssistantError`
(`concierge_bot/app/exceptions.py`):

```
RagAssistantError
├── LlmError
│   ├── LlmConnectionError     # API LLM недоступен
│   ├── LlmRateLimitError      # превышен лимит (HTTP 429)
│   └── LlmResponseError       # некорректный ответ LLM
├── CircuitOpenError           # circuit breaker открыт
├── GigaChatAuthError          # не удалось получить OAuth-токен GigaChat
├── EmbeddingError
│   └── EmbeddingProviderError
├── VectorStoreError
│   └── VectorStoreConnectionError
├── DocumentLoadError
│   └── DocumentParseError
├── TelegramError
│   └── TelegramRateLimitError
└── RedisError
```

Как они обрабатываются:

- ошибки загрузки документа → сообщение администратору в Telegram;
- ошибка LLM при ответе → заглушка «передаю оператору» + уведомление;
- ошибки БД/Redis/векторного хранилища → логируются, бот продолжает работать.
