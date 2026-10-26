# S12 — license policy поставки (S12-SUPPLY-01, SEC-S10-06)

Срез 2026-10-26 поверх `f9dda34`, без MyFlow. Повод — остаток DoD S12:
license policy ждала решения владельца, и 2026-10-26 Юля передала это
решение оркестратору.

- [x] Выбрать модель поставки и правила допуска.
- [x] Зафиксировать тестами схему политики v2 до реализации в `supply_check.py`.
- [x] Утвердить `policy.json` и применить к снимку в workflow и `ci_local.py`.

## Решение

Решение принял оркестратор по поручению владельца.

- Модель поставки v1 — установка владельцем на своей инфраструктуре (S14a,
  чистая установка S15 на iMac); сборка, wheel или образ третьим лицам не
  передаются. При ней GPL-3.0-or-later у pglast и LGPL-3.0-only у psycopg
  условий не добавляют: GPL-3.0 действует при передаче копий, а не при работе
  пользователей через сеть. Замена pglast — первой линии AST-проверки SQL
  (S3a) — ради другой модели поставки не рассматривалась.
- Общий список — permissive licenses, которые требуют не больше notice, и
  только встречающиеся в снимке (`ISC` в api не нужен ни одному пакету и
  убран). Copyleft и лицензии не для кода — MPL-2.0, OFL-1.1, CC-BY-4.0,
  GPL, LGPL — только у названных пакетов: новая GPL- или MPL-зависимость не
  пройдёт молча из-за того, что такая лицензия уже есть у pglast или axe-core.
- 7 Python-пакетов без `License-Expression` в metadata (colorama, h11,
  pluggy, psutil, pycryptodomex, sqlalchemy, tzdata) получили записи
  `reviewed` по файлу license в wheel из `api/.venv` с точной версией.
- Схема v2 в `tools/supply_check.py`, а не правка `python-licenses.json`:
  снимок хранит upstream metadata как есть, ручной вывод живёт в политике.
  Версия 1 работает как раньше.
- Запись `packages` или `reviewed`, которой ничего не соответствует, — FAIL,
  как stale-запись allowlist secret scan. Поэтому запись с неизвестной
  экосистемой отдельной проверки не требует: она не совпадёт ни с чем.
- Job `verify` в `supply-snapshot.yml` переведён с `windows-latest` на
  `ubuntu-latest`: Actions private-репо исчерпан, а `ci_local.py` job'ы
  `windows-latest` не выполняет, и license gate не шёл бы нигде. Шаги job —
  только Python, PowerShell не нужен. `fresh-audit` остаётся на Windows
  (`npm.cmd` и PowerShell) и тоже применяет политику к свежему web SBOM.
- ADR-001 называл pglast BSD; по `License-Expression` wheel 8.4 исправлено
  на GPL-3.0-or-later.

## Результат на снимке

`python tools/supply_check.py --snapshot docs/security/s12-supply --license-policy docs/security/s12-licenses/policy.json`
— `PASS web=522 api=40 license-policy=PASS`. Проба удалением показала, что
каждая из 20 записей `packages` и 7 `reviewed` нужна: без любой из них —
FAIL. Runtime web bundle (122 компонента без флага `dev` в npm lock) — только
permissive и OFL-1.1 у шрифта; MPL-2.0 и CC-BY-4.0 — у dev-инструментов.

## Тесты

`tests/test_supply_check.py` — 44 новых CLI-случая, всего 91: запись
`packages` допускает только своё имя, экосистему и выражение; неиспользуемая
запись четырёх видов; `reviewed` даёт выражение только пакету с `null` в
metadata и точной версией, не обходит общий список и не перекрывает
metadata; 22 некорректные схемы v2 и `{}` вместо списка. Значения из
политики и снимка в вывод не попадают.

RED: на `f9dda34` 29 из 44 случаев падали — все, что ждут PASS для v2.
Остальные 15 ждут FAIL и проходили и до реализации; их держат 17 мутаций,
каждая компилируется, отличается от исходника и убита: лишнее и пустое поле
записи, не список, повтор `packages` и `reviewed`, лишнее поле политики, тип
version, запись без имени, экосистемы или выражения, избыточная запись как
использованная, неиспользуемые `packages` и `reviewed`, `reviewed` поверх
metadata и без версии, `reviewed` в обход списка, web по списку api.
Windows — 91 passed, с `test_supply_pins.py` — 104; Ruff 0.15.22 и
actionlint 1.7.12 — exit 0. `ci_local.py` — job `supply-snapshot/verify` и
`secret-scan/scan` PASS, verdict INCOMPLETE: `fresh-audit` идёт на
`windows-latest`, раннер его не выполняет. Его изменённый шаг проверен
вручную: свежий `npm sbom --package-lock-only` (npm 11.19.0) с сохранёнными
остальными файлами снимка — `license-policy=PASS`.

## Граница

Закрыты утверждение license policy в S12-SUPPLY-01 и SEC-S10-06 на
локальном gate: job `verify` гоняет violating fixtures и применяет политику
к снимку проекта. Открыты provenance artifacts и notices поставки (S14a),
запуск workflow на GitHub и решение для передачи сборки третьим лицам.
