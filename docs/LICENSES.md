# Лицензии зависимостей SQLplus

Инвентаризация — срез S12, 2026-10-23. Политика допуска утверждена
2026-10-26 для модели поставки v1 — [s12-license-policy.md](../s12-license-policy.md).
Это решение о допуске зависимостей, а не юридическое заключение.

Источники: [web SBOM](security/s12-supply/web.cdx.json) — license metadata
из npm lock, пересобран 2026-11-06 после удаления devDependency `shadcn`
([s12-supply.md](../s12-supply.md)); [Python
metadata](security/s12-supply/python-licenses.json) — PyPI JSON для каждой
из 40 точных версий uv.lock. Все 247 web-компонентов имеют license metadata. Для Python сохранены SPDX expression, classifiers
и legacy license field; пустой expression не подменяется предположением.
Полная частотная таблица — [verification.json](security/s12-supply/verification.json).

## Модель поставки v1

SQLplus v1 устанавливает и эксплуатирует владелец на своей инфраструктуре
(`docs/DEPLOY.md`, S14a): процесс API с зависимостями из PyPI по `uv.lock`,
пользователи работают через браузер. Сборка, wheel или образ третьим лицам
не передаются. Браузер получает только web bundle; его runtime-зависимости
(125 из 247 по флагам `dev` npm lock) — MIT, ISC, Apache-2.0, BSD-3-Clause,
0BSD, Unlicense и OFL-1.1 у шрифта. По инвентарю production-сборки (S14a3c)
код, стили или файлы в `web/dist` дают 77 пакетов, среди них vite, rolldown и
tailwindcss из dev-зависимостей: MIT, ISC, Apache-2.0, BSD-3-Clause, 0BSD и
OFL-1.1. Передача сборки третьим лицам — другая
модель поставки и новое решение по политике, прежде всего по GPL-3.0-or-later
у pglast.

## Утверждённая политика

[policy.json](security/s12-licenses/policy.json), версия 2.

Общий список — permissive licenses, которые требуют не больше сохранения
notice, и только те, что есть в снимке на дату утверждения:

- web — MIT, ISC, Apache-2.0, BSD-2-Clause, BSD-3-Clause, 0BSD, Unlicense,
  BlueOak-1.0.0, Python-2.0, `(MIT OR CC0-1.0)`;
- api — MIT, MIT-0, Apache-2.0, BSD-2-Clause, BSD-3-Clause, PSF-2.0,
  `Apache-2.0 OR BSD-2-Clause`, `MIT AND PSF-2.0`, `BSD-2-Clause AND Unlicense`.

Copyleft и лицензии не для кода — только у названного пакета, с причиной:

| Пакет | Лицензия | Где используется | Условие |
|---|---|---|---|
| pglast | GPL-3.0-or-later | runtime API: AST-проверка SQL | Допустим при установке владельцем; передача третьим лицам требует нового решения — GPL распространяется на поставку вместе с SQLplus |
| psycopg, psycopg-binary, psycopg-pool | LGPL-3.0-only | runtime API: драйвер PostgreSQL | Wheels PyPI без изменений; при передаче — notices, текст LGPL и лицензии native libraries в psycopg-binary |
| axe-core, @axe-core/playwright | MPL-2.0 | dev: проверки доступности в тестах | В bundle не входят, файлы не изменяются |
| lightningcss и 11 platform-пакетов | MPL-2.0 | dev: CSS при сборке Vite | В bundle не входят, файлы не изменяются |
| @fontsource-variable/golos-text | OFL-1.1 | runtime web: шрифт интерфейса | License шрифта идёт в поставке вместе с ним |

Python-пакет без `License-Expression` в metadata допускается только записью
`reviewed`: имя, точная версия, SPDX-выражение и источник проверки — файл
license в wheel. Таких 7: colorama 0.4.6 — BSD-3-Clause, h11 0.16.0 — MIT,
pluggy 1.6.0 — MIT, psutil 7.2.2 — BSD-3-Clause, pycryptodomex 3.23.0 —
`BSD-2-Clause AND Unlicense` (код PyCrypto — public domain текстом Unlicense,
вклад PyCryptodome — BSD 2-Clause), sqlalchemy 2.0.52 — MIT, tzdata 2026.4 —
Apache-2.0. Запись привязана к версии: после обновления пакет проверяют заново.

Новая зависимость с лицензией вне политики роняет gate. Допуск — изменение
`policy.json` с причиной, видимое в diff и ревью.

Применение: `python tools/supply_check.py --snapshot docs/security/s12-supply --license-policy docs/security/s12-licenses/policy.json`
— `PASS web=247 api=40 license-policy=PASS`. Job `verify` workflow
`supply-snapshot.yml` применяет политику к сохранённому снимку,
`fresh-audit` — к свежему web SBOM. Оба job — на ubuntu и выполняются
`ci_local.py` перед push (`fresh-audit` переведён с Windows в S14b2).

## Notices поставки

Срез S14a3c, 2026-10-28 — [s14a-supply.md](../s14a-supply.md).

- `web/public/THIRD-PARTY-NOTICES.txt` — 77 пакетов, чьи код, стили или файлы
  production-сборка кладёт в `web/dist`, с файлами лицензий этих npm-пакетов.
  Vite копирует его в корень `dist`, `sqlplus serve` отдаёт
  `/THIRD-PARTY-NOTICES.txt`.
- Текст OFL-1.1 идёт рядом со шрифтом: сборка кладёт LICENSE пакета
  `@fontsource-variable/golos-text` в `assets/golos-text-OFL-<hash>.txt`, к
  его woff2.
- `api/THIRD-PARTY-NOTICES.txt` — 28 пакетов runtime closure `uv.lock` без
  dev group с файлами лицензий из их dist-info; лежит в `.dist-info/licenses/`
  wheel и в sdist.
- Файлы пишет и сверяет `tools/notices.py`: `web --check` по инвентарю сборки
  и `api --check` по установке `--no-dev --no-editable` — job `artifacts`
  workflow `delivery.yml`; `locks` — сверка с lock-файлами в корневых тестах.
  Версия и лицензия — из снимка `security/s12-supply/` и записей `reviewed`,
  то есть те, что прошли политику.
- Пакет, который не несёт файла лицензии, получает reviewed-текст upstream:
  [notice-texts.json](security/s12-licenses/notice-texts.json) — URL на
  commit и SHA-256 файла в `security/s12-licenses/texts/`. Без своего файла
  и без reviewed-текста notices не пишутся. Таких пакетов два:
  react-remove-scroll-bar 2.3.8 — MIT LICENSE репозитория upstream; pglast
  8.4 — строки лицензии и copyright из README.rst тега v8.4, текст GPL-3.0 и
  лицензии собранного в его парсер libpg_query (BSD-3-Clause, PostgreSQL
  License, protobuf-c и xxHash — BSD-2-Clause).

## Не закрыто

- pglast 8.4 (GPL-3.0-or-later): текст GPL и copyright теперь в notices, но
  передача сборки третьим лицам по-прежнему требует нового решения по GPL.
- Тексты лицензий собраны у всех поставляемых пакетов, но с SPDX-выражением
  сверены только у 7 пакетов `reviewed`; допуск остальных идёт по metadata
  upstream.
- Тексты API сверены с dist-info установки на Windows; на Linux их сверяет
  job `delivery`, прогон в ubuntu-контейнере ещё не выполнен. tzdata (marker
  `sys_platform == 'win32'`) вне Windows не ставится, его текст сверяется
  только на Windows.
- Лицензии native libraries внутри psycopg-binary (libpq и её зависимости)
  в SBOM и notices не видны; для модели v1 они условий не добавляют, при
  передаче третьим лицам их проверяют. Wheel SQLplus psycopg-binary не
  включает, владелец ставит его из PyPI; если поставка начнёт включать venv,
  образ или набор сторонних wheels, нужны notices native-библиотек каждой
  платформы, которые туда фактически попали.
- Юридическая проверка не проводилась.

## Формат политики

`python tools/supply_check.py --snapshot <snapshot> --license-policy policy.json`
сначала проверяет целостность снимка и отсутствие advisories, затем лицензии.

Версия 1 — ровно три поля: `version` (integer 1), `web` и `api` — списки
непустых строк. Пустой список запрещает все лицензии экосистемы.

```json
{"version": 1, "web": ["MIT"], "api": ["MIT"]}
```

Версия 2 добавляет обязательные `packages` и `reviewed`, пустые списки
допустимы:

```json
{
  "version": 2,
  "web": ["MIT"],
  "api": ["MIT"],
  "packages": [
    {"ecosystem": "api", "name": "pglast", "expression": "GPL-3.0-or-later", "reason": "..."}
  ],
  "reviewed": [
    {"name": "h11", "version": "0.16.0", "expression": "MIT", "reason": "..."}
  ]
}
```

Запись `packages` допускает одно выражение у одного имени одной экосистемы
(`web` или `api`), любой версии. Запись `reviewed` задаёт выражение
Python-пакету, у которого `license_expression` равен `null`, только для
точных имени и версии; само выражение проходит общий список или запись
`packages`. Каждое поле записи — непустая строка, лишних полей нет, повтор
записи — FAIL. Неиспользуемая запись — тоже FAIL: `packages` с выражением,
которое уже допускает общий список, другого имени или экосистемы, `reviewed`
для пакета с выражением в metadata или другой версии.

Сопоставление точное, с учётом регистра и пробелов, без wildcard и автоматического
разбора `AND`/`OR`: `MIT OR Apache-2.0` требует отдельного разрешения всей строки.
Каждый элемент web `licenses` должен содержать либо `expression`, либо `license`
с SPDX `id`, без `name`. Совместные или неоднозначные формы отклоняются.
Для Python используется `license_expression`; legacy `license` и classifiers
не преобразуются в SPDX — пакет без expression требует записи `reviewed`.

Успех добавляет `license-policy=PASS` и возвращает exit 0. Нарушение политики,
неизвестная декларация, отсутствующий или некорректный файл возвращают exit 1
без вывода входных значений. Без `--license-policy` прежний режим сохранён и
допуск лицензий не оценивает. Инструмент не проверяет юридическую корректность
списка или синтаксис SPDX; политика поступает из репозитория и меняется только
через ревью.
