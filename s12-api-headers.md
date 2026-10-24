# S12 — защитные заголовки API

Цель: закрыть HTTP-часть API в SI-19, сохранив потоковую выдачу.

- [x] Проверить отсутствие заголовков новым тестом на iMac.
- [x] Добавить CSP, nosniff и HSTS для настроенного HTTPS public origin.
- [x] Проверить ошибки, потоки, HTTP development и недоверенные proxy headers.
- [x] Записать результаты и границу относительно frontend CSP и полного S12.

API отдаёт данные, поэтому CSP запрещает все источники, framing и base URI.
HSTS: max-age=31536000, без includeSubDomains/preload; включается только при
SQLPLUS_PUBLIC_ORIGIN=https://…; заголовки запроса не задают этот профиль.
HTML frontend пока обслуживается отдельно; его политика и браузерная
приёмка остаются отдельной частью S12/S14a.

Проверки 2026-10-23: до исправления 15 failed из-за отсутствующей CSP;
после исправления на iMac **120 passed**, exit 0 и SQLPLUS_S10_EXIT=0:
`test_security_headers_s12.py`, `test_health.py`, `test_errors.py`,
`test_endpoint_stubs.py`. PG16 runner остановлен, PG14 listener не изменён.
Есть одно upstream DeprecationWarning Starlette/AnyIO.
Первый lint с унаследованными настройками нашёл старый BLE001 в app.py
(общий перехват ошибок); код перехвата не менялся.
После сортировки imports теста: lint теста exit 0; финальная проверка на iMac
**32 passed**, exit 0 (15 header cases + 17 specs/API index checks).
Format check двух Python-файлов и `git diff --check`: exit 0.
Lint app.py остаётся nonzero из-за указанного существующего BLE001.

S12 целиком не завершён: далее CSP HTML/frontend, adversarial-корпус,
аудит зависимостей/лицензий, SBOM и итоговое security review.
Изменения S10 сохранены; commit/push не выполнялись.
