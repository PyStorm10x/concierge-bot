# Эксплуатация и деплой

> **Аудитория:** DevOps, дежурные инженеры, администраторы.
> **Цель:** развернуть, настроить, наблюдать и обслуживать бота.

> Инциденты — см. [07-runbook.md](07-runbook.md).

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
cp .env.example .env        # заполните TELEGRAM_TOKEN, TELEGRAM_ADMIN_ID, GIGACHAT_CREDENTIALS
docker compose up --build
```

`docker-compose.yml` для сервиса `bot` переопределяет окружение:

```yaml
DATABASE_URL: postgresql+asyncpg://support:support@postgres:5432/concierge_bot
REDIS_URL: redis://redis:6379/0
VECTOR_BACKEND: chroma
CHROMA_HOST: chroma
CHROMA_PORT: "8000"
UPLOAD_DIR: /app/data/uploads
LOG_JSON: "true"
```

Бот ждёт готовности `redis`, `postgres` и `chroma` (`healthcheck`), данные
сохраняются в именованных volume: `bot-data`, `redis-data`, `pg-data`,
`chroma-data`. Порт `8080` (health/metrics) проброшен на хост.

### Особенности Dockerfile

- Многостадийная сборка: зависимости ставятся в `builder`, в runtime едет
  только venv.
- Устанавливаются зависимости из `requirements.txt`.
- `HEALTHCHECK` — python one-liner, опрашивающий `GET /healthz` (wget/curl
  в образе `python:3.12-slim` нет).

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

# GigaChat (единственный провайдер LLM и эмбеддингов)
GIGACHAT_CREDENTIALS=base64(client_id:client_secret)
GIGACHAT_SCOPE=GIGACHAT_API_PERS
GIGACHAT_LLM_MODEL=GigaChat
GIGACHAT_EMBEDDING_MODEL=Embeddings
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

Текущая схема: `0001_initial` (`query_log`, `document_meta`),
`0002_audit_log` (`audit_log`).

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
- В БД: таблица `query_log` (доля fallback, объём), `document_meta`
  (сколько документов/чанков) и `audit_log` (действия администратора).

### Метрики для алертов

Prometheus-метрики снимаются с `GET /metrics` (порт 8080). Целевые SLO и
правила алертов — в [SLOs.md](SLOs.md) и
[deploy/prometheus/alerts.yml](../deploy/prometheus/alerts.yml):

- доля fallback (`answer_source="operator"`) выше порога;
- ошибки LLM выше порога;
- `Circuit breaker ... открыт` в логах;
- частые `Ошибка ... Redis`/`БД`/`векторной БД`.

## Ротация GIGACHAT_CREDENTIALS

1. Получить новый `client_id:client_secret` в личном кабинете GigaChat.
2. `echo -n "id:secret" | base64` (без переноса строки в конце).
3. Обновить `GIGACHAT_CREDENTIALS` в `.env` (или secrets manager).
4. `docker compose up -d bot` — rolling restart.
5. Проверить `/readyz` → `gigachat: ok` в течение 60 секунд.
6. Если не `ok` — `docker compose logs bot | grep GigaChatAuth`.

---

## 7. Данные: индексация, бэкапы, очистка

### Индексация

```bash
python -m concierge_bot.main index ./docs/faq.md https://example.com/help
```

или из Telegram: `/index`, отправка файла, `/reindex`.

### Backup

#### Postgres (query_log, document_meta, audit_log)

```bash
# cron: ежедневно в 03:00
0 3 * * * docker compose exec -T postgres pg_dump -U support concierge_bot | gzip > /backups/concierge_bot_$(date +\%F).sql.gz
```

#### ChromaDB (векторное хранилище)

```bash
docker run --rm -v concierge_bot_chroma-data:/data -v /backups:/backup alpine \
  tar czf /backup/chroma_$(date +%F).tar.gz -C /data .
```

#### Redis (кэш) — не бэкапим

Кэш восстановим, потеря не критична.

| Что | Где | Как бэкапить |
| --- | --- | --- |
| Векторы (local) | `data/local_vectors.json` | копия файла |
| Векторы (Chroma) | volume `chroma-data` | `tar` volume (выше) |
| История/метаданные/аудит | Postgres/SQLite | `pg_dump` / копия `.db` |
| Кэш | Redis | не критично, можно не бэкапить |
| Загруженные файлы | `data/uploads/` | копия каталога |

### Очистка

```bash
python -m concierge_bot.main reset --yes                 # всё
python -m concierge_bot.main reset --yes --keep-cache    # оставить кэш
python -m concierge_bot.main purge                       # история старше PII_RETENTION_DAYS
```

Из Telegram: `/clearcache` (только кэш), `/reset` (всё).

> `reset` **не** удаляет `data/uploads/`. Чистите каталог вручную.

---

## 8. Здоровье и устойчивость

Система рассчитана на деградацию без остановки (детали —
в [архитектуре](01-architecture.md#9-надёжность-и-деградация)):

- **GigaChat недоступна** → circuit breaker блокирует вызовы, бот отвечает
  заглушкой, админ получает уведомление. Восстановление — через
  `CB_RECOVERY_TIMEOUT` (по умолчанию 600 с). Отдельный breaker — для
  эмбеддингов (`gigachat-embeddings`).
- **Redis недоступен** → кэш и лимиты отключаются, запросы не блокируются.
- **БД недоступна** → история не пишется, бот работает.
- **Telegram отверг разметку** → ответ отправляется повторно как обычный текст.

Health-эндпоинты на порту 8080: `/healthz` (процесс жив), `/readyz` (проверяет
database, redis, gigachat; 503 при сбое), `/metrics` (Prometheus). Docker
`HEALTHCHECK` опрашивает `/healthz`; для алертов используйте `/readyz`.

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
