# S12 — XSS-корпус в браузере и CSP overlay (S12-WEB-01, часть 3)

Срез 2026-10-25 поверх `bbf03dc`, без MyFlow. Часть 1 (кэш и CORS) —
[s12-web-cache-cors.md](s12-web-cache-cors.md), часть 2 (scope cookie) —
[s12-web-cookie-scope.md](s12-web-cookie-scope.md); production-раздача HTML —
S14a. Корпус написал агент в worktree `agent-a221e2cf84cfc60bf` (ревью
2026-10-24, [s12-review-2026-10-24.md](s12-review-2026-10-24.md)) без запуска
в браузере; перенесён копией и доведён до зелёного на iMac.

- [x] Враждебные строки на каждой поверхности SPA, где печатается текст
      author, admin, target или API.
- [x] Ключ `message_key` из prototype.
- [x] CSP-нарушение модальных overlay Radix.
- [x] RED на HEAD, мутации, весь браузерный набор.
- [x] Находки набора: тело потока с `no-store`, прокрутка 100k, ввод формы
      подключения при refetch.

## Находки

1. Небезопасных sinks в `web/src` нет: ни `innerHTML`,
   `dangerouslySetInnerHTML`, `insertAdjacentHTML`, ни строковых
   `cellRenderer` — оба рендерера AG Grid возвращают React-элементы, tooltip
   ECharts — `renderMode: 'richText'` на canvas, темы AG Grid — CSS-файлы
   (`theme="legacy"`), без вставки `<style>`. Корпус это подтверждает.
2. `messageFor` выбирал текст по `messages[details.message_key]`: ключ
   `constructor`, `__proto__` или `toString` есть у любого object, и баннер
   ошибки печатал `function Object() { [native code] }` или
   `[object Object]`. Сейчас `message_key` задаёт только API, поэтому это не
   эксплуатируемо, но таблица сообщений не должна зависеть от prototype.
3. Каждый модальный overlay Radix — палитра Ctrl+K, меню пользователя,
   диалоги, Sheet — при открытии вставлял `<style>` блокировки прокрутки
   (`react-remove-scroll-bar` через `react-style-singleton`). CSP
   `style-src 'self'` его отклонял: нарушение CSP при каждом открытии, а
   страница за overlay продолжала прокручиваться. Наблюдение было записано в
   S8 («для S12»), drill-меню из-за него сделано немодальным.
4. Спека агента не проходила: автору спеки не выдан `can_use` на seed
   `northwind`, колонки после preview не sortable, а sort contract требует
   sortable, таблица отчёта — `grid "Данные отчёта"`, а не `table`; env —
   имя до S12-TARGET-06.
5. Весь браузерный набор: девять тестов `report-results`,
   `report-integration`, `report-performance`, `report-drill`,
   `report-drill-acceptance` и `authoring-preview` падали на
   `response.text()` с ошибкой `No data found for resource` из
   `Network.getResponseBody`. Причина — `no-store` на каждом ответе API
   (`eb1d55a`, часть 1): Chromium не хранит для DevTools тело такого
   ответа, если оно пришло больше чем одним chunk, и тесту нечего читать.
   Bisect: `report-results.spec.ts:60` проходит на `03dc95a`
   и падает на `eb1d55a`. Второе следствие того же заголовка: поток
   Preview, который приложение дочитало (баннер timeout, а не ошибка
   соединения), Chromium отмечает как `requestfailed` `ERR_ABORTED`, и
   `response.finished()` Playwright не завершается никогда. Два теста
   `authoring-preview` (timeout Preview и правка во время Preview) висят
   на HEAD в изоляции и проходят на `03dc95a`; в первом прогоне всего
   набора они прошли. Приложение не затронуто — поток читает оно само;
   ломалось только наблюдение теста через CDP. Десятый такой тест,
   `report-presentation.spec.ts:19`, упал только в третьем прогоне: в
   первых двух его поток пришёл одним chunk.
6. С работающей блокировкой прокрутки замер axe диалога в
   `authoring-links.spec.ts` (WCAG) видел диалог обрезанным: замер прячет
   `#root`, и с `overflow: hidden` от блокировки body получал высоту 0 px.
7. Тесты прокрутки 100k гонялись с собственным опросом: если блок шёл
   дольше 500 мс, `scrollBottomUntil` прокручивал ещё раз, грид просил
   следующий блок, и нужная строка уходила из отрисовки. Под нагрузкой
   всего набора так упал `report-integration.spec.ts:197`; задержка блока
   300 на 1,5 с воспроизводит это в изоляции.
8. `admin-connections-endpoint.spec.ts:101` упал в первом и четвёртом
   прогоне: введённый тестом порт вернулся к сохранённому, и сохранение не
   спросило секрет. Дефект формы, не теста (S10): деталь подключения
   монтировала форму заново по `dataUpdatedAt`. Созданная строка
   открывается из ответа POST, запрос сразу stale, и его refetch,
   пришедший после ввода, сбрасывал форму. Под нагрузкой набора refetch
   опаздывает; на медленном сервере admin теряет правку так же.

## Решение

Решение принял оркестратор.

- `messageFor` берёт ключ только если он собственный ключ таблицы
  (`Object.hasOwn`), иначе — `run.<error_class>` или `common.error`.
- `react-style-singleton` заменён своим модулем с теми же exports через
  alias в `web/vite.config.ts`: стили блокировки идут в constructed
  `CSSStyleSheet` в `document.adoptedStyleSheets`. Это CSSOM, `style-src` его
  не ограничивает — так же стилизует редактор CodeMirror (`style-mod`). CSP
  не меняется: ни `unsafe-inline`, ни nonce. Nonce для статического HTML
  shell был бы постоянным и ничего не защищал бы, hash не подходит — стиль
  содержит измеренную ширину scrollbar. Drill-меню осталось немодальным.
- `no-store` ради тестов не ослабляется: тесты читают тело run из записи
  потока в самой странице и считают запрос законченным и по
  `requestfailed`.
- Замер axe диалога снимает атрибут блокировки и возвращает его после.
- Открытая форма подключения не сбрасывается фоновым refetch: строку,
  пришедшую позже, покажет следующее открытие или своё сохранение.

## Исправление

- `web/src/lib/messages.ts`: `Object.hasOwn` для `message_key` и
  `run.<error_class>`.
- `web/src/lib/style-singleton.ts` (новый): `stylesheetSingleton`,
  `styleHookSingleton`, `styleSingleton` — семантика и счётчик как у
  `react-style-singleton` 2.2.3, `<style>` и `get-nonce` не используются.
- `web/vite.config.ts`: alias `react-style-singleton`. Пакет остаётся в
  `package-lock.json` и SBOM как зависимость `react-remove-scroll`, в бандл
  не попадает.
- `web/tests/xss-corpus.spec.ts` (из worktree): connection спеки с
  враждебным именем создаётся первой, `can_use` на неё получает только автор
  спеки, на ней же работают отчёты — ACL seed не меняется; sortable колонка
  sort contract; локатор грида; env `SQLPLUS_TARGET_PASSWORD_E2E`; timeout
  файла 180 с — beforeAll проверяет реальный target и публикует два отчёта;
  новый тест ключа из prototype. afterAll деактивирует connection.
- `web/tests/foundation.spec.ts`: тест блокировки прокрутки overlay.
- `web/tests/stream-body.ts` (новый): `keepStreamBodies` записывает поток
  NDJSON с `X-SQLplus-Trace-Id` так, как его читает приложение: reader,
  который приложение берёт у `response.body`, сообщает каждый chunk, сам
  поток и запрос не трогаются. `streamText` берёт запись по trace id
  ответа, остальные ответы и ответы `page.request` читает напрямую.
  `settled` ждёт конца запроса по `requestfinished` или `requestfailed`.
  Подключены в семи спеках вместо `response.text()` ответов страницы и в
  двух местах `authoring-preview` вместо `finished()`. Отвергнуты:
  `clone()` теряет тело, когда приложение прерывает fetch после чтения
  (drill), и вместе с потоком-посредником на месте `response.body`
  задерживал блоки грида так, что падали тесты прокрутки 100k.
- `web/tests/grid-scroll.ts`: `scrollBottomUntil` принимает `requested` и
  после запроса нужного блока больше не прокручивает; подключён в двух
  тестах 100k.
- `web/src/pages/admin-connections.tsx`: форма заполняется заново только
  после своего сохранения (ключ — счётчик сохранений) и сравнивает поля со
  строкой, из которой заполнена: refetch не сбрасывает ввод, а поле,
  которое admin не трогал, не откатывает правку другого admin.
  `admin-connections-endpoint.spec.ts:101` держит refetch до конца ввода,
  пока вторая session admin меняет `max_concurrency`.
- `web/tests/authoring-links.spec.ts`: замер axe диалога без
  `data-scroll-locked`.

## Тесты

`web/tests/xss-corpus.spec.ts`, 10 тестов, serial. Строки корпуса: `<img
onerror>`, `<script>`, `<svg onload>`, выход из атрибута, `</script>`,
RTL override; каждый обработчик вызывает `window.__xss()`. Поверхности:
title, description, folder, подпись колонки и ячейка грида, подпись оси и
`aria-label` графика (категории и серии — на canvas), label связи на вкладке
«Связи», палитра Ctrl+K, display name в меню пользователя, login и display
name в admin-списке, имена extension и connection в admin, `details.name`
баннера `invalid_parameter`, `message_key` = `constructor`, `__proto__`,
`toString`. После каждой поверхности: счётчик `__xss` = 0, ни одного
`securitypolicyviolation`, нет `img[src=x]`, `svg[onload]`, `javascript:`
href и `on*`-атрибутов во всём документе, включая порталы, title — статичный,
маркер виден как текст, нет `pageerror`.

`web/tests/foundation.spec.ts`, новый тест: палитра и подтверждение выхода
из меню пользователя блокируют прокрутку (`overflow: hidden` у body) и
снимают её после `Escape`, ни одного `securitypolicyviolation`.

## Проверки 2026-10-25 и 2026-10-26

- iMac, Chromium: `xss-corpus.spec.ts` и `foundation.spec.ts` — 40 passed.
- RED на HEAD с новыми тестами — 2 failed: баннер показывает
  `function Object() { [native code] }`, overlay не блокирует прокрутку.
  Тест палитры корпуса до alias падал на `style-src-elem`.
- Мутации, обе убиты: `detail in messages` вместо `Object.hasOwn` — тест
  ключа из prototype; sheet не попадает в `adoptedStyleSheets` — тест
  overlay.
- Сборка: scroll lock в бандле идёт через `replaceSync`, `<style>`
  `react-style-singleton` в бандле нет.
- Первый прогон всего браузерного набора на iMac — 300 passed, 12 failed,
  7 did not run: девять — чтение тела потока (находка 5, на HEAD так же),
  WCAG `authoring-links` (находка 6) и `admin-connections-endpoint.spec.ts:101`
  (находка 8; отдельно тогда 3 passed).
- Шесть спек с `stream-body.ts` — 58 passed.
- Второй прогон всего набора — 318 passed, 1 failed: гонка прокрутки
  (находка 7). С задержкой блока 300 на 1,5 с тест с `requested`
  проходит, без него падает так же, как в наборе.
- Третий прогон — 318 passed, 1 failed: `report-presentation.spec.ts:19`
  (находка 5); других чтений потока страницы в спеках нет. С
  `stream-body.ts` спека — 7 passed.
- 2026-10-26, четвёртый прогон — 318 passed, 1 failed: снова
  `admin-connections-endpoint.spec.ts:101` (находка 8). Тест с задержанным
  refetch на HEAD падает так же, как в наборе (порт 5433 вместо 5434).
  Мутанты убиты: база сравнения не зафиксирована — лишнее поле в PATCH;
  форма не заполняется после сохранения — старое `max_concurrency`. С
  исправлением — 1 passed, спеки подключений — 16 passed.
- Пятый прогон всего браузерного набора на iMac — 319 passed.
- Windows: `tools/web_gate.py static` OK, корневой `tests/` — 255 passed и
  1 skipped, `test_loop.py` — 1 passed, `git diff --check` чисто.

## Границы

- Корпус проверяет Chromium и `vite preview` с профилем CSP из
  `web/vite.config.ts`; production-раздача HTML — S14a.
- Ответы NL (`/ask`) в корпус не входят: transport и форма вопроса — X1.
- Alias зависит от того, что `react-remove-scroll` импортирует
  `react-style-singleton` по имени пакета; обновление Radix проверяет тест
  overlay в `foundation.spec.ts`.
- React 19 умеет вставлять `<style precedence>` — приложение их не рендерит.
