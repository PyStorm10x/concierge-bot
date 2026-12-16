# Эксплуатация и деплой

> **Аудитория:** DevOps, дежурные инженеры, администраторы.
> **Цель:** развернуть, настроить, наблюдать и обслуживать бота.

## Содержание
1. [Варианты развёртывания](#1-варианты-развёртывания)
2. [Docker Compose](#2-docker-compose)
3. [Ручной запуск](#3-ручной-запуск)
4. [Конфигурация для продакшена](#4-конфигурация-для-продакшена)
5. [Миграции БД](#5-миграции-бд)
6. [Наблюдаемость](#6-наблюдаемость)
7. [Данные: индексация, бэкапы, очистка](#7-данные-индексация-бэкапы-очистка)
8. [Здоровье и устойчивость](#8-здоровье-и-устойчивость)
9. [Безопасность](#9-безопасность)
10. [Обновление версии](#10-обновление-версии)

---

## 1. Варианты развёртывания

| Вариант | Когда подходит | Зависимости |
| --- | --- | --- |
| **Docker Compose** | быстрый старт, прод-подобный стек | Docker |
| **Ручной запуск** | локальная разработка, отладка | Python 3.11+, опц. Redis/Postgres |
| **systemd / процесс-менеджер** | запуск на сервере без Docker | Python + сервисы |

Проект рассчитан на один экземпляр бота (long polling). Горизонтальное
масштабирование polling-бота не поддерживается Telegram «из коробки» (см.
[ADR-0006](adr/0006-telegram-long-polling.md)).

---

## 2. Docker Compose

Файл `docker-compose.yml` поднимает четыре сервиса:

| Сервис | Образ | Назначение |
| --- | --- | --- |
| `bot` | собирается из `Dockerfile` | сам бот |
| `redis` | `redis:7-alpine` | кэш ответов и rate limiting |
| `postgres` | `postgres:16-alpine` | история запросов, метаданные документов |
| `chroma` | `chromadb/chroma:0.5.5` | векторное хранилище по HTTP |

### Запуск

```bash
cd concierge_bot
cp .env.example .env        # заполните TELEGRAM_* и ключи LLM/эмбеддингов
docker compose up --build
```

`docker-compose.yml` для сервиса `bot` переопределяет окружение:

```yaml
DATABASE_URL: postgresql+asyncpg://support:support@postgres:5432/concierge_bot
REDIS_URL: redis://redis:6379/0
VECTOR_BACKEND: chroma
CHROMA_HOST: chroma
CHROMA_PORT: "8000"
CHROMA_PATH: /app/data/chroma
UPLOAD_DIR: /app/data/uploads
LOG_JSON: "true"
```

Бот ждёт готовности `redis` и `postgres` (`healthcheck`), данные сохраняются в
именованных volume: `bot-data`, `redis-data`, `pg-data`, `chroma-data`.

### Особенности Dockerfile

- Многостадийная сборка: зависимости ставятся в `builder`, в runtime едет
  только venv.
- Устанавливаются зависимости из `requirements-chroma.txt` (включает ChromaDB).
- Запуск от непривилегированного пользователя `bot` (uid 10001).
- `HEALTHCHECK` — импорт модуля `concierge_bot.main`.

> **Важно.** При добавлении новой зависимости в `requirements.txt` образ нужно
> **пересобрать** (`docker compose up --build`), иначе пакет не попадёт в venv.

---

## 3. Ручной запуск

```bash
cd concierge_bot
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
python -m pip install -e ".[dev]" # или ".[dev,chroma]"
cp .env.example .env              # заполните значения
python -m concierge_bot.main run
```

Для «локального» режима достаточно SQLite и локального векторного бэкенда — без
Redis и Postgres.

### Запуск как сервис (systemd, пример)

```ini
[Unit]
Description=concierge_bot
After=network.target

[Service]
WorkingDirectory=/opt/concierge_bot/concierge_bot
ExecStart=/opt/concierge_bot/concierge_bot/venv/bin/python -m concierge_bot.main run
Restart=on-failure
RestartSec=5
User=bot

[Install]
WantedBy=multi-user.target
```

Бот корректно завершается по `SIGINT`/`SIGTERM` (см. `bot/main.py`).

---

## 4. Конфигурация для продакшена

Рекомендации:

```env
# Внешние сервисы
DATABASE_URL=postgresql+asyncpg://support:***@postgres:5432/concierge_bot
REDIS_URL=redis://redis:6379/0
VECTOR_BACKEND=chroma
CHROMA_HOST=chroma
CHROMA_PORT=8000

# Наблюдаемость
LOG_JSON=true
LOG_LEVEL=INFO

# LLM/эмбеддинги (пример: облако)
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-...
EMBEDDING_PROVIDER=gigachat
GIGACHAT_API_KEY=...
```

- **`LOG_JSON=true`** — удобно для сборщиков логов (ELK/Loki).
- **PostgreSQL** вместо SQLite — для конкурентного доступа и надёжности.
- **Redis** — включает кэш и rate limiting.
- Секреты храните в менеджере секретов/переменных окружения, не в git.

Полная таблица переменных — в [API-документе](02-api.md#3-переменные-окружения).

---

## 5. Миграции БД

Схема управляется **Alembic** (`alembic/`). Для продакшена применяйте миграции
явно:

```bash
cd concierge_bot
alembic upgrade head
```

Создать новую миграцию после правок моделей:

```bash
alembic revision --autogenerate -m "описание"
alembic upgrade head
```

- `alembic/env.py` берёт `DATABASE_URL` из настроек приложения (`get_settings()`).
- При первом запуске бот **также** создаёт таблицы автоматически
  (`Database.init_models` → `create_all`) — удобно для dev, но в проде
  предпочтительны миграции.

Текущая схема (`0001_initial`): таблицы `query_log` и `document_meta` с индексами.

---

## 6. Наблюдаемость

### Логи

Выводятся в stdout в формате JSON (по умолчанию). Пример записи:

```json
{"ts": "2026-12-11T10:55:17.485798+00:00", "level": "INFO",
 "logger": "concierge_bot.bot.main", "message": "Бот запущен (long polling)"}
```

Ключевые события для мониторинга:

| Событие в логе | Что означает |
| --- | --- |
| `Бот запущен (long polling)` | успешный старт |
| `Ответ по базе для user ... (sources=N)` | ответ из базы знаний |
| `Свободный ответ ИИ для user ...` | база не дала ответа |
| `Similarity ... ниже порога ...` | вопрос не покрыт базой |
| `Circuit breaker '<name>': открыт` | LLM недоступна |
| `Ошибка чтения кэша/rate limit` | Redis недоступен |
| `Не удалось записать запрос в БД` | БД недоступна |

### Статистика

- `/stats` в Telegram — метрики сессии + агрегаты из БД.
- В БД: таблица `query_log` (доля fallback, объём) и `document_meta`
  (сколько документов/чанков).

### Метрики для алертов

- доля fallback (`fallback_rate`) выше порога;
- `Circuit breaker ... открыт` в логах;
- частые `Ошибка ... Redis`/`БД`/`векторной БД`.

---

## 7. Данные: индексация, бэкапы, очистка

### Индексация

```bash
python -m concierge_bot.main index ./docs/faq.md https://example.com/help
```

или из Telegram: `/index`, отправка файла, `/reindex`.

### Бэкапы

| Что | Где | Как бэкапить |
| --- | --- | --- |
| Векторы (local) | `data/local_vectors.json` | копия файла |
| Векторы (Chroma) | volume `chroma-data` | снапшот volume |
| История/метаданные | Postgres/SQLite | `pg_dump` / копия `.db` |
| Кэш | Redis | не критично, можно не бэкапить |
| Загруженные файлы | `data/uploads/` | копия каталога |

### Очистка

```bash
python -m concierge_bot.main reset --yes                 # всё
python -m concierge_bot.main reset --yes --keep-cache    # оставить кэш
```

Из Telegram: `/clearcache` (только кэш), `/reset` (всё).

> `reset` **не** удаляет `data/uploads/`. Чистите каталог вручную.

---

## 8. Здоровье и устойчивость

Система рассчитана на деградацию без остановки (детали —
в [архитектуре](01-architecture.md#9-надёжность-и-деградация)):

- **LLM недоступна** → circuit breaker блокирует вызовы, бот отвечает
  заглушкой, админ получает уведомление. Восстановление — через
  `CB_RECOVERY_TIMEOUT` (по умолчанию 600 с).
- **Redis недоступен** → кэш и лимиты отключаются, запросы не блокируются.
- **БД недоступна** → история не пишется, бот работает.
- **Telegram отверг разметку** → ответ отправляется повторно как обычный текст.

Docker `HEALTHCHECK` проверяет, что модуль импортируется. Для более глубокой
проверки можно добавить периодический вызов `is_available()` у LLM-клиента.

---

## 9. Безопасность

- **Секреты только в `.env`** (или переменных окружения/секретах CI).
  `.env` исключён из git (`.gitignore`) и из Docker-контекста (`.dockerignore`).
- **Секреты в коде хранятся в `SecretStr`** — не попадают в логи и `repr`.
- **Админ-функции** защищены фильтром `IsAdmin` (только `TELEGRAM_ADMIN_ID`).
- **Fail-fast**: некорректная конфигурация роняет процесс на старте.
- В CI секреты передаются через GitHub Actions Secrets.
- В контейнере бот работает от непривилегированного пользователя.

---

## 10. Обновление версии

1. Сделайте бэкап данных (раздел 7).
2. Обновите код (`git pull`).
3. Обновите зависимости:
   - Docker: `docker compose up --build`;
   - локально: `python -m pip install -e ".[dev]"`.
4. Примените миграции: `alembic upgrade head`.
5. Перезапустите бота.
6. Проверьте логи на успешный старт и отсутствие ошибок.
