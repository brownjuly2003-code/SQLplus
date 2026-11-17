# SQLplus

Metadata-driven интерфейс аналитических отчётов над PostgreSQL. SQL-авторы описывают отчёты в интерфейсе (SQL с параметрами, колонки, связи drill-down), остальные пользователи открывают каталог, фильтруют, проваливаются по связям и выгружают CSV. Backend — FastAPI, frontend — React, метаданные — в собственной базе `assist`. Точка расширения для внешнего NL-сервиса заложена: в v1 есть реестр расширений, а подключение самого сервиса (трек X1) не сделано — [docs/V2_GAPS.md](docs/V2_GAPS.md).

Статус (2026-11-17): выпущена версия-кандидат `1.0.0-rc1`, S15 завершён. Срезы S0–S14 [plan.md](plan.md) реализованы: каталог и экран отчёта, редактор с Seal/Publish, связи и drill, экспорт CSV, администрирование, безопасность, нагрузка, поставка (`sqlplus serve`, systemd, nginx, бэкап, алерты). Полный CI по `cf2234d` прошёл: 10 из 10 jobs, 58 шагов, ошибок нет. Annotated-тег `v1.0.0-rc1` без криптоподписи указывает на этот коммит и отправлен в origin вместе с main по [принятому решению](s15-acceptance.md#решения). Что вошло — [CHANGELOG.md](CHANGELOG.md), сознательные границы v1 — [docs/V2_GAPS.md](docs/V2_GAPS.md). Текущая передача работы — [HANDOFF.md](HANDOFF.md).

## Быстрый старт: локально за пять минут

Один процесс на `127.0.0.1` для одного человека. Сервер для команды
(systemd, nginx, TLS, таймеры) — [docs/DEPLOY.md](docs/DEPLOY.md) §2.

Нужны PostgreSQL 16 со сборкой ICU, Python 3.13, uv, Node 24.21+ и git
([DEPLOY.md](docs/DEPLOY.md) §1). Команды — из корня checkout, shell POSIX;
`<порт>` и `<суперпользователь>` — ваш кластер. Пояснения к каждому шагу и
отличия Windows — [DEPLOY.md](docs/DEPLOY.md) §3.

```sh
# Роль и база assist; пароль роли — в ~/.pgpass строкой localhost:<порт>:*:sqlplus:<пароль>
createuser --host=localhost --port=<порт> --username=<суперпользователь> --pwprompt sqlplus
createdb --host=localhost --port=<порт> --username=<суперпользователь> --owner=sqlplus \
  --encoding=UTF8 --locale-provider=icu --icu-locale=und --locale=C \
  --template=template0 assist

# Зависимости API и сборка интерфейса
uv sync --directory api --frozen --no-dev
(cd web && npm ci --ignore-scripts && npm run build)

# Настройки: ключ секретов создаётся один раз, файл читаете только вы
umask 077
mkdir -p ~/.config/sqlplus
key=$(api/.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')
cat > ~/.config/sqlplus/env <<EOF
export SQLPLUS_DATABASE_URL='postgresql://sqlplus@localhost:<порт>/assist'
export SQLPLUS_SECRET_KEY='$key'
export SQLPLUS_PUBLIC_ORIGIN='http://localhost:8000'
export SQLPLUS_WEB_ROOT='$PWD/web/dist'
EOF
unset key
. ~/.config/sqlplus/env

# Схема, первый администратор, запуск
api/.venv/bin/alembic -c api/alembic.ini upgrade head
api/.venv/bin/sqlplus admin create --login admin --display-name 'Администратор'
api/.venv/bin/sqlplus serve --host 127.0.0.1 --port 8000
```

Откройте `http://localhost:8000` (именно `localhost`: cookie сессии
помечена `Secure`). Дальше: администратор заводит подключение к базе-источнику
и пользователей — [ADMIN.md](docs/ADMIN.md) §2–§3, автор создаёт первый
отчёт — [AUTHORING.md](docs/AUTHORING.md) §3.

## Руководства

| Документ | Для кого |
|---|---|
| [docs/USER.md](docs/USER.md) | Читатель: каталог, экран отчёта, параметры, переходы, экспорт CSV, ошибки |
| [docs/AUTHORING.md](docs/AUTHORING.md) | Автор: SQL и параметры, предпросмотр, колонки, сортировка, график, бюджеты, связи, ACL, Seal/Publish/Retire, история, импорт и экспорт ревизий |
| [docs/ADMIN.md](docs/ADMIN.md) | Администратор: пользователи, подключения и лимиты, журнал запусков, расширения, командная строка `sqlplus`, переменные окружения |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Установка на сервер и локально, обновление, репетиция миграций, резервная копия и восстановление, ключ секретов, таймеры |
| [docs/OPS.md](docs/OPS.md) | Эксплуатация: алерты и метрики по таймеру, runbooks — пул исчерпан, `assist` недоступен, ключ скомпрометирован, цель недоступна |
| [CHANGELOG.md](CHANGELOG.md) | Что вошло в версию, по областям |
| [docs/V2_GAPS.md](docs/V2_GAPS.md) | Чего в v1 нет и что потребует v2 |
| [docs/LICENSES.md](docs/LICENSES.md), [docs/SECURITY.md](docs/SECURITY.md) | Лицензии зависимостей и notices; threat model и остаточные риски |

## Контракты и устройство

| Документ | Что внутри |
|---|---|
| `docs/ARCHITECTURE.md` | **Решение v3**: компоненты, модель `assist` (draft-workspace → seal → immutable ревизии), конвейер исполнения, drill-down с версионированным контрактом, авторство, безопасность, точка расширения NL |
| `docs/ADR-001-platform.md` | Выбор платформы: ограничения владельца, матрица SQLPage / Metabase / Appsmith / собственный стек, проверенные версии стека |
| `docs/ACCEPTANCE.md` | Контракт приёмки: протоколы измерений, эталонные отчёты, матрица требований → слайс → проверка |
| `docs/DATA_MODEL.md` | DDL базы `assist`, инварианты draft/seal/publish и состояния run; проверка — `tools/ddl_check.py` |
| `docs/EXEC_PIPELINE.md` | Валидация SQL, бюджеты, очередь, потоковая выдача, отмена, shutdown и schema drift |
| `docs/API.md` | HTTP-контракт и индекс эндпоинтов; проверка — `tools/api_index.py`, OpenAPI приложения против индекса — `tools/openapi_diff.py` |
| `docs/SCREENS.md` | Экраны, состояния, тексты сообщений, URL и критерии UX/UI |
| `docs/EXTENSIONS.md` | Реестр расширений, прокси NL и поведение без внешнего сервиса |
| `docs/PERF.md` | Пороги нагрузки §7, замеры S13 и матрица PostgreSQL 16/17/18 |
| `docs/CONTRACTS_INDEX.md`, `docs/SPECS_INDEX.md`, `docs/specs/` | Индекс контрактов; durable specs по возможностям (GIVEN/WHEN/THEN) и их покрытие — `tests/test_specs_coverage.py` |
| `docs/EVIDENCE.md`, `docs/reviews/` | Evidence gate S1c; независимые ревью |
| `plan.md` | План v3: слайсы, граф зависимостей, DoD, ревью-точки R1–R4 и риски |

## Код и разработка

| Каталог | Что внутри |
|---|---|
| `api/` | FastAPI, Python 3.13, `uv`: синхронизация, миграции, тесты, сборка wheel — [api/README.md](api/README.md) |
| `web/` | React, TypeScript, Vite: запуск, проверки, Playwright — [web/README.md](web/README.md) |
| `deploy/` | Пример env-файла, systemd-юниты сервиса и таймеров, nginx |
| `env/` | Среда разработки: PostgreSQL 16 (Windows — EDB, iMac — Postgres.app), кластеры 17/18 матрицы, Northwind ×1/×100k/×1M, `verify_env.py` — [env/README.md](env/README.md) |
| `tools/` | Проверки контрактов, notices, provenance, снимок поставки, secret scan |
| `tests/` | Корневые pytest-проверки документов, среды, workflow и поставки; живую базу не трогают |
| `spikes/`, `archive/` | Пробы S1b до кода продукта; исходная идея, ресёрч, планы v1/v2 |

CI — workflow в `.github/workflows`, гоняются локально через `ci_local.py`
в контейнере ubuntu 24.04; GitHub Actions для этого репозитория не
используется ([CHANGELOG.md](CHANGELOG.md), «Поставка и эксплуатация»).
Заметки срезов (`s10-*.md`, `s12-*.md`, `s14a-*.md`, …) лежат в корне.
