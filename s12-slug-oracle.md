# S12 — slug oracle viewer (находка 7 ревью 2026-10-24)

Срез 2026-10-26 поверх `f20a21f`, без MyFlow. Находка —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md).

- [x] Решить: одинаковый ответ viewer или residual.
- [x] Исправить `GET /api/v1/reports/{slug}` и тесты, показать RED и мутацию.
- [x] Привести спецификации, `API.md` и `SECURITY.md` к коду.

## Находка

`get_report` (`api/src/sqlplus/routes/catalog.py`) отвечал `404 not_found`,
когда строки report нет, и `403 denied`, когда нет права. Viewer по разнице
ответов перебирал slugs и узнавал, какие reports существуют, хотя открыть их
не мог. Run того же slug отвечает одним `403 denied` на все три отказа
(`docs/specs/execution.md`), а сценарий S12-WEB-01 в `docs/specs/ui-shell.md`
закреплял `404` для неизвестного report от имени viewer.

## Решение

Решение принял оркестратор: одинаковый ответ viewer, а не residual.

- Viewer на неизвестный slug получает тот же `403 denied`, что на
  unpublished report и на published report без `can_view`. Конверт тот же,
  кроме `trace_id`.
- Author и admin сохраняют `404 not_found`. Author узнаёт занятый slug и по
  `409 conflict` create, admin видит весь каталог: одинаковый ответ им ничего
  не скрыл бы, а честный `404` нужен редактору. Это записано в `SECURITY.md`
  §9.
- В браузере viewer на `/r/<slug>` с неизвестным slug теперь попадает на
  `/403` «Недостаточно прав», как на закрытый report, а не на «Страница не
  найдена»: loader report уже переводит `403 denied` на `/403`. Адрес с
  недопустимым slug (`/r/not.exists`) отклоняется до запроса к API, а
  редактор работает от имени author, поэтому браузерные тесты не меняются.

## Исправление

- `api/src/sqlplus/routes/catalog.py`, `get_report`: при отсутствии строки
  viewer получает `access_denied()`, остальные роли — `404`.
- `docs/specs/catalog.md`: requirement и scenario SEC-S4A-05.
- `docs/specs/ui-shell.md`, scenario S12-WEB-01: неизвестный report от
  имени viewer — `403 denied`.
- `docs/API.md`, раздел Catalog: строка `GET /api/v1/reports/{slug}`.
- `docs/SCREENS.md` §10: viewer на неизвестный slug видит Forbidden page.
- `docs/SECURITY.md`: строка SEC-S4A-05 в §7.5 и строка в §9.
- `docs/SPECS_INDEX.md`: строка покрытия SEC-S4A-05;
  `tests/test_specs_coverage.py`: во вселенной SEC 70 ID вместо 69.

## Тесты

- `api/tests/test_authoring_s4a_create.py::test_report_view_guards_draft_and_projects_published_revision`:
  второй author получает `404` на неизвестный slug; viewer получает `403` на
  неизвестный slug, unpublished report и published report без `can_view`, и
  конверты совпадают, кроме `trace_id`.
- `api/tests/test_web_profile_s12.py`: неизвестный report от имени viewer —
  `403`.
- `web/tests/foundation.spec.ts`, тест result pages: viewer на
  `/r/s12_missing_report` попадает на `/403` «Недостаточно прав».

## Проверки 2026-10-26

- RED на iMac, клон с `catalog.py` из HEAD и новыми тестами: 3 failed —
  `{'unknown report': 404} != {'unknown report': 403}` в обоих тестах
  web-профиля и `404` вместо `403` у viewer в тесте S4a.
- GREEN на iMac: те же 3 теста — 3 passed.
- Мутация в клоне: `403 denied` на неизвестный slug для всех ролей —
  красный тест S4a (`assert 403 == 404` у второго author).
- Весь API-набор на iMac — 1793 passed и 1 skipped, exit 0, 384 с.
- Браузер на iMac, `foundation.spec.ts:392`: исправление — 1 passed;
  клон с `catalog.py` из HEAD — 1 failed, адрес остаётся
  `/r/s12_missing_report` вместо `/403`.
- Windows: `ruff format --check` и `ruff check` изменённых `.py` (ruff
  0.15.22) — чисто, корневой `tests/` — 255 passed и 1 skipped,
  `git diff --check` чисто.

## Границы

- Список reports (`GET /api/v1/reports`) фильтруется по ACL и slug не
  раскрывает (SEC-S4A-01). Endpoints author (`draft`, `acl`, `revisions`)
  viewer отклоняет guard роли до поиска строки.
- Время ответа на неизвестный и на закрытый slug не измерялось: оба пути —
  один SELECT по индексу slug.
