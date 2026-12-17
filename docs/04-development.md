# Руководство разработчика

> **Аудитория:** Python-разработчики (в том числе junior).
> **Цель:** поднять проект локально, понять его соглашения и научиться
> безопасно расширять.

Перед чтением полезно просмотреть [обзорную архитектуру](01-architecture.md).

## Содержание
1. [Требования](#1-требования)
2. [Локальная настройка](#2-локальная-настройка)
3. [Структура каталогов](#3-структура-каталогов)
4. [Запуск и отладка](#4-запуск-и-отладка)
5. [Тесты](#5-тесты)
6. [Линтеры, типы и pre-commit](#6-линтеры-типы-и-pre-commit)
7. [CI](#7-ci)
8. [Соглашения кода](#8-соглашения-кода)
9. [Как расширять проект](#9-как-расширять-проект)
10. [Работа с зависимостями](#10-работа-с-зависимостями)
11. [Полезные рецепты](#11-полезные-рецепты)

---

## 1. Требования

- **Python 3.11+** (в проекте целевые версии — 3.12).
- **Git**.
- Для `VECTOR_BACKEND=chroma` на Windows — MSVC C++ Build Tools (проще
  использовать Docker). По умолчанию используется локальный бэкенд без нативных
  сборок.
- Опционально: **Redis**, **PostgreSQL**, **Docker**. Доступ к GigaChat
  (credentials из личного кабинета) — обязателен.

---

## 2. Локальная настройка

Все команды — из каталога `concierge_bot/`.

```bash
# 1. Виртуальное окружение
python -m venv venv
source venv/bin/activate          # Linux/macOS / git bash
# venv\Scripts\activate           # Windows cmd

# 2. Установка пакета с dev-зависимостями
python -m pip install -e ".[dev]"

# 3. Конфигурация
cp .env.example .env              # Windows: copy .env.example .env
# отредактируйте .env: минимум TELEGRAM_TOKEN и TELEGRAM_ADMIN_ID

# 4. Запуск
python -m concierge_bot.main run
```

Для локальной разработки без внешних сервисов подойдут значения по умолчанию:
SQLite (`DATABASE_URL`) и локальное векторное хранилище
(`VECTOR_BACKEND=local`). Redis и PostgreSQL не обязательны — при их отсутствии
бот продолжит работать (см. [надёжность](01-architecture.md#9-надёжность-и-деградация)).

**Минимальный `.env` для запуска:**

```dotenv
TELEGRAM_TOKEN=123456789:AAE...
TELEGRAM_ADMIN_ID=123456789
GIGACHAT_CREDENTIALS=base64(client_id:secret)
```

Установка extra для ChromaDB (при необходимости):

```bash
python -m pip install -e ".[dev,chroma]"
# в .env: VECTOR_BACKEND=chroma
```

---

## 3. Структура каталогов

```
concierge_bot/                 # корень проекта (здесь pyproject.toml)
├── concierge_bot/             # Python-пакет (код)
│   ├── app/                 # конфиг, исключения, логи
│   ├── bot/                 # Telegram (aiogram)
│   ├── llm/                 # клиенты LLM + circuit breaker
│   ├── rag/                 # загрузка, чанкинг, эмбеддинги, хранилище, поиск
│   ├── services/            # пайплайн ответа, кэш, статистика
│   ├── storage/             # модели и репозиторий БД
│   └── main.py              # CLI-точка входа
├── tests/                   # pytest (зеркалит структуру пакета)
├── alembic/                 # миграции БД
├── docs/                    # эта документация
├── data/                    # рабочие данные (векторы, БД, uploads)
├── pyproject.toml           # зависимости + конфиг ruff/mypy/pytest
├── requirements.txt         # рантайм-зависимости (для Docker)
├── requirements-chroma.txt  # + chromadb
├── Dockerfile / docker-compose.yml
└── .github/workflows/ci.yml
```

> **Важно.** Каталог `fastapi/` в репозитории — это сторонний референс
> (копия исходников FastAPI), **не относящийся к логике бота**. Он исключён из
> линтеров (`extend-exclude = ["fastapi"]` в `pyproject.toml`) и не должен
> использоваться в коде.

---

## 4. Запуск и отладка

### Запуск

```bash
python -m concierge_bot.main run            # бот (long polling)
python -m concierge_bot.main index ./docs/faq.md
python -m concierge_bot.main reset --yes
```

Точка входа: `main.py::main()` → `_amain()` → сборка контекста → `run_bot()`.

### Как идёт сборка зависимостей

Ключевая функция — `build_context()` в `concierge_bot/main.py`. Она создаёт все
сервисы и складывает их в `BotContext`. Если вы добавляете новый сервис —
регистрируйте его здесь.

### Логи

Логи выводятся в stdout. По умолчанию — JSON (`LOG_JSON=true`). Для читаемого
вида поставьте в `.env`:

```env
LOG_JSON=false
LOG_LEVEL=DEBUG
```

Шумные библиотеки (`httpx`, `chromadb`, `aiogram`) приглушены в
`app/logging_setup.py`.

### Отладка без Telegram

Отдельные компоненты удобно тестировать напрямую в Python REPL:

```python
import asyncio
from concierge_bot.rag.chunking import chunk_document
from concierge_bot.rag.loaders import Document

doc = Document(content="Абзац. " * 200, source="t.txt", doc_type="text")
chunks = chunk_document(doc, chunk_size=100, chunk_overlap=10)
print(len(chunks), chunks[0].text[:50])
```

---

## 5. Тесты

Тесты написаны на `pytest` (+ `pytest-asyncio`), **внешние сервисы замоканы** —
тесты не обращаются к сети, БД, Redis, ChromaDB.

### Запуск

```bash
python -m pytest                                   # всё
python -m pytest tests/rag/test_chunking.py -q     # один файл
python -m pytest -k "formatter" -q                 # по имени
python -m pytest --cov=concierge_bot --cov-report=term-missing
```

### Структура

```
tests/
├── conftest.py            # общие фикстуры
├── test_config.py         # валидация настроек
├── test_dependencies.py   # requirements.txt == pyproject.toml
├── bot/                   # formatter, handlers
├── llm/                   # фабрика, клиенты
├── rag/                   # chunking, loaders, embeddings, retriever, store
├── services/              # cache, conversation, stats
└── storage/               # repository
```

### Как писать тест

```python
import pytest
from concierge_bot.bot.formatter import format_answer_text


def test_bold():
    assert "<b>важно</b>" in format_answer_text("**важно**")


@pytest.mark.asyncio
async def test_async(): ...  # asyncio_mode = "strict" — нужен явный маркер
```

Тесты находятся **рядом** с соответствующим модулем пакета: изменили
`rag/chunking.py` — правьте/добавляйте тесты в `tests/rag/test_chunking.py`.

---

## 6. Линтеры, типы и pre-commit

В проекте три инструмента качества:

| Инструмент | Команда | Что проверяет |
| --- | --- | --- |
| **ruff** | `python -m ruff check .` | стиль и потенциальные ошибки |
| **ruff format** | `python -m ruff format --check .` | форматирование |
| **mypy** | `python -m mypy` | статическая типизация (strict) |

Перед коммитом:

```bash
python -m ruff check . --fix
python -m ruff format .
python -m mypy
python -m pytest
```

### pre-commit

Настроен в `.pre-commit-config.yaml` (ruff-check, ruff-format, mypy).

```bash
python -m pip install pre-commit
pre-commit install        # однократно
pre-commit run --all-files
```

### Конфигурация

- `ruff`: `line-length = 88`, набор правил `E,F,W,I,UP,B,C4,DTZ,RUF,SIM,S`,
  тесты ослаблены (`per-file-ignores`).
- `mypy`: `strict = true`, `files = ["concierge_bot"]`. В pre-commit mypy
  запускается с `additional_dependencies` (runtime-зависимости +
  `types-redis`, `types-beautifulsoup4`).

> **Замечание про редактор.** Если редактор показывает ошибки Flake8 про
> длину строки (79 символов) или отсутствующие docstring — это **не** линтер
> проекта. Ориентируйтесь на ruff (88 символов) и правила из `pyproject.toml`.

---

## 7. CI

Workflow — `.github/workflows/ci.yml`. На push в `main` и на PR:

1. установка `python -m pip install -e ".[dev]"`;
2. `ruff check`, `ruff format --check`, `mypy`;
3. `pytest` с покрытием (`--cov-fail-under=60`);
4. сборка Docker-образа.

Локально полезно прогонять те же команды до пуша.

---

## 8. Соглашения кода

- **Язык:** комментарии и docstring — на русском, идентификаторы — на английском.
- **Типизация:** все функции аннотируются (`from __future__ import annotations`).
  Mypy в strict-режиме.
- **Иммутабельность данных:** DTO — `@dataclass(frozen=True, slots=True)`
  (`Document`, `Chunk`, `AnswerResult`, `IndexingResult`).
- **Ленивые импорты** тяжёлых/опциональных библиотек (`chromadb`, `pypdf`,
  `bs4`) — внутри методов, чтобы импорт пакета был быстрым.
- **Graceful degradation:** операции с внешними сервисами оборачиваются в
  `try/except` с логированием, чтобы не ронять бота.
- **DI через `BotContext`:** обработчики не создают зависимости сами, а
  получают готовые через `ctx`.
- **Секреты — только `SecretStr`** и только из `.env`.

Пример стиля:

```python
from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Result:
    value: int


async def compute(text: str) -> Result:
    """Краткое описание в повелительном наклонении.

    Args:
        text: вход.

    Returns:
        Результат.
    """
    ...
```

---

## 9. Как расширять проект

Благодаря Protocol-интерфейсам и фабрикам новые реализации добавляются без
правок ядра.

LLM — GigaChat; embeddings — локально (fastembed). При необходимости добавить другого —
реализуйте `LlmClient` и `EmbeddingProvider` Protocol'ы из `llm/base.py` и
`rag/embeddings.py`.

### 9.1. Новый провайдер LLM

1. Создайте класс в `concierge_bot/llm/`, реализующий `LlmClient`
   (`generate`, `is_available`, `aclose`). Пример — `gigachat_client.py`.
2. Оберните сетевые вызовы в `CircuitBreaker` (см. `GigaChatClient`).
3. Добавьте ветку в `create_llm_client()` (`llm/factory.py`).
4. Добавьте настройки провайдера в `app/config.py`.
5. Напишите тесты в `tests/llm/`.

### 9.2. Новый провайдер эмбеддингов

1. Реализуйте `embed(texts)` и свойство `dimension` (Protocol в
   `rag/embeddings.py`). Пример — `GigaChatEmbeddingProvider`.
2. Соберите его в `build_context()` (`main.py`).
3. Добавьте настройки провайдера в `app/config.py`.

### 9.3. Новый бэкенд векторного хранилища

1. Реализуйте `VectorStoreProtocol` (`add_documents`, `search`,
   `delete_by_source`, `count`, `clear`).
2. Важно: `search` должен возвращать `distance` в пространстве cosine
   (`1 - cos`, 0..2), чтобы порог retriever работал одинаково.
3. Добавьте ветку в `create_vector_store()` (`rag/store_factory.py`).

### 9.4. Новый загрузчик документов

1. Наследуйте `DocumentLoader` и реализуйте `async load(source) -> Document`.
2. Зарегистрируйте расширение в `get_loader()` (`rag/loaders.py`).
3. Если нужен новый пакет — добавьте его в зависимости (см. раздел 10).

### 9.5. Новая команда/обработчик бота

- **Пользовательская** — в `bot/handlers.py`, декоратор `@router.message(...)`.
- **Админская** — в `bot/admin.py` (роутер уже защищён `IsAdmin`).

```python
from aiogram import F
from aiogram.filters import Command


@router.message(Command("mysuper"))
async def cmd_mysuper(message: Message, ctx: BotContext) -> None:
    await message.answer("готово")
```

Не забудьте протестировать через мок `ctx` (см. `tests/bot/test_handlers.py`).

---

## 10. Работа с зависимостями

Рантайм-зависимости задаются **в двух местах** и должны совпадать:

- `pyproject.toml` → `[project].dependencies`;
- `requirements.txt`.

Совпадение проверяется тестом `tests/test_dependencies.py`. ChromaDB вынесена
в отдельный extra (`[project.optional-dependencies].chroma` и
`requirements-chroma.txt`).

Порядок добавления зависимости:

1. Добавьте строку в `[project].dependencies` в `pyproject.toml`.
2. Добавьте **точно такую же** строку в `requirements.txt`.
3. `python -m pip install -e ".[dev]"`.
4. `python -m pytest tests/test_dependencies.py`.

> Пример из практики: для чтения PDF с AES-шифрованием `pypdf` требует пакет
> `cryptography` — он добавлен именно так (см.
> [ADR-0009](adr/0009-pdf-cryptography-dependency.md)).

---

## 11. Полезные рецепты

**Прогнать быстрый полный чек перед коммитом:**

```bash
python -m ruff check . && python -m mypy && python -m pytest -q
```

**Проверить конкретный формат документа:**

```bash
python -m concierge_bot.main index ./docs/faq.md
```

**Сменить набор правил ruff** — правьте `[tool.ruff.lint].select` в
`pyproject.toml`.

**Добавить миграцию БД** (после изменения `storage/models.py`):

```bash
alembic revision --autogenerate -m "add column"
alembic upgrade head
```

**Запустить бота в Docker локально:**

```bash
docker compose up --build
```
