# SQLplus — текущая передача

Обновлено 2026-09-30. Атомарный этап S5a завершён. База перед этапом —
`6013826`; эта передача входит в локальный коммит frontend foundation.

## Реализовано

- `web/`: Vite 8.3.0, React 19.2.8, TypeScript 6.0.3 strict, Tailwind 4.3.3,
  shadcn/ui, TanStack Router 1.170.35 и Query 5.102.8; pins и lockfile.
- Вход с настоящей серверной сессией; CSRF только в памяти, получение после
  reload; logout с подтверждением и logout-all; очистка cache при защищённом 401.
- Безопасный redirect/deep link, 403/404 с фокусом, явная ошибка URL search,
  темы light/dark/system, Ctrl+K с ACL-поиском, мобильная навигация Sheet.
- Reset fragment очищается сразу; token только в памяти. Ошибки несовпадения
  и Unicode-длины пароля имеют свои message keys и не отправляют POST.
- Типы API генерируются офлайн через `tools/export_openapi.py` и
  `create_app().openapi()` без startup/БД/HTTP OpenAPI. `ReportView` описывает
  ответ GET report; revision остаётся metadata object.

## Свежая проверка и границы доказательств

Команды из `web/` (Node 24 из `.tools/` первым в PATH):

```powershell
npm run build
npm run api:check
npm run format:check
node node_modules/@playwright/test/cli.js test --global-timeout 180000 --max-failures 1
```

- Build/typecheck: exit 0, без ошибок и предупреждений типов.
- Playwright: 29 passed, 0 failed; Chromium headed, настоящие API и PostgreSQL 16.
- API types соответствуют текущему OpenAPI; Prettier проходит.
- Тесты из корня: 109 passed (один upstream Starlette/AnyIO deprecation warning).

```powershell
& '.\api\.venv\Scripts\python.exe' -m pytest -q api/tests/test_openapi_frontend_s5a.py api/tests/test_openapi_diff.py api/tests/test_endpoint_stubs.py --tb=short
```

Scoped `python -m ruff check` и `ruff format --check` проходят для
`tools/export_openapi.py`, `web/tests/api_fixture.py`, `api/src/sqlplus/schemas.py`,
`api/src/sqlplus/routes/catalog.py`, `api/tests/test_openapi_frontend_s5a.py`.
Полный backend/regression gate всех подсистем в S5a не запускался.

| Требование S5a | Свежие доказательства |
|---|---|
| Foundation / strict / API types | build/typecheck, api:check, 109 контрактных тестов |
| Login → shell и auth boundaries | Playwright login, cookie flags, CSRF/reload, logout-all, 401 cache isolation |
| UI-3: темы оболочки | Playwright light/dark/system + reload; визуально проверены три скриншота |
| UI-4: Ctrl+K | Настоящий ACL API; viewer не видит draft, author видит; Enter открывает slug |
| Shell accessibility | 7 тестов, 8 axe-аудитов; 0 WCAG 2.2 A/AA violations; incomplete разобраны ниже |
| CSP/HSTS profile | Preview responses на viewer/report/author/admin paths; inline script/style блокируются |

Скриншоты: `docs/img/s5a-shell-light.png`, `s5a-shell-dark.png`,
`s5a-shell-mobile.png`. Проверены обе темы и мобильный размер 390×844;
слитный текст после скрытого `<br>` исправлен и повторно просмотрен.

## Журнал axe incomplete

axe-core 4.13.0, теги `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`,
`wcag22a`, `wcag22aa`; правила не отключены. Полные JSON и результаты проверки
фокуса сохраняются в `web/test-results/` и attachments Playwright.

| Сцена | Результат incomplete | Разбор |
|---|---|---|
| Login/shell light/dark; mobile shell dark | Пусто | Pass |
| Palette light/dark; mobile Sheet dark | `aria-hidden-focus` / `focusable-modal-open` | Pass после явной проверки ниже |

При открытой модалке axe не проверяет event-driven удержание фокуса и
возвращает incomplete для скрытого `#root` и двух focus guards Radix.
Тест допускает только этот check на этих hidden nodes, перебирает Tab и
Shift+Tab через границы модалки и пробует `.focus()` на каждом target и
каждом relatedNode. Фокус остаётся внутри видимого dialog. Все прочие
incomplete, новые checks или выход фокуса делают тест красным.

## Следующий атомарный этап

S5b из `plan.md`: список, папки, поиск, статусы; полный reset success,
expired/replayed token и active-session сценарий из SCREENS §3.
Главная сейчас предлагает поиск; отчёт показывает реальные metadata и
заглушку. Грид — S6a, авторство/admin — следующие слайсы, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, не открывает target. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В этом этапе Grok, MyFlow, агенты, push и deploy не использовались.
