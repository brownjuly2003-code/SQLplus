# S12 — links без ACL цели (находка 6 ревью 2026-10-24)

Срез 2026-10-26 поверх `43baf17`, без MyFlow. Находка —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md).

- [x] Решить, что значит «автор видит цель» и где это проверять.
- [x] Исправить PUT draft, seal и ответ publish `409`, показать RED и мутации.
- [x] Привести `API.md`, спецификацию и `SECURITY.md` к коду.

## Находка

Links не проверяли ACL автора на цель:

- `PUT draft` принимал любой существующий `target_report_id`, а неизвестный
  отклонял через FK с `400`. По разнице `400` и `200` автор узнавал, какие id
  report существуют.
- Seal (`report_seal.py`, `_validate_links`) отвечал `409` на неизвестную,
  неопубликованную цель и цель с другим hash. Для опубликованной цели без
  права он сравнивал mapping с её параметрами: `400` на чужое имя параметра и
  `201` на верное раскрывали публикацию и имена параметров невидимого report.
- Revision с link на чужой report блокирует его publish с новым contract
  (SEC-S4B-04), а ответ publish `409` называл slug и trigger column источников,
  которых publisher не видит (`report_publish.py`).

## Решение

Решение принял оркестратор.

- Автор видит report так же, как `GET report` и каталог: с `can_edit` в любом
  состоянии, с `can_view` — опубликованный. Это и есть набор, который
  предлагает picker целей. Правило — `sees_report` в
  `api/src/sqlplus/report_access.py`.
- `PUT draft` проверяет только новые цели — id, которых нет среди links
  сохранённого draft. Неизвестный id и невидимый report дают один
  `400 invalid_request`. Цель, уже сохранённая в draft, остаётся после потери
  права: иначе отзыв ACL блокировал бы любое сохранение draft, а id этой цели
  автор и так видит в `GET draft`.
- Seal отвечает невидимой цели тем же `409 conflict`, что неизвестной,
  неопубликованной или с другим hash. Mapping с параметрами цели сравнивается
  только после этого.
- Ответ publish `409` называет только reports, которые видит publisher.
  Невидимый report блокирует publish так же, список может быть пустым.
- Preview и rollback переносят в draft уже сохранённые links и новых целей не
  принимают, поэтому проверки не требуют; seal всё равно проверяет каждую.

## Исправление

- `api/src/sqlplus/report_access.py`: `sees_report(alias)` — SQL-условие
  видимости report.
- `api/src/sqlplus/routes/authoring.py`, `put_draft`: проверка новых целей.
- `api/src/sqlplus/report_seal.py`, `_validate_links`: цель ищется только
  среди видимых.
- `api/src/sqlplus/report_publish.py`: в `details.links` — только видимые.
- `docs/API.md`: строка `target_report_id` в `LinkSpec`, абзац о проверке
  цели, абзац о `409` publish.
- `docs/specs/publication.md`: requirement и scenario SEC-S4B-07; в
  requirement о несовместимом contract — только видимые slugs.
- `docs/SECURITY.md`: строка SEC-S4B-07 в §7.6 и строка в §9.
- `docs/SPECS_INDEX.md`: строка покрытия SEC-S4B-07;
  `tests/test_specs_coverage.py`: во вселенной SEC 71 ID.

## Тесты

`api/tests/test_link_target_acl_s12.py`, три теста:

- PUT draft: неизвестный id, published цель без ACL и цель с `can_view`, но
  без публикации, — одинаковый `400`, draft не изменён; цель по `can_edit` без
  публикации — `200`; после отзыва права сохранённая цель остаётся (`200`), а
  новая рядом с ней — снова `400`.
- Seal: stale hash — `409`; неверное имя параметра у видимой цели — `400`;
  после отзыва права та же draft — `409` с тем же конвертом, что stale hash,
  и с верным mapping тоже; revision не создана; после возврата права — `201`.
- Publish: из двух источников со stale link publisher видит один — `409`
  называет только его; без права на оба — `409` с пустым списком; публикация
  и events не изменены.

Фикстуры четырёх прежних тестов создавали цель link прямым INSERT без ACL у
автора. Под новый контракт автор получает на неё `can_edit` или `can_view`,
как дал бы create: `test_authoring_s4a_create.py` (save draft),
`test_authoring_s4b_seal.py` (имена mapping), `test_preview_s4a.py` (links при
preview), `test_authoring_s4b_publish.py` (`can_view` на source). Без этого
они падали: `400` вместо `200` и `409` вместо `400`.

## Проверки 2026-10-26

- RED на HEAD (`43baf17`): три новых теста упали, ответы по месту — `200`
  вместо `400`, `400` вместо `409`, лишний slug в `details.links`.
- Мутации — по прогону нового файла на копии дерева, все пять убиты:
  - PUT без проверки числа видимых целей — `200` вместо `400`;
  - PUT проверяет и сохранённые цели — `400` на повторное сохранение;
  - seal ищет цель без условия видимости — `400` вместо `409`;
  - publish не фильтрует `details.links` — лишний slug;
  - `sees_report` без `can_edit` — `400` на цель по `can_edit`.
- Focused на iMac: новый файл и восемь файлов с links, publish и preview — 50
  passed.
- Весь API-набор на iMac — 1796 passed и 1 skipped за 385 с.
- Браузер на iMac: `authoring-links.spec.ts`,
  `authoring-links-acceptance.spec.ts`, `report-drill-acceptance.spec.ts`,
  `disclosure-browser.spec.ts`, `xss-corpus.spec.ts` — 51 passed.
- Windows: корневой `tests/` — 255 passed и 1 skipped; `ruff format --check` и
  `ruff check` (0.15.22) по изменённым модулям и тестам чисты;
  `git diff --check` чист. Файлов `web/` срез не меняет, OpenAPI не изменился.

## Границы

- Author, который видит target, по-прежнему может сослаться на него и тем
  заблокировать publish несовместимого contract target (SEC-S4B-04). Publisher
  без доступа к source видит `409` без slug. Это записано в `SECURITY.md` §9.
- При пустом списке редактор показывает «Проверьте перечисленные отчёты» без
  перечня. Отдельное сообщение для такого случая не добавлялось — пункт для
  R3.
- История, diff и экспорт ревизий (`revision_git.py`) по-прежнему показывают
  slug цели сохранённого link после потери права на неё: link создал автор,
  который эту цель видел.
- Права проверяются на момент запроса. Отзыв права между PUT и seal ловит
  seal, после seal — drill, который проверяет `can_view` читателя.
