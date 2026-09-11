# Независимое архитектурное мнение по проекту SQLplus

Ты — архитектор-ревьюер с альтернативной точкой зрения. Read-only: ничего не создавай и не меняй. Ответ в stdout, markdown, по-русски, идентификаторы как есть. Веб недоступен — опирайся на файлы и свои знания, неуверенное помечай «проверить».

## Прочитай

- `D:/SQLplus/archive/task.txt` — исходная идея.
- `D:/SQLplus/archive/astra.md` — ресёрч готовых решений (Metabase, SQLPage, Appsmith, Superset, …) с датированным снимком GitHub.
- `D:/SQLplus/docs/ARCHITECTURE.md` — текущее решение: SQLPage v0.46.1 как единственный runtime + схема `assist` в PostgreSQL, страница-на-отчёт, Metabase как kill-switch.
- `D:/SQLplus/plan.md` — план слайсов.
- `D:/SQLplus/docs/REVIEW_sol.md` — два прохода ревью другой моделью (codex sol).
- `D:/SQLplus/answers.txt` — ответы владельца на вопросы.
- `D:/NL_SQL_new/README.md`, `D:/NL_SQL_new/docs/project-status.md`, `D:/NL_SQL_new/docs/architecture/` — соседний проект владельца, с которым SQLplus позже должен слиться.
- `D:/NL_SQL_new/src/nl_sql_proof/application/query_execution.py` и `adapters/postgresql_executor.py` — контракт governed-исполнителя.

## Новые вводные, которых не было при принятии текущего решения

1. SQLplus — и продукт (владелец видел похожий инструмент на прошлой работе и видит в нём ценность), и внутренний инструмент. Позже он должен **слиться с NL_SQL_new** — Python 3.13 runtime «естественный язык → типизированное намерение → политики → governed-выполнение в PostgreSQL → Evidence Envelope». У NL_SQL_new нет REST/UI.
2. **Интерфейс должен быть современным, «на острие»** — это явное требование владельца.
3. PostgreSQL 16+. Аутентификация паролями (IdP нет). Тестовая база — Northwind (она же уже используется в NL_SQL_new как trust pack).
4. Владелец — senior data analyst / data engineer, сильные стороны SQL и Python, не фронтендер; пишет код с ИИ-ассистентами.
5. Docker на рабочей Windows-машине запрещён (тормозит). Есть iMac (macOS 13, Intel i5, 8 ГБ, без docker/brew/postgres) для экспериментов.
6. Нужен план «почти до продакшена», без работы «для галочки»; архитектура важнее скорости.

## Вопросы

**Q1. Вердикт.** С учётом вводных 1–2 какой runtime правильный:
(A) SQLPage как весь runtime (текущее решение);
(B) Python-backend (FastAPI) с control plane `assist`, переиспользующий governed-исполнитель NL_SQL_new, + современный React/TypeScript-фронтенд (AG Grid / TanStack Table, shadcn/ui, ECharts);
(C) Metabase;
(D) другой вариант.
Один вердикт с аргументами. Отдельно оцени: ломает ли требование «слияние с NL_SQL_new» вариант A, и как именно.

**Q2. Шов с NL_SQL_new.** Если B: что из NL_SQL_new переиспользовать как есть (executor, budget, evidence envelope, policy preflight), что SQLplus должен добавить (каталог отчётов, drill-граф, UI), и где граница модулей. Какие противоречия между моделью `assist` в ARCHITECTURE.md и моделями NL_SQL_new (identity, policy, governed request) ты видишь.

**Q3. Что упущено.** Что в ARCHITECTURE.md и plan.md неверно или отсутствует с учётом новых вводных (не повторяй то, что уже нашёл codex в REVIEW_sol.md).

**Q4. Фронтенд «на острие», но без фронтендера.** Конкретный стек и почему он сопровождаем SQL/Python-человеком с ИИ-ассистентом; чего избегать.

**Q5. Среда проверки без Docker.** Как организовать PostgreSQL 16 для экспериментов: нативный PostgreSQL на Windows как сервис, Postgres.app/Homebrew на iMac 8 ГБ, или иное. Что выбрать и почему.

## Формат

`## Вердикт` (≤10 строк) · `## Шов с NL_SQL_new` · `## Упущено` (нумерованный список, severity) · `## Фронтенд` · `## Среда` · `## Риски top-5`. Без пересказа документов, без кода.
