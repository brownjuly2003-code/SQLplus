# Лицензии зависимостей SQLplus

Срез S12, 2026-10-23. Это инвентаризация объявленных upstream лицензий,
а не утверждённая политика допуска или заключение об условиях дистрибуции.

Источники: [web SBOM](security/s12-supply/web.cdx.json) — license metadata
из npm lock; [Python metadata](security/s12-supply/python-licenses.json) —
PyPI JSON для каждой из 40 точных версий uv.lock. Все 522 web-компонента
имеют license metadata. Для Python сохранены SPDX expression, classifiers
и legacy license field; пустой expression не подменяется предположением.

| Компоненты | Объявленная лицензия | Открытая проверка |
|---|---|---|
| pglast 8.4 | GPL-3.0-or-later | Условия распространения приложения вместе с библиотекой; решение для выбранной модели поставки |
| psycopg / psycopg-binary 3.3.5, psycopg-pool 3.3.1 | LGPL-3.0-only | Условия поставки binary wheel и включённых native libraries; ранее отмечено в ADR-001 |
| @axe-core/playwright и другие web dependencies | MPL-2.0 (26 компонентов в SBOM) | Состав реально распространяемого продукта, notices и условия на изменённые файлы |
| @fontsource-variable/golos-text | OFL-1.1 | Сохранение font license/notices в поставке |
| caniuse-lite 1.0.30001814 | CC-BY-4.0 | Требуемая атрибуция при включении в поставку |

Остальные объявленные web licenses: MIT, BSD-2/3-Clause, Apache-2.0, ISC,
0BSD, BlueOak-1.0.0, Python-2.0, Unlicense, MIT OR CC0-1.0.
Полная частотная таблица — [verification.json](security/s12-supply/verification.json).

Не закрыты: утверждение license policy, проверка текстов лицензий из
дистрибутивов и bundled native dependencies, notices для итоговой поставки,
автоматический CI gate с утверждённой policy. Офлайн-проверка наличия metadata
и соответствия lock уже реализована с отрицательными fixtures:
`python tools/supply_check.py --snapshot docs/security/s12-supply`.
Без дополнительного параметра она не оценивает условия допуска лицензий.
Поэтому SEC-S10-06 и S12-SUPPLY-01 не отмечены завершёнными.

## Проверка явно заданной политики

`python tools/supply_check.py --snapshot docs/security/s12-supply --license-policy policy.json`
сначала проверяет целостность снимка и отсутствие advisories, затем лицензии.
Пример формата ниже предназначен для тестового набора с MIT; он не является
утверждённой политикой SQLplus и не разрешает текущую поставку:

```json
{"version": 1, "web": ["MIT"], "api": ["MIT"]}
```

Файл содержит ровно эти три поля; версия — integer 1, `web` и `api` — списки
непустых строк. Пустой список запрещает все лицензии соответствующей экосистемы.
Сопоставление точное, с учётом регистра и пробелов, без wildcard и автоматического
разбора `AND`/`OR`: `MIT OR Apache-2.0` требует отдельного разрешения всей строки.
Каждый элемент web `licenses` должен содержать либо `expression`, либо `license`
с SPDX `id`, без `name`. Совместные или неоднозначные формы отклоняются.
Для Python используется только `license_expression`; legacy `license` и classifiers
не преобразуются в SPDX. Их отсутствие требует проверки метаданных до допуска.

Успех добавляет `license-policy=PASS` и возвращает exit 0. Нарушение политики,
неизвестная декларация, отсутствующий или некорректный файл возвращают exit 1
без вывода входных значений. Без `--license-policy` прежний режим сохранён.
Инструмент не проверяет юридическую корректность списка или синтаксис SPDX;
политика должна поступать из доверенного, отдельно проверенного источника.
CI workflow `.github/workflows/supply-snapshot.yml` проверяет механизм на
положительных и отрицательных fixtures и сверяет сохранённый snapshot с locks.
Отдельный job `fresh-audit` собирает новые advisory reports и SBOM; Python
license metadata переносит из проверенного сохранённого снимка.
Политика к реальному снимку не применяется: её утверждение, обновление
лицензионных метаданных и условия распространения по-прежнему открыты.
