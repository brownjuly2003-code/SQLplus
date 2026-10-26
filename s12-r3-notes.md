# S12 — заметки к R3: ошибки `GET /runs/{trace_id}`, пустой `409` publish

Срез 2026-10-26 поверх `1d616c3`, без MyFlow. Обе заметки записаны в HANDOFF
к R3-ревью S12 при закрытии находок 6 и 9 ревью
[s12-review-2026-10-24.md](s12-review-2026-10-24.md).

- [x] Перечень ошибок `GET /runs/{trace_id}` привести к тому, что endpoint
      может вернуть.
- [x] Пустой список links в `409` publish — свой текст редактора.
- [x] Убрать устаревший `403` чужого trace из `docs/specs/admin.md`.

## Ошибки `GET /runs/{trace_id}`

`Op` и `API.md` называли `403 denied`, а guard принимает все три роли:
недостижимо. Status stage отвечает `400 invalid_request` на любой query
string до поиска trace, а `400` в перечне не было. Теперь перечень —
`400 invalid_request`, `401 unauthenticated`, `404 not_found`,
`503 service_unavailable` в `routes/run.py`, OpenAPI
(`web/src/api/generated.ts`) и обеих таблицах `API.md`. Поведение не менялось.

`docs/specs/admin.md` (требование и scenario SEC-S10-02) и
`docs/SPECS_INDEX.md` ещё писали, что чужой trace даёт `403 denied`. Код,
`SECURITY.md` SEC-S10-02 и `API.md` уже говорят `404 not_found`, как
неизвестный ([s12-review-docs.md](s12-review-docs.md)); спецификация
исправлена под них.

## Пустой `409` publish

С находкой 6 ([s12-link-target-acl.md](s12-link-target-acl.md)) `409`
publish называет только reports, которые видит publisher, и список может быть
пустым. Редактор при этом писал «Проверьте перечисленные отчёты» без списка.

Решение принял оркестратор: при `publication.incompatible_contract` без
безопасных slugs редактор показывает
`publication.incompatible_contract_hidden` — «Публикация отклонена: новый
контракт несовместим со связями из отчётов, которые вам недоступны.
Обратитесь к администратору.» Список не рисуется. Небезопасный slug
по-прежнему отбрасывается; если отброшены все, текст тот же, что у пустого
списка.

- `web/src/pages/authoring.tsx`: разбор `details.links` вынесен в
  `incompatibleSlugs`, текст и список считаются из одного результата.
- `web/src/lib/messages.ts`: ключ и текст.
- `docs/SCREENS.md`: строка ключа; `docs/specs/publication.md`: требование и
  scenario S7a4.

## Тесты

- `web/tests/authoring-publish.spec.ts`, новый тест: sealed revision, два
  `409` publish через route — пустой список даёт новый текст без списка;
  список с `orders_x` и `<b>x</b>` — прежний текст и только `orders_x`;
  статус остаётся draft.
- `api/tests/test_run_s3b4.py`: query string на свой trace и на неизвестный —
  `400 invalid_request`.

## Проверки 2026-10-26

- На iMac, новый браузерный тест и тест UX-3 step 5
  (`report-drill-acceptance.spec.ts`, прежний `409` со списком) — 2 passed.
  RED на HEAD: `authoring.tsx` из HEAD не показывает новый ключ, новый тест
  падает.
- Мутации редактора — каждую убивает новый тест, UX-3 step 5 при этом
  проходит: пустой список даёт прежний текст; пустой список рисуется; slug
  не проверяется регуляркой.
- `test_run_s3b4.py`, `test_openapi_diff.py`, `test_endpoint_stubs.py` —
  110 passed. Мутации: status stage пропускает query string — падает новый
  случай; `Op` снова с `403` и без `400` — `test_openapi_diff.py` видит
  расхождение с `API.md`. RED на HEAD нет: поведение не менялось.
- Все `authoring*.spec.ts`, `xss-corpus.spec.ts` и UX-3 step 5 — 146 passed
  за 11,3 мин.
- Весь API-набор на iMac — 1823 passed и 1 skipped за 454 с; число прежнее:
  случай query string добавлен в существующий тест.
- Windows: `tools/web_gate.py static` (tsc, Prettier, OpenAPI) чист;
  корневой `tests/` — 255 passed и 1 skipped; `ruff format --check` и
  `ruff check` (0.15.22) чисты; `git diff --check` чист.
