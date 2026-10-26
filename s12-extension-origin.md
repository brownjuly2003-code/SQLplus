# S12 — token extension при смене origin (находка 8 ревью 2026-10-24)

Срез 2026-10-26 поверх `3747dfa`, без MyFlow. Находка —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md).

- [x] Решить, что считается сменой адреса и что делает PATCH без `auth`.
- [x] Исправить PATCH extension и форму реестра, показать RED и мутации.
- [x] Привести `API.md`, `EXTENSIONS.md`, спецификацию, `SECURITY.md` и
      `SCREENS.md` к коду.

## Находка

`PATCH /api/v1/admin/extensions/{extension_id}` с новым `base_url` без поля
`auth` сохранял `auth_ref` (`admin_extensions.py`, `patch_extension`). Когда
X1 добавит HTTP-адаптер, bearer token этой row уйдёт на новый адрес — тот же
класс, что PATCH host или port connection без secret (S12-TARGET-06). Сейчас
адаптера нет, и token никуда не отправляется: находка латентная, а её
закрытие — критерий входа X1.

## Решение

Решение принял оркестратор, по образцу S12-TARGET-06.

- Граница — origin: scheme, host и порт; у `http` и `https` без порта —
  порты 80 и 443. Host сравнивается после разбора URL, то есть без учёта
  регистра. Другой
  path или query того же origin token сохраняет: это тот же сервер.
- PATCH, который переносит `base_url` row с сохранённым `auth_ref` на другой
  origin без поля `auth`, — `400 invalid_request` с
  `details.message_key=extension.auth_required` под блокировкой строки, ни
  одно поле тела не записано. С `auth` — новым token или `null` — PATCH
  проходит. Тихо очищать `auth_ref` API не стал: admin не заметил бы, что
  extension осталось без token.
- Row без token переносится свободно: уходить нечему.
- Сохранённый URL, который не разбирается (столбец пускает
  `https://host:bad`, API такой не пишет), считается другим origin.
- Форма реестра до запроса переключает действие с токеном на «Заменить» и
  показывает `extension.auth_required`, как форма подключения с
  `connection.secret_required`. Браузер сравнивает `URL.origin`; где он
  нормализует адрес иначе, чем Python (IDNA, запись IPv6), решает API, и форма
  показывает тот же ключ из ответа.

## Исправление

- `api/src/sqlplus/routes/admin_extensions.py`: `_origin(url)` и проверка в
  `patch_extension` после блокировки строки.
- `web/src/pages/admin-extensions.tsx`: `sameOrigin` и проверка в `submit`;
  `web/src/lib/messages.ts`: ключ `extension.auth_required`.
- `docs/API.md` (Extensions CRUD), `docs/EXTENSIONS.md` §8: правило PATCH.
- `docs/specs/admin.md`: requirement и scenario SEC-S10-07.
- `docs/SECURITY.md`: строка SEC-S10-07 в §7.11.
- `docs/SCREENS.md`: текст ключа, абзац §8.4 и строка PATCH в таблице
  вызовов.
- `docs/SPECS_INDEX.md`: строка SEC-S10-07; `tests/test_specs_coverage.py`:
  во вселенной SEC 72 ID.

## Тесты

`api/tests/test_extension_origin_s12.py`:

- другой host, scheme, scheme при том же порту 443, порт, host с точкой в
  конце и subdomain без `auth`, отдельно и вместе с `name` и `enabled`, —
  `400` с `extension.auth_required`, row побайтно прежняя, token не в ответе;
- прежний URL, другой path, другой query, явный порт 443 и host в другом
  регистре — `200`, token прежний;
- другой origin с новым token и с `auth=null` — `200`; row без token — `200`;
- сохранённый URL с нечисловым портом — `400` на перенос даже на прежний
  адрес, rename такой row — `200`.

`web/tests/admin-extensions.spec.ts`, тест «a new origin asks for the token
before PATCH, the same origin keeps it»: другой path уходит одним PATCH без
`auth`, token настроен; другой origin с «Сохранить текущий» PATCH не
отправляет, показывает `extension.auth_required` и выбирает «Заменить»; с
новым token уходит PATCH с `base_url` и `auth`; прямой PATCH API без `auth` —
`400`.

## Проверки 2026-10-26

- RED на HEAD (`3747dfa`): 7 из 13 случаев нового файла упали — шесть
  переносов на другой origin и неразборчивый URL дали `200`.
- Мутации API — по прогону нового файла на копии дерева, все восемь убиты:
  без проверки; любая смена URL вместо смены origin (4 случая); origin без
  scheme (`http://…:443`); без порта (`:8443`); без порта по умолчанию
  (`:443`); неразборчивый URL как прежний origin; проверка row без token;
  проверка и при `auth` в теле.
- Мутация формы — проверка до запроса выключена: новый браузерный тест упал,
  действие осталось «Сохранить текущий», хотя API ответил `400`.
- Focused на iMac: новый файл, `test_admin_extensions_s10.py` и
  `test_web_profile_s12.py` — 48 passed; `admin-extensions.spec.ts` и
  `extensions-discovery.spec.ts` — 9 passed. Оба прогона шли до того, как
  условие `moved` упростилось до одного сравнения (`None` и так не равен
  origin); упрощённый код проверен мутациями и полным набором.
- Весь API-набор на iMac — 1809 passed и 1 skipped за 399 с.
- Windows: `web_gate.py static` (tsc, Prettier, сверка OpenAPI) зелёный;
  корневой `tests/` — 255 passed и 1 skipped; `ruff format --check` и
  `ruff check` (0.15.22) чисты; `git diff --check` чист.

## Границы

- Пока нет X1, token не отправляется никуда, и правило защищает будущий
  адаптер. Redirect upstream закрывает контракт адаптера X1: provider отвечает
  на URL напрямую, redirect не меняет destination token (`EXTENSIONS.md`
  §4.1).
- Сравнение origin консервативно: разные записи одного адреса (IPv6,
  punycode и Unicode) считаются разными origin, и PATCH требует `auth`.
- Тот же origin с другим path сохраняет token, даже если на этом host
  несколько сервисов: граница доверия bearer token — origin.
