# S12 — adversarial SQL

Срез поверх S10 и защитных заголовков API, без commit/push.

- [x] Проверить encoded function names на четырёх уровнях вложенности.
- [x] Проверить DML CTE, locks, INTO, multi-statement и sort injection.
- [x] Подтвердить реальные bind semantics на PostgreSQL 16 для SQL payloads.
- [x] Выполнить регрессию S3a/S3b1 и записать результаты.

Добавлен `api/tests/test_sql_adversarial_s12.py`: 38 cases — 16 function
denylist, 8 structural, 6 sort, 5 реальных bind round-trip и 3 positive controls.
Структурный отказ проверяется отдельно от syntax error. Продуктовый код
не менялся: существующие controls выдержали корпус. SECURITY.md содержит
таблицу «угроза → контроль → тест», durable spec дополнена двумя сценариями.

Проверки 2026-10-23 на iMac:
- `test_sql_adversarial_s12.py`, `test_sqlcheck_s3a.py`,
  `test_execution_s3b1.py`: **353 passed**, 3.54 с, exit 0.
- После усиления проверки причины отказа: новый корпус +
  `tests/test_specs_coverage.py`, `tests/test_api_index.py`: **55 passed**,
  0.97 с, exit 0. Оба SSH запуска завершились SQLPLUS_S10_EXIT=0.
- Runner остановил свой PG16; чужой PG14 listener не менялся.
- Ruff check с config api/pyproject.toml и format check нового теста: exit 0.

Следующий самостоятельный срез: dependency/advisory audit и SBOM
(S12-SUPPLY-01); frontend CSP и прочие audit questions также открыты.

Граница: библиотека admission, runtime sort и driver binding. HTTP ACL,
бюджеты, side effects пользовательских wrappers, production CSP, supply-chain
и итоговое review остаются самостоятельными частями S12.
