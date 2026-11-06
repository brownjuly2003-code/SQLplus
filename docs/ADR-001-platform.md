# ADR-001 — Выбор платформы SQLplus

Дата: 2026-09-10. Статус: **принято**, редакция S1c после evidence gate 2026-09-12. Решение владельца: `archive/answers.txt`. Контекст: `docs/ARCHITECTURE.md` v3.

## Решение

SQLplus строится как собственный продукт: **FastAPI-backend + React-frontend + отдельная control-plane база `assist`**. SQLPage, Metabase и Appsmith как основа продукта отклонены.

Решение **стратегическое**: оно опирается на ограничения владельца (K1, K2) и на то, что все требования C1–C6 реализуемы под нашим контролем. По оси «доказанная capability сейчас» собственный стек всё ещё уступает готовому Metabase, и это фиксируется честно (см. «Две оси»). Пробы S1b подняли ADR-C2 до 4 и ADR-C5 до 5; evidence gate S1c подтвердил kill-criteria и дал GO на S2a.

## Ограничения владельца (не технические knockout)

- **K1 — собственный продукт**: расширяем и брендируем без форка чужого приложения. Это продуктовое решение владельца (`answers.txt`, п.1), а не техническая невозможность: модификация Metabase под AGPL юридически возможна при выполнении условий лицензии, но владелец этот путь не выбрал; юридическая проверка не проводилась, так как не нужна.
- **K2 — разработка без Docker на рабочей машине Windows** (`answers.txt`: Docker тормозит машину, не ставить).

Кандидат, не удовлетворяющий K1 или K2, выбывает независимо от суммы.

## Критерии и веса (v3)

Вес 5 — без этого продукт не тот; 4 — важно; 2 — желательно. Оценки 0–5.
Изменения v3 по замечаниям sol: C3 (авторство — обязательное требование) поднят до 5; C6 (опциональный NL) снижен до 2; C1 сформулирован как семантика drill-графа и URL-состояния, а не UI, чтобы не дублировать C2; security/operability не выделены в отдельные критерии, потому что они одинаково реализуемы во всех кандидатах и проверяются планом (S12, S14), а не выбором платформы.

| # | Критерий | Вес |
|---|---|---|
| C1 | Metadata-driven граф drill-down: связи с версионированным контрактом параметров, состояние в URL, валидация перехода сервером | 5 |
| C2 | Современный интерфейс по проверяемым критериям (§8 ARCHITECTURE) | 5 |
| C3 | Авторство SQL в интерфейсе: параметры, предпросмотр, draft → seal → publish, неизменяемые ревизии | 5 |
| C4 | Продукт: подключение к чужой PostgreSQL без DDL, несколько подключений, свой control plane | 4 |
| C5 | Governed-исполнение: read-only, bind, бюджеты строк/байт/времени, отмена, аудит с trace | 5 |
| C6 | Точка расширения для внешнего NL-сервиса | 2 |
| C7 | Сопровождаемость владельцем (SQL/Python) с ИИ-ассистентом | 4 |
| C8 | Время до первой рабочей версии | 3 |
| C9 | Лицензии и стоимость нужной редакции | 2 |

Максимум: 35 × 5 = 175.

## Две оси

**Ось A — стратегическое соответствие**: насколько кандидат может стать требуемым продуктом при разумных вложениях. **Ось B — доказанная capability на 2026-09-12**: что кандидат умеет прямо сейчас (для Custom — что подтверждено пробами S1b). Готовые продукты оцениваются одинаково по обеим осям (они уже существуют); для Custom оси расходятся.

| Критерий (вес) | SQLPage | Metabase OSS | Appsmith | Custom — ось A | Custom — ось B (после S1c) |
|---|---|---|---|---|---|
| K1 продукт | да (UI = компоненты SQLPage) | **нет** (ограничение владельца) | нет | да | да |
| K2 без Docker | да | да | **нет** | да | да |
| C1 (5) | 4 | 3 | 3 | 5 | 3 — модель описана, drill-контракт не реализован |
| C2 (5) | 1 | 3 | 3 | 5 | 4 — AG Grid Community IRM: четыре свойства PASS на Windows; IRM не повторён на iMac |
| C3 (5) | 1 | 4 | 2 | 5 | 3 — draft/seal описан, не реализован |
| C4 (4) | 1 | 4 | 4 | 5 | 3 |
| C5 (5) | 3 | 3 | 3 | 5 | 5 — READ ONLY/cursor, socket cancellation и 50 MB cell PASS на обеих машинах; 121 SQL case / 233 tests |
| C6 (2) | 2 | 1 | 3 | 5 | 3 |
| C7 (4) | 4 | 4 | 2 | 3 | 2 — frontend не сила владельца |
| C8 (3) | 5 | 5 | 3 | 2 | 1 — после S1c остаётся 35–59 рабочих дней |
| C9 (2) | 5 | 3 | 3 | 5 | 5 |
| **Сумма** | **94** | **120** (K1) | **100** (K1, K2) | **158** | **114** |

Расчёт: SQLPage 20+5+5+4+15+4+16+15+10 = 94. Metabase 15+15+20+16+15+2+16+15+6 = 120. Appsmith 15+15+10+16+15+6+8+9+6 = 100. Custom A: 25+25+25+20+25+10+12+6+10 = 158. Custom B: 15+20+15+12+25+6+8+3+10 = 114.

Вывод: Metabase остаётся лучшим *готовым* инструментом для задачи «5 аналитиков» и по оси B опережает Custom на 6 баллов; Custom выбран по оси A и ограничениям владельца. ADR-C2=4 и ADR-C5=5 не ниже порога 4, поэтому kill-criteria не сработал и S1c дал GO на S2a.

## Последствия

- Плюс: полный контроль над UX, политикой исполнения и моделью данных; чистая точка расширения.
- Минус: самая длинная дорога до первой версии (`plan.md`: после S1c остаётся 21 слайс, 35–59 рабочих дней с резервом) и frontend в зоне ответственности не-фронтендера. Митигация: metadata-driven UI с замороженным набором экранов, типы из OpenAPI, ИИ-ассистент как writer, Playwright на эталонном сценарии, пробы до кода.
- Отложено: keyset-пагинация, OIDC, RLS; тенанты — изменение модели (ARCHITECTURE §11), не «бесплатно».

## Стек (snapshot S1b 2026-09-12)

Точные версии из lock-файлов проб переносятся в product lock соответствующего
слайса. Компоненты, которых не было в toolchain spike, помечены будущим gate.

| Компонент | Версия | Лицензия | Примечание |
|---|---|---|---|
| PostgreSQL | 16.15 (2026-08-13), EOL 16 — 2028-11-09 | PostgreSQL | Целевые: 16–18. Dev и CI (`postgres:16` в `ci.yml`) на 16; 17 и 18 — локальные кластеры `env/pg_matrix.py` на iMac и Windows с S13d (`docs/PERF.md`, «Матрица PostgreSQL 16/17/18») |
| Python | **3.13.15** | PSF | Product baseline. Wheel-only snapshot PASS на 3.13.7 Windows и 3.13.13 Intel iMac; 3.14 — только после RC и отдельного решения |
| FastAPI | 0.141.1 (2026-07-29) | MIT | |
| Pydantic | 2.13.5 | MIT | Wheel-only PASS на обеих машинах |
| psycopg / psycopg_pool | 3.3.5 / 3.3.1 | LGPL-3.0 | Wheel-only PASS. Внутренний деплой — без ограничений; при дистрибуции третьим лицам проверить условия `psycopg[binary]` и зафиксировать в `docs/LICENSES.md` |
| Alembic | 1.20.0 | MIT | Только control plane |
| argon2-cffi / argon2-cffi-bindings | 25.1.0 / **25.1.0** | MIT | Binding 26.1.0 не имеет подходящего Intel macOS CPython 3.13 wheel; pin обязателен |
| pglast | 8.4 | GPL-3.0-or-later | 121 SQL case / 233 tests PASS; валидация рекурсивная по AST после токенизатора `:name`. Допуск — только при установке владельцем, `docs/LICENSES.md` |
| pycryptodomex | **3.23.0** | BSD-2-Clause / Public Domain | D9 (S2c1): AES-256-GCM envelope секретов, import `Cryptodome`. abi3 wheels win_amd64 и macOS x86_64/universal2, без зависимостей, без известных advisories. `cryptography` отклонён: 49.0.0+ без wheel для Intel macOS, 48.0.1 — GHSA-m2h6-j472-rp4c, GHSA-jwv3-5hgf-82ww, GHSA-g6cj-pr64-35w5 (X.509/PKCS7) |
| Uvicorn / httpx2 | 0.52.4 / 2.12.0 | BSD-3-Clause | Toolchain snapshot; application owns shutdown before `server.should_exit` |
| pytest / Ruff | 9.1.1 / 0.16.7 | MIT | Development gate snapshot |
| uv | 0.8.23 Windows / 0.11.21 iMac | MIT/Apache | Точные runner versions S1b; product tool pin фиксируется в S2a |
| Node.js | 24.21.0 | MIT | **Baseline не меняется до RC**; переход на 26 LTS — отдельное решение после v1.0 |
| React / React DOM | 19.2.8 / 19.2.8 | MIT | |
| Vite | 8.3.0 | MIT | Build PASS с TypeScript 6.0.3 и 7.0.2 на обеих машинах |
| TypeScript | **6.0.3** | Apache-2.0 | Выбран в S1c: обе версии PASS, но 6.0.3 сохраняет `tsserver`; 7.0.2 его не содержит |
| Tailwind CSS / `@tailwindcss/vite` | 4.3.3 / 4.3.3 | MIT | CSS-first config; `dist/` исключается из scan |
| shadcn/ui | gate S5a | MIT | Tailwind v4 + React 19; код компонентов живёт в репо. CLI с 2026-11-06 не в lock: `npx shadcn@4.22.1` с `web/components.json` |
| AG Grid Community | 36.1.0 | MIT | **Infinite Row Model — Community; Server-Side Row Model — Enterprise.** Проба S1b: unknown row count, reset при sort, отмена устаревших блоков, truncated |
| Apache ECharts | 6.1.0 | Apache-2.0 | |
| TanStack Query / Router | 5.102.8 / 1.170.35 | MIT | |
| CodeMirror 6 | gate S7a | MIT | Monaco отклонён как тяжёлый |
| openapi-typescript | 7.13.x | MIT | Точный product pin — S5a; toolchain spike не включал пакет |
| Playwright | 1.63.0 | Apache-2.0 | |
| Northwind PG | `pthom/northwind_psql`, закреплённый коммит + sha256 | Ms-PL | **Не хранится в репо и в CI-артефактах**: скрипт `env/northwind_fetch.py` скачивает по пину и ставит `env/NORTHWIND_LICENSE.md`; происхождение данных — оригинальный Microsoft Northwind |
| Postgres.app | PostgreSQL 16.15, macOS 10.15+ | BSD-style | iMac macOS 13 Intel поддерживается |
| EDB installer | PostgreSQL 16.15 Windows x64 | PostgreSQL | Служба Windows для разработки |

## Журнал
- 2026-11-06 — S15: строка PostgreSQL приведена к факту S13d. CI-матрицы 16/17/18 нет: workflow гоняют сервис `postgres:16`, а 17 и 18 проверяются на локальных кластерах `env/pg_matrix.py` (iMac — весь API-набор, Windows — executor-тесты); в CI идёт только статический `tests/test_s13_pg_matrix.py`.
- 2026-10-26 — S12: лицензия pglast исправлена с BSD на GPL-3.0-or-later по `License-Expression` wheel 8.4; BSD — лицензия libpg_query внутри пакета. Утверждённая license policy допускает pglast и LGPL psycopg только при установке владельцем на своей инфраструктуре; передача сборки третьим лицам — новое решение (`docs/LICENSES.md`).
- 2026-09-24 — S2c1, D9: AEAD library для envelope секретов — `pycryptodomex==3.23.0` (exact pin в `api/pyproject.toml` и `api/uv.lock`). `cryptography` 49.0.0+ не публикует wheel для Intel macOS (проект wheel-only, iMac — Intel), а 48.0.1 несёт три advisories (GHSA-m2h6-j472-rp4c, GHSA-jwv3-5hgf-82ww, GHSA-g6cj-pr64-35w5 — X.509/PKCS7, не AES-GCM); pycryptodomex 3.23.0 — abi3 wheels для win_amd64 и macOS x86_64/universal2, без зависимостей и известных advisories.
- 2026-09-12 — S1c: toolchain snapshot закреплён, выбран TypeScript 6.0.3 и `argon2-cffi-bindings==25.1.0`. По evidence S1b ADR-C2 поднят 2→4, ADR-C5 2→5, Custom axis B 89→114; оба kill-порога пройдены, GO на S2a. После повышения S14a до L остаётся 21 слайс: прогноз 35–59 рабочих дней с резервом.
- 2026-09-10 — v2: матрица C1–C9, knockout K1/K2, стек проверен по официальным источникам.
- 2026-09-10 — v3 по sol (проход 3): две оси оценки Custom; C3 → 5, C6 → 2; K1/K2 переформулированы как ограничения владельца; Python зафиксирован 3.13; Node 24 без апгрейда до RC; AG Grid и TS/Vite — пробы S1b; LGPL и Ms-PL — юридические пометки; kill-criteria по оси B.
