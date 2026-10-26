# S12 — что вкладка хранит после конца session (S12-DISC-01b)

Срез 2026-10-26 поверх `2bbac18`, без MyFlow. API-часть пункта —
[s12-disclosure.md](s12-disclosure.md), cache headers ответов API —
[s12-web-cache-cors.md](s12-web-cache-cors.md). Сброс и спеку написал агент в
worktree `agent-a00cc7e63bb78b9ef` (ревью 2026-10-24,
[s12-review-2026-10-24.md](s12-review-2026-10-24.md)) без запуска в браузере;
перенесены патчем и доведены до зелёного на iMac.

- [x] Pii и secret для читателя без `can_view_pii`: ячейки, DOM, accessibility
      tree, адреса, storage, ответы run и drill, CSV export.
- [x] Вкладка после logout, logout-all и 401: следующий читатель не находит
      ничего от прежнего, страницу прежнего ему отвечает сервер.
- [x] Адрес `redirect` после 401.
- [x] RED на HEAD, мутации, весь браузерный набор.

## Находки

1. Кэш матчей TanStack Router переживал конец session. Logout и logout-all
   (`user-menu.tsx`), смена своей роли (`admin-users.tsx`) и 401
   (`onUnauthenticated`) очищали queries, но не матчи, которые router держит
   для Back, Forward и preload. Следующий читатель вкладки получал страницу
   прежнего из данных загрузчика, полученных под прежней session, без запроса
   к серверу. На HEAD Back после logout и Forward после logout-all не делают
   GET отчёта, и сервер не отвечает `403`. Агент нашёл тот же путь в redirect
   после 401 и в hover-preload.
2. Одновременные 401 теряли адрес. После конца session на сервере Ctrl+K
   отправляет запросы палитры, `auth/me` и отчёта, и все они получают 401.
   Первый уводил вкладку на `/login?redirect=<адрес>`. Следующие видели уже
   `/login`, `safeRedirect` отказывает этому адресу — `/`, и уводили снова на
   `/login?redirect=/`. Вход открывал каталог вместо адреса, который обещает
   `docs/SCREENS.md`.
3. `location.href` router нёс state отчёта закодированным дважды. router-core
   строит href разобранного адреса из pathname и
   `stringifySearch(parseSearch(search))`. `parseSearch` приложения оставляет
   `params`, `sort` и `path` текстом base64url, а `stringifySearch` кодировал
   этот текст ещё раз. Поэтому `redirect` после 401 и после холодной загрузки
   (`authenticated.beforeLoad`) вёл на state, который route отклоняет: после
   входа отчёт не открывался. У state на пределе длины повторное кодирование
   бросает `InvalidSearch` внутри разбора адреса — тест кодека; в браузере
   этот случай не запускался.
4. Маскирование корпус подтвердил без исправлений. Raw pii и secret нет ни в
   DOM с атрибутами и значениями полей, ни в accessibility tree, ни в адресах
   с декодированным state, title, `history.state`, ни в storage origin: в
   localStorage только `sqlplus-theme`, sessionStorage, IndexedDB и Cache
   Storage пусты. Нет их и в ответах run и drill, и в скачанном CSV.

## Решение

Решение принял оркестратор.

- Сброс — в одном месте: подписка `onResolved` router на `/login`, куда ведёт
  каждый конец session. Сбрасываются четыре вещи: матчи router
  (`router.clearCache()`), queries, блок drill и notice отката. Queries и
  блок drill и так очищает каждый путь: queries — logout, смена роли, 401 и
  вход (`login.tsx`), блок drill гасит `drillNavigation` на следующей
  навигации. Они остаются в подписке как общий инвариант: новый путь на
  `/login` получит все четыре сброса сам.
- 401 одного момента уводит вкладку один раз: `onUnauthenticated` очищает
  session и queries всегда, а навигацию делает, только пока вкладка не на
  `/login`.
- Кодек пишет обратно текст state, прочитанный из URL, как он пришёл, —
  повторённый ключ тоже, после остальных ключей. Кодируется только
  построенный state. Текст по-прежнему проверяет route (`reportSearch`), и
  отклонённый текст не исполняется.
- Адрес прежнего читателя в `redirect` и в history вкладки не стирается:
  state несёт только значения колонок `none` (SI-08), и страницу по нему
  отвечает сервер под новой session.

## Исправление

- `web/src/router.tsx`: подписка `onResolved` — `dropDrillBlock()`,
  `clearRollbackNotice()`, `queryClient.clear()`, `router.clearCache()` при
  показе `/login`. `onUnauthenticated` не уводит вкладку, которая уже на
  `/login`.
- `web/src/lib/drill-block.ts`: `dropDrillBlock()`.
- `web/src/lib/report-state.ts`: `stringifySearch` не кодирует строку и
  список строк `params`, `sort`, `path` повторно; список идёт в URL ключами,
  как id.
- `web/tests/disclosure-browser.spec.ts` (из worktree, 3 теста). Спека
  создаёт своих author, двух viewer и свою connection на базу `northwind` с
  `can_use` только для своего автора; seed, его учётные записи и отчёты не
  меняются.
  Env — `SQLPLUS_TARGET_PASSWORD_E2E`. Тела потоков читает `stream-body.ts`.
  afterAll выводит отчёты из публикации и деактивирует пользователей и
  connection.
- `web/tests/report-state.spec.ts`: тест кодека — адрес из URL записывается
  обратно как пришёл.

## Тесты

`web/tests/disclosure-browser.spec.ts`. Носители — два отчёта: категории со
связью по `category_id` на товары категории. В каждом колонки `none`, `pii` и
`secret` с новыми для каждого прогона sentinel-литералами SQL. Первый
читатель видит оба отчёта без `can_view_pii`, экспортирует категории;
следующий читатель прав не имеет.

1. View, export и drill: `none` — значение, `pii` и `secret` — `***` в
   ячейках и в accessibility tree; raw нет нигде во вкладке и в CSV. Logout,
   вход следующего читателя: на экране входа и в каталоге нет ни одного
   значения, названия отчёта и имени прежнего; Back к категориям — GET отчёта
   `403`, экран «Недостаточно прав», ни одного run, drill и export.
2. 401 на цели drill: session закрыта на сервере, Ctrl+K уводит на
   `/login?redirect=/r/<цель>?…`, на экране входа нет ничего от прежнего, вход
   следующего читателя — GET цели `403`.
3. Logout-all после Back к категориям: Forward к цели для следующего
   читателя — `403`.

`web/tests/report-state.spec.ts`: `stringifySearch(parseSearch(q)) === q` для
построенного state и для отклоняемого текста: `AAAA`, текст у предела
длины, повторённый `params`, повторённый `path` у предела. Route отклоняет
каждый такой текст.

## Проверки 2026-10-26

- iMac, Chromium: `disclosure-browser.spec.ts` и `report-state.spec.ts` —
  9 passed.
- RED на HEAD (`router.tsx` и `drill-block.ts` из HEAD) — 3 failed: тесты 1
  и 3 не дожидаются GET отчёта, тест 2 — `redirect=/`.
- Мутации:
  - без `router.clearCache()` — 3 failed, убита;
  - кодек из HEAD — тест 2 и тест кодека, убита;
  - без проверки `/login` в `onUnauthenticated` — тест 2, убита;
  - без `queryClient.clear()` в подписке — выжила;
  - без `dropDrillBlock()` — выжила.

  Обе выжившие эквивалентны: queries очищает каждый путь на `/login` и вход,
  блок drill берёт грид цели, а `drillNavigation` гасит его на следующей
  навигации, до грида следующего читателя. `clearRollbackNotice()` не
  мутировался: ни один тест не оставляет notice до logout, notice живёт не
  дольше 30 с, и его забирает редактор.

- Весь браузерный набор на iMac — 323 passed. Повторённый ключ state кодек
  стал писать обратно уже после этого прогона: `report-state.spec.ts`,
  `report-integration.spec.ts` и `disclosure-browser.spec.ts` — 23 passed.
  Мутация «список текстов кодируется заново» убита тестом кодека
  (`?params=WyJlMzAiLCJlMzAiXQ` вместо `?params=e30&params=e30`).
- Windows: `tools/web_gate.py static` OK, корневой `tests/` — 255 passed и
  1 skipped, `test_loop.py` — 1 passed, `git diff --check` чисто.

## Границы

- Адрес прежнего читателя остаётся в `redirect` экрана входа и в history
  вкладки. Значения в нём — только колонок `none`, ответ по нему даёт сервер.
- Редактор с несохранёнными изменениями спрашивает «Покинуть редактор?»
  (`useBlocker`) и при уходе на `/login` после logout или 401. Session на
  сервере к этому моменту уже закрыта. Если автор откажется, вкладка останется
  в редакторе с его текстом, и подписка на `/login` не сработает до
  следующего ухода на экран входа. В браузере этот путь не проверялся.
- Вкладки одного origin делят cookie session: logout в одной вкладке другая
  узнаёт по первому 401.
- Скачанный CSV — файл пользователя вне вкладки, его строки уже masked.
- Корпус проверяет Chromium и `vite preview`; production-раздача — S14a.
