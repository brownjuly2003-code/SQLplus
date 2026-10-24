# S10 — общая функциональная приёмка

Срез 2026-10-23 поверх WIP S10, без commit/push и MyFlow.
Предыдущий срез: [реестр расширений UI](s10-extensions-ui.md).
Функциональный DoD S10 из plan.md подтверждён; X1 остаётся отдельным треком.

## Изменения

- Добавлен `web/tests/admin-acceptance.spec.ts`, без изменения продукта.
- Admin через UI создаёт viewer и подключение. Через API тест подготавливает
  ACL и опубликованный отчёт `SELECT 42::integer AS answer` на этом подключении.
- Включённое расширение без адаптера отвечает на HTTP ask: 503,
  `extension_unavailable`, `reason=unreachable`,
  `message_key=extension.adapter_unavailable`.
- Затем новый viewer входит через UI и открывает отчёт. До открытия журнал
  пользователя пуст; таблица показывает 42, run — succeeded/complete.
  Admin находит тот же Trace ID и проверяет пользователя, отчёт, подключение
  в отдельных столбцах, затем открывает карточку с полным Trace ID.
- Cleanup снимает свой отчёт с публикации, удаляет своё расширение,
  отключает созданные подключение и пользователя. Fixture БД одноразовая.
- Спецификация admin, README и plan обновлены по фактическим доказательствам.

## Матрица DoD

| Критерий | Свежая проверка |
| --- | --- |
| Создание viewer/подключения и первый запуск в журнале | admin-acceptance.spec.ts |
| Author: admin UI/API 403, скрытый пункт меню | admin-users/connections/runs/extensions.spec.ts |
| Журнал показывает timeout и aborted от reaper | admin-runs.spec.ts, real runtime outcomes |
| Disabled расширение скрывает «Спросить» | extensions-discovery.spec.ts, admin-extensions.spec.ts |
| Enabled без адаптера → 503, SQL UI продолжает работать | admin-acceptance.spec.ts |

## Проверки

- Сквозной тест: **1 passed**, 12.4 с, Playwright exit 0,
  `SQLPLUS_S10_EXIT=0`; `.tmp/s10-acceptance-4.log`.
  Четвёртый запуск с учётом двух остановок до теста (TypeScript и обработка
  stderr при вызове runner внутри текущего PowerShell) и неверной подготовки
  скопированного черновика. Финальная подготовка самостоятельная.
- Общая регрессия: **48 passed**, 1.8 мин, exit 0 и completion marker 0;
  `.tmp/s10-acceptance-regression.log`. Набор: admin-users, admin-connections,
  admin-runs, admin-retention, admin-extensions, extensions-discovery.
- `python tools/web_gate.py static`: **exit 0**, TypeScript, Prettier и
  OpenAPI types; `.tmp/s10-acceptance-static-verified.log`.
- `uv run --project api --frozen python -m pytest -q
  tests/test_specs_coverage.py tests/test_api_index.py`: **17 passed**, exit 0.
- `git diff --check`: exit 0. Предупреждения Git о CRLF не являются ошибками.
- На iMac runner остановил свой PG16; PG14 listener не менялся.
  Запускать runner отдельным `powershell.exe -NoProfile -File`, не через `&`
  с перенаправлением stderr в текущем shell: Vite warning прерывает такой вызов.

## Границы и следующий этап

- Ask проверен через HTTP из браузерного request context, а не через форму:
  X1 transport, форма вопроса и save-to-draft ещё не реализованы.
- Полный API/browser набор продукта не запускался. Этот срез подтверждает
  функциональный DoD S10 и относящуюся к нему регрессию, не весь релиз.
- Следующий серийный этап по plan.md — S12. Перед ним прочитать его требования
  и состояние репозитория; существующий WIP сохранён без commit/push.
