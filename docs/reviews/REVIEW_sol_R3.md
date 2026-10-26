# R3 S12 — проверка безопасности, codex gpt-6.1-sol (effort high, профиль cw), 2026-10-26

Запрос — [REVIEW_sol_R3_prompt.md](REVIEW_sol_R3_prompt.md): диапазон `c568338..151a74f`, код `api/src`, `web/src`, supply-скрипты и workflow; threat model `docs/SECURITY.md`. Ответ ниже без правок. Решения — [s12-r3-review.md](../../s12-r3-review.md).

---

## Вердикт

High не выявлено. Подтверждённых находок: **high — 0, medium — 0, low — 0**.

## Находки

Новых уязвимостей с подтверждённым сценарием эксплуатации не обнаружено. Ранее закрытые проблемы повторно не учитывались.

Результат основан на статическом чтении диапазона `c568338..151a74f` и связанных контрактов. Тесты, серверы, БД и сетевые запросы не запускались; файлы не изменялись.

## CSV formula guard

**Отсутствие TAB/CR само по себе не считаю подтверждённой находкой; severity не назначаю.**

В `api/src/sqlplus/execution/stream.py:330` apostrophe добавляется только перед `=`, `+`, `-`, `@`. Поэтому значения вроде `\t=...` и `\r=...` проходят без этого префикса. Код соответствует документированному контракту `docs/API.md:796`.

Однако список опасных символов OWASP сам по себе не доказывает выполнение формулы конкретным импортёром. CR корректно помещается внутрь quoted field, кавычки удваиваются (`api/src/sqlplus/execution/stream.py:337`); разрыв CSV-записи этим путём не подтверждён. При этом CSV quoting само по себе от выполнения формул не защищает.

Остаётся **гипотеза**: Author помещает такую строку в видимую ячейку отчёта, Viewer с `can_export` скачивает CSV, а используемый табличный редактор удаляет ведущий TAB/CR и выполняет оставшуюся формулу. Если это воспроизводится в поддерживаемом редакторе, оценка — **medium**. Такой риск явно не принят в `docs/SECURITY.md`; разумное усиление — расширить guard и проверить его на фактических импортёрах.

## Проверено без находок

- Авторизация и ACL: admin-эндпоинты, независимые права публикации и экспорта, доступ к connections, IDOR revisions/runs/drill, порядок проверок перед побочными эффектами.
- Sessions и reset links: разбор cookie, CSRF, отзыв sessions, деактивация, смена роли и пароля, reset epoch, блокировки при конкурентных изменениях.
- SQL и target PostgreSQL: согласованность разбора и binding, SELECT-only проверки, wrapper, masking, read-only transaction, очистка pooled connections — с учётом принятого доверия к Author и target role.
- Секреты и extensions: write-only DTO, шифрование и AAD, ограничения env references, смена endpoint/origin; доступного исходящего extension-вызова с token не обнаружено.
- Disclosure: ошибки target, trace ownership, логи, NDJSON/CSV, PII masking, журнал запусков и retention.
- Web: текстовый вывод серверных данных, allowlist `message_key`, redirects, reset fragment, очистка кэшей, экспорт и динамические стили.
- HTTP и конфигурация: cache headers, CSP, CORS, canonical origin, TLS и безопасные ошибки конфигурации.
- Supply chain: CI workflow, обработка lock-файлов, supply scripts и Vite configuration; подтверждённого пути выполнения PR-данных с доступом к секретам не найдено.
