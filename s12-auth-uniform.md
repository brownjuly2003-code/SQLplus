# S12 — единый ответ входа (S12-AUTH-01)

Срез 2026-10-24 поверх `58ba08f`, без MyFlow.

- [x] Измерить, чем known login отличается от unknown до исправления.
- [x] Убрать `423 locked` из контракта и выровнять работу Argon2id.
- [x] Вынести Argon2id из-под блокировки строки user, сохранив сериализацию счёта.
- [x] RED на HEAD, три мутации, весь API-набор.

## Находка

До S12 known login под lock отвечал `423 locked`, unknown — `401`: пять
неверных attempts раскрывали, что login существует. Путь `423` пропускал
Argon2id, поэтому lock был виден и по времени: медиана 3,41 мс против
45,58 мс у unknown. Argon2id шёл под `FOR UPDATE` строки user, и параллельные
attempts на known login выстраивались в очередь, а на unknown — нет: пачка из
четырёх неверных attempts — p90 228 мс против 179 мс.

## Решение

Из двух вариантов, записанных в HANDOFF (принять риск с ingress rate-limit или
менять контракт `423`), оркестратор по делегированию владельца выбрал второй:
lock отвечает тем же `401`, что неверный password и unknown login. Ingress
rate-limit на `POST /api/v1/auth/login` при этом остаётся обязательным control
и записан в S14a (`plan.md`). Решение и принятый residual risk —
`docs/SECURITY.md` §5.1.

## Исправление

- `api/src/sqlplus/routes/auth.py`: attempt засчитывается до проверки
  password — короткая transaction под `FOR UPDATE` строки user. Argon2id идёт
  после её commit, без блокировки строки и без удержанного соединения с
  `assist`. Session выдаётся во второй transaction под `FOR UPDATE`, только
  если проверенный hash всё ещё текущий и user active. Unknown, inactive и
  locked login ничего не меняют, выполняют одну dummy-проверку и отвечают
  тем же `401`.
- `api/src/sqlplus/app.py`: `423` убран из карты статусов, теперь это
  `500 internal`, как любой статус вне контракта.
- `web/src/lib/messages.ts`: ключа `auth.locked` нет; текст `auth.invalid`
  говорит о блокировке на 15 минут после пяти неудач.
  `web/src/api/generated.ts` перегенерирован без `423`.
- Документы: `docs/API.md`, `docs/CONTRACTS_INDEX.md`, `docs/DATA_MODEL.md`,
  `docs/SCREENS.md`, `docs/SECURITY.md` (SI-09, §5.1, SEC-S2B-02, таблица S12),
  `docs/specs/auth.md` (requirement и два scenario), `api/README.md`,
  `plan.md` (DoD S2b, rate-limit в S14a).

## Тесты

- `api/tests/test_auth_uniform_s12.py`, 7 случаев: known и unknown login
  отвечают одинаково на всём пути через lock; каждая attempt выполняет ровно
  одну проверку Argon2id (stored hash или dummy); Argon2id идёт без блокировки
  строки (`FOR UPDATE NOWAIT` проходит, пока проверка удержана); смена password
  и деактивация во время проверки не дают session; смена роли во время
  проверки даёт session с текущей ролью; пятая attempt с верным password
  входит.
- `api/tests/test_auth_session.py`: lockout-тесты ждут `401`; параллельный тест
  считает проверки hash и расширяет окно «чтение — запись счёта» медленными
  часами (`SlowClock`): без блокировки строки счёт теряется.
- `api/tests/test_errors.py`: `423` даёт `500 internal`.
- `api/tests/measure_auth_timing_s12.py` — замер, pytest его по умолчанию не
  собирает (имя не `test_*.py`); запуск — в docstring файла.

## Проверки 2026-10-24

- RED на iMac: HEAD `58ba08f` с новыми тестами — 10 failed: 6 случаев
  `test_auth_uniform_s12.py` (кроме пятой attempt с верным password),
  3 lockout-теста `test_auth_session.py` и `423` в `test_errors.py`.
- Мутации в клонах (`IMAC_E2E_TREE`), все три убиты: счёт без `FOR UPDATE` —
  красный параллельный тест; выдача session без сверки hash и активности —
  красные оба случая смены во время проверки; lock без dummy-проверки —
  красные тест «одна проверка на attempt» и параллельный тест.
- Весь API-набор на iMac — 1619 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 329 с.
- Windows: корневые тесты — 253 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок) и `tools/web_gate.py static` (tsc, Prettier,
  `api:check`) — без замечаний.
- Браузерный `web/tests/foundation.spec.ts` (текст ошибки входа) на iMac —
  29 passed.
- Не запускались: `tools/ddl_check.py` (на Windows нет локального
  PostgreSQL 16; в `docs/DATA_MODEL.md` изменён только текст таблицы
  инвариантов) и весь браузерный набор.

## Замер

`api/tests/measure_auth_timing_s12.py` на iMac, in-process, без сети; до и
после — на одном iMac подряд. Таблица медиан — `docs/SECURITY.md` §5.1.
После исправления locked отличается от unknown на +0,66 мс при production
Argon2id (p10–p90 unknown — 45,42–48,06 мс), пачка из четырёх attempts — на
+4,42 мс при p10–p90 168,69–180,94 мс.

## Границы

- Timing порядка миллисекунды остаётся: строка known user блокируется и
  обновляется, commit ждёт запись WAL, у unknown login строки нет. Медиана по
  десяткам замеров её показывает; rate-limit ограничивает число замеров.
- Lockout DoS, distributed guessing и password spraying lockout не
  останавливает; control — ingress rate-limit (S14a).
- Верная attempt засчитана, пока её session не сбросит счётчик: шесть и
  более одновременных входов одного user могут поставить lock.
- Rate-limit в самом приложении не делался: в v1 это задача ingress.
