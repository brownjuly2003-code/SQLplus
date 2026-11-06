# S12 — advisory audit, обновления и SBOM

Срез 2026-10-23 поверх S10/S12 WIP, без commit/push.

## Изменения и результат

- Исходный npm audit: 6 affected packages (5 high, 1 moderate).
- Прямые dev dependencies: Vite 8.3.0 → 8.3.5, shadcn 4.21.0 → 4.22.1.
  Отдельно обновлён транзитивный ip-address в допустимом semver диапазоне.
- Lock изменил 52 версии dev packages, включая платформенные варианты
  инструментария; runtime versions не изменились. Список в verification.json.
- Финальный `npm audit --package-lock-only --json`: exit 0, 0 advisories.
- `pip-audit==2.10.1`: все 40 registry packages uv.lock, включая dev и
  условные платформенные зависимости, 0 известных уязвимостей, exit 0.
  Первый запуск отменён после зависания с cache deserialization warnings;
  чистый отдельный cache и timeout=5 завершили второй запуск за 10 с.
- CycloneDX SBOM: 522 уникальные web name/version и 40 Python name/version;
  множества точно совпали с lock inventories. SHA-256 lock-файлов сохранены.
- Лицензии: [docs/LICENSES.md](docs/LICENSES.md); GPL/LGPL и прочие условия
  требуют проверки модели поставки, автоматического license gate пока нет.

## Проверки

- iMac: `npm ci` и `npm run build` exit 0; предупреждение bundle >500 kB.
- Playwright: foundation, report-integration, admin-acceptance — **44 passed**,
  70 с, exit 0 и SQLPLUS_S10_EXIT=0. В том числе проверка CSP/HSTS built pages
  через Vite preview; это не проверка будущего production ingress.
- PG16 runner остановлен, PG14 listener не менялся.
- SBOM coverage и сравнение runtime versions проверены отдельно от audit.
- License declarations присутствуют для всех 40 Python-пакетов;
  `git diff --check`: exit 0.

## Артефакты и воспроизведение

Каталог [docs/security/s12-supply](docs/security/s12-supply/): исходный и
финальный npm audit, `web.cdx.json`, `api.cdx.json`, Python license metadata,
requirements со всеми locked pins, verification с hashes и изменениями.
Frontend команды выполнялись с repository-local Node 24.21.0, npm 11.11.1.
Исходный npm audit был выполнен на системном Node 22; финальный — Node 24.

Из web: `npm audit --package-lock-only --json` и
`npm sbom --package-lock-only --sbom-format cyclonedx`.
Python: `uvx --from pip-audit==2.10.1 pip-audit -r
docs/security/s12-supply/python-all-pins.txt --no-deps --disable-pip --strict
--progress-spinner off --timeout 5 --cache-dir .tmp/s12-pip-audit-cache
--format cyclonedx-json --output .tmp/api.cdx.json` (одна команда).
Pins получены из frozen uv export без проекта и без platform markers:
здесь проверяются advisory records всех locked версий, пакеты не устанавливаются.
Обновление advisory базы может изменить результат при тех же lock hashes.

Python SBOM — плоская инвентаризация, без полного графа рёбер и licenses;
лицензии сохранены отдельно. Build-system hatchling, Node/Python runtimes,
bundled native libs не охвачены этими двумя lock inventories.
S12 не завершён: license/advisory CI gate с отрицательной fixture,
artifact provenance и проверка поставки, остальные audit questions и R3 открыты.

## Обновление 2026-11-06

Решение владельца 2026-11-01: `npm audit fix` без смены major, убрать
devDependency `shadcn`, minimatch для `@redocly` — через `overrides`, если
`api:check` зелёный; `fresh-audit` остаётся строгим гейтом.

- До: `npm audit` — 10 пакетов (2 high, 6 moderate, 2 low). Восемь —
  только через `shadcn` 4.22.1: undici, systeminformation, fast-uri,
  minimatch 10.2.6 (`@ts-morph/common`), ts-morph, `@shadcn/registry`,
  deepmerge и сам `shadcn`. Девятый — seroval 1.6.8, runtime через
  `@tanstack/router-core`.
- `npm uninstall shadcn --ignore-scripts` убрал 281 запись lock; `npm audit
  fix --ignore-scripts` поднял seroval 1.6.8 → 1.7.8 (minor, в диапазоне
  router-core); `npm audit` — 0. Lock: 530 записей → 249, уникальных
  name/version 522 → 247; runtime по флагам `dev` — 125, как и до.
  Других смен версий нет (`verification.json`: `changed_versions`,
  `removed_packages`).
- minimatch у `@redocly/openapi-core` — 5.1.9, вне диапазона advisory
  (7.0.0–11.0.0): override не понадобился.
- Компоненты shadcn/ui лежат в `web/src`, `web/components.json` остаётся;
  CLI при нужде — `npx shadcn@4.22.1`.
- Политика лицензий: запись `caniuse-lite` (CC-BY-4.0) ушла вместе с
  `shadcn`, иначе `supply_check` даёт FAIL на неиспользуемой записи. Общий
  список permissive-лицензий не менялся: BSD-2-Clause и BlueOak-1.0.0 в web
  сейчас не встречаются, но остаются допустимыми.
- Снимок: `npm audit --package-lock-only --json` и `npm sbom
  --package-lock-only --sbom-format cyclonedx` (Node 24.21.0, npm 11.19.0 из
  `.tools`) в `docs/security/s12-supply/`, `verification.json` переписан
  скриптом по lock до и после. `api.cdx.json` и `python-licenses.json` не
  менялись: `uv.lock` тот же.
- Проверки: `npm ls --all` exit 0; `npm run api:check` — «OpenAPI types match
  the current API contract»; `npm run build` exit 0 за 20 с; инвентарь
  сборки — 17 chunks, 9 assets; notices web — те же 77 пакетов, сменилась
  строка `Lock:`; `notices.py web --check`, `locks` — PASS;
  `supply_check.py --snapshot docs/security/s12-supply --license-policy …`
  — `PASS web=247 api=40 license-policy=PASS`; `pip-audit` 2.10.1 по 40
  пинам `supply_pins.py` — уязвимостей нет, 27 с.
