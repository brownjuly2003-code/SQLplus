# S12 — офлайн-проверка supply snapshot

- [x] Зафиксировать CLI-контракт отрицательными тестами до реализации: 16 ожидаемых failures из-за отсутствующего CLI.
- [x] Проверить audit status, lock hashes, SBOM inventory и license metadata.
- [x] Прогнать тесты на iMac и инструмент на сохранённом snapshot проекта.

Инструмент: `tools/supply_check.py`, Python 3.11+, только стандартная библиотека.
Запуск: `python tools/supply_check.py --snapshot docs/security/s12-supply`.
`--root` позволяет указать другой корень репозитория. PASS — exit 0;
некорректный, неполный или нечистый снимок — exit 1 без входных данных в ошибке.
Поддержаны npm lock v3, uv lock v1 (registry packages; editable root исключён),
CycloneDX 1.4–1.6. Повторные installed paths npm сводятся к name/version;
дубли компонентов в SBOM запрещены. SHA-256 считается по точным байтам lock-файлов.

Проверка 2026-10-23: iMac — 37 passed (20 CLI + 17 specs/API-index);
снимок проекта — `supply-check: PASS web=522 api=40`.
Отрицательные случаи включают malformed types/JSON, duplicate JSON keys,
advisories, неполные counts, missing/extra/duplicate components, stale lock,
отсутствующие license metadata и неподдерживаемый Python source.

Граница: проверка уже созданного снимка, без сети, обновления зависимостей
и утверждения license policy. Свежий CI collection и license policy — отдельно.
PASS не доказывает происхождение artifacts, их свежесть или полноту bundled
native/build dependencies. SEC-S10-06 и S12-SUPPLY-01 остаются открытыми.

Дополнение 2026-10-23: версия uv lock теперь требует именно integer 1.
Два новых CLI-теста с актуальным lock hash сначала воспроизвели ложный PASS
для TOML `true` и `1.0`; после исправления Windows:
`python -m pytest -q tests/test_supply_check.py` — 22 passed, exit 0.
`python tools/supply_check.py --snapshot docs/security/s12-supply` —
PASS web=522 api=40, exit 0. Остальные границы S12 не изменились.

Добавлен `--license-policy`: явные allowlists полных выражений для web/api,
строгая схема JSON, отказ при неизвестных/неоднозначных декларациях.
Формат и границы описаны в `docs/LICENSES.md`. Режим без policy совместим
с прежним CLI. Политика поставки SQLplus этим изменением не утверждается.
До реализации 20 новых тестов падали из-за отсутствующего CLI-параметра.
Финальная проверка Windows: `python -m pytest -q tests/test_supply_check.py` —
47 passed, exit 0; Ruff check и format --check для обоих Python-файлов — exit 0.
Сохранённый снимок без policy: PASS web=522 api=40, exit 0.

## CI сохранённого снимка

`.github/workflows/supply-snapshot.yml` добавлен для push/PR, затрагивающих
проверяющий инструмент, его тесты, snapshot, lock-файлы или настройки workflow,
и для ручного `workflow_dispatch`. Windows runner / Python 3.13 запускает
60 CLI-тестов (включая license-policy fixtures и экспорт pins), затем сверку locks.
Только после успеха сохраняет пять проверенных JSON-файлов как artifact
`supply-snapshot-<commit SHA>` на 14 дней. Actions закреплены по commit SHA,
permissions ограничены `contents: read`, checkout credentials не сохраняются.
`.gitattributes` закрепляет LF для обоих locks: SHA-256 зависит от точных байтов.

Локальная проверка 2026-10-23: actionlint 1.7.12 — exit 0;
47 CLI tests passed, exit 0; snapshot PASS web=522 api=40, exit 0;
`git check-attr` подтверждает text/eol=lf для обоих locks.
GitHub-run не выполнялся: workflow ещё не опубликован.
Этот job проверяет сохранённый snapshot, не собирает свежие advisories/SBOM
и не применяет неутверждённую политику к поставке. License gate проверяется
только на fixtures. SEC-S10-06, S12-SUPPLY-01 и полный S14b CI остаются открытыми.

## Свежий advisory audit

Job `fresh-audit` после `verify` запускает Node 24.21.0 `npm audit` и
`npm sbom` с `--package-lock-only`, затем pip-audit 2.10.1 под Python 3.13
с `--no-deps --disable-pip --strict --timeout 15` и CycloneDX output.
`tools/supply_pins.py --lock api/uv.lock --output <path>` экспортирует все
registry name/version независимо от platform markers, без установки пакетов.
Поддержан только public PyPI; другие источники, malformed lock и injection
в requirements дают exit 1 без вывода входных значений и без записи pins.
Editable root исключён. Добавлены 13 CLI-тестов; до реализации все падали.

Свежие audit/SBOM повторно проверяются `supply_check.py`: точное совпадение
inventory и отсутствие advisories. Hash manifest и Python license metadata
берутся из сохранённого проверенного snapshot; эти metadata не обновляются.
Артефакт `fresh-supply-<commit SHA>` содержит свежие отчёты, pins, оба locks
и скопированные metadata, хранится 14 дней и загружается только после успеха.
Cache и stderr не включаются. Сетевой отказ или advisory делают job красным.

Локально 2026-10-23: 60 tests passed, Ruff check/format и actionlint — exit 0.
Свежий npm audit — exit 0; pip-audit 2.10.1 — exit 0, no known vulnerabilities;
сверка свежих SBOM — PASS web=522 api=40. Первая попытка pip-audit с timeout=5
завершилась ReadTimeout PyPI; повтор с Python 3.13 и timeout=15 успешен.
Локальные артефакты: `.tmp/s12-fresh-audit-20261023/` (не коммитятся).
GitHub-run не выполнен. Утверждение license policy, provenance, bundled
dependencies и полный R3 остаются открытыми; S12 не объявляется завершённым.

Политика поставки утверждена 2026-10-26, схема v2 и применение к снимку — [s12-license-policy.md](s12-license-policy.md).
