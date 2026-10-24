# S10 — retention API

Срез 2026-10-23: реализован `POST /api/v1/admin/retention/purge`.
Изменения локальные, вместе с прежними S10 users/connections/runs.
Commit/push и MyFlow не выполнялись.

## Поведение

- Session → CSRF → admin; строгий JSON, неизвестные поля/query отвергаются.
- `entity=run|session`, `batch_size=1..10000` (1000 по умолчанию),
  `dry_run=false` по умолчанию. Cutoff вычисляется один раз из keep_days.
- Run: только terminal с finished_at строго меньше cutoff. Session:
  LEAST(expires_at, idle_expires_at) строго меньше cutoff. Revoke срок не меняет.
- Один пакет за запрос; real batch блокирует выбранные строки с SKIP LOCKED.
  Dry-run не удаляет и не блокирует. matched ограничен размером пакета;
  has_more учитывает оставшиеся eligible строки, включая заблокированные.
- Отсутствующая retention_policy возвращает 503 без удаления.
- История и ревизии не затрагиваются. OpenAPI и generated.ts обновлены.

## Проверки

- `api/tests/test_retention_s10.py`: 13 тестов, PostgreSQL на iMac.
  Пакеты, dry-run, точная граница, running, effective expiry и revoke,
  guard, invalid body, отсутствующая/изменённая политика, SKIP LOCKED,
  terminal statuses и сохранность revision/column rows.
- Windows: `python tools/web_gate.py static` — exit 0 (typecheck,
  Prettier, api:check); scoped Ruff — exit 0.
- iMac: `pytest -q tests/test_retention_s10.py tests/test_openapi_diff.py
  tests/test_endpoint_stubs.py ../tests` — **305 passed, 1 skipped**,
  78.71 с, `SQLPLUS_S10_EXIT=0`. Runner остановил свой PG16;
  PG14 listener не менялся. Полный API-набор не запускался.
- Лимит: выполнено пять запусков retention-набора, включая red phase.
  Первые два — red и исправление фикстур; третий — 12 retention tests passed,
  упал старый счётчик заглушек; четвёртый — 304 passed, 1 skipped,
  ошибка error_class новой фикстуры. Исправлены только данные фикстуры.

## Следующий шаг

- UI очистки на `/admin/runs`: explicit dry-run, отдельное подтверждение
  реального пакета; has_more требует нового действия пользователя.
- Затем extensions и общий DoD S10. Автоматический purge по расписанию — S13.
- Браузерные тесты в этом серверном срезе не запускались.
- Предыдущая передача: [s10-runs-ui.md](s10-runs-ui.md).
