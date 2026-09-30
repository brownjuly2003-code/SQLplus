# SQLplus — текущая передача

Обновлено 2026-09-30. Атомарный этап S5b завершён. База перед этапом —
`500d97d`; эта передача входит в локальный коммит каталога и reset flow.

## Реализовано

- `web/`: Vite 8.3.0, React 19.2.8, TypeScript 6.0.3 strict, Tailwind 4.3.3,
  shadcn/ui, TanStack Router 1.170.35 и Query 5.102.8; pins и lockfile.
- Вход с настоящей серверной сессией; CSRF только в памяти, получение после
  reload; logout с подтверждением и logout-all; очистка cache при защищённом 401.
- Безопасный redirect/deep link, 403/404 с фокусом, явная ошибка URL search,
  темы light/dark/system, Ctrl+K с ACL-поиском, мобильная навигация Sheet.
- Каталог: папки из всех ACL-страниц, debounced поиск, статусы, URL-фильтры,
  пагинация без дублей, empty/no_matches, error/retry, schema drift и mobile.
  После reload с cursor загрузка следующих страниц сохраняет видимые строки.
- Reset: fragment сразу очищается, token только в памяти; success возвращает
  guest login с сообщением и фокусом, в том числе при active session другого principal.
  Expiry/replay и локальная Unicode-валидация дают accessible ошибки.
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
- Playwright: 41 passed, 0 failed (2,0 мин); Chromium headed, настоящие API/PostgreSQL 16.
- API types соответствуют текущему OpenAPI; Prettier проходит.
- Тесты из корня: 122 passed (один upstream Starlette/AnyIO deprecation warning).
- Red-green: reset/catalog до реализации; pagination после cold reload —
  20 отчётов вместо 40 до исправления, новый тест и полный набор проходят после.

```powershell
& '.\api\.venv\Scripts\python.exe' -m pytest -q api/tests/test_openapi_frontend_s5a.py api/tests/test_openapi_diff.py api/tests/test_endpoint_stubs.py tests/test_specs_coverage.py --tb=short
```

Scoped `python -m ruff check` и `ruff format --check` проходят для
`web/tests/api_fixture.py`. Полный backend/regression gate в S5b не запускался.

| Требование S5a/S5b | Свежие доказательства |
|---|---|
| Foundation / strict / API types/specs | build/typecheck, api:check, 122 контрактных/spec-теста |
| S5b: каталог и viewer ACL | 8 catalog tests: filters, late folders, Enter, Back, cold reload pagination, состояния/mobile |
| S5b: reset success/expiry/replay | 4 reset tests: HTTP 204/400, возврат к login, active same/other principal, focus и отсутствие token leaks |
| Login → shell и auth boundaries | Playwright login, cookie flags, CSRF/reload, logout-all, 401 cache isolation |
| UI-3: темы оболочки | Playwright light/dark/system + reload; визуально проверены три скриншота |
| UI-4: Ctrl+K | Настоящий ACL API; viewer не видит draft, author видит; Enter открывает slug |
| Shell accessibility | 7 тестов, 8 axe-аудитов; 0 WCAG 2.2 A/AA violations; incomplete разобраны ниже |
| CSP/HSTS profile | Preview responses на viewer/report/author/admin paths; inline script/style блокируются |

Скриншоты: `docs/img/s5b-catalog-{light,dark,mobile}.png`. Визуально проверены
обе темы и размер 390×844; mobile table прокручивается без overflow страницы.
Скриншоты `s5a-shell-*` сохранены как артефакты предыдущего этапа.

## Журнал axe incomplete

axe-core 4.13.0, теги `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`,
`wcag22a`, `wcag22aa`; правила не отключены. Полные JSON и результаты проверки
фокуса сохраняются в `web/test-results/` и attachments Playwright.

| Сцена | Результат incomplete | Разбор |
|---|---|---|
| Login/catalog light/dark; mobile catalog dark | Пусто | Pass |
| Palette light/dark; mobile Sheet dark | `aria-hidden-focus` / `focusable-modal-open` | Pass после явной проверки ниже |

При открытой модалке axe не проверяет event-driven удержание фокуса и
возвращает incomplete для скрытого `#root` и двух focus guards Radix.
Тест допускает только этот check на этих hidden nodes, перебирает Tab и
Shift+Tab через границы модалки и пробует `.focus()` на каждом target и
каждом relatedNode. Фокус остаётся внутри видимого dialog. Все прочие
incomplete, новые checks или выход фокуса делают тест красным.

## Следующий атомарный этап

S6a из `plan.md`: форма параметров, грид и URL отчёта. Каталог готов;
отчёт показывает реальные metadata и заглушку. Chart schema — гейт S6b,
авторство/admin — следующие слайсы, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, не открывает target. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В этом этапе Grok, MyFlow, агенты, push и deploy не использовались.
