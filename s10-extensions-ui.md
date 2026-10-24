# S10 — интерфейс реестра расширений

Срез 2026-10-23 поверх WIP S10, без commit/push и MyFlow.
Предыдущий срез: [discovery UI](s10-discovery-ui.md).

## Поведение

- `/admin/extensions` и четвёртая вкладка админки. Author/viewer получают
  403 до admin data requests. Типы запросов/DTO — из generated OpenAPI.
- Список по 20 записей, enabled filter и D11 cursor в URL; reload/Back,
  первая/следующая страницы, пустое состояние и повтор ошибки чтения.
- Создание и карточка в диалоге: name, base_url, enabled, auth_configured.
  Карточка каждый раз читает GET detail; включение не проверяет provider.
- Токен write-only: сохранить текущий / заменить / удалить. Отсутствие
  auth в PATCH сохраняет токен; null отправляется только после отдельного
  подтверждения. Поле password пусто при открытии, очищается после отправки.
- PATCH включает только изменённые поля. Конфликт не закрывает форму.
  Во время записи форма/закрытие заблокированы, ref защищает от дубля.
- DELETE доступен только для сохранённой disabled записи, требует отдельного
  подтверждения. Сервер повторно проверяет enabled; stale delete даёт 409.
  После удаления фокус переходит на кнопку добавления, а не исчезающую строку.
- После записи/отказа обновляются список и discovery; mutations без retry.
  Клиент расширен методом DELETE с общими CSRF и обработкой пустого 204.

## Проверки

- До реализации: 3 red (маршрут и role guard отсутствовали).
- Финальный `tests/admin-extensions.spec.ts`: **5 passed**, 19.5 с на iMac,
  `SQLPLUS_S10_EXIT=0`, `.tmp/s10-extensions-ui-final.log`.
  Lifecycle на реальном API; токен create/keep/replace/clear; отмена удаления;
  discovery enable/disable; name conflict; stale enabled delete 409;
  author/viewer без admin request; 21 запись, cursor/reload/filter/Back.
- Промежуточные прогоны выявили ошибку тестового locator за модальным окном,
  изоляцию fixture и устаревший CSRF в тесте; исправлен продуктовый дефект
  возврата фокуса на удаляемую строку. Финальный прогон — четвёртый полный.
- Список и карточка: axe violations отсутствуют при 1440/390 px;
  весь документ без horizontal overflow, таблица прокручивается внутри региона.
  Снимки `docs/img/s10-extensions-{list,detail}-{1440,390}.png` просмотрены.
  Axe incomplete и тёмная тема отдельно не проверялись.
- `python tools/web_gate.py static`: exit 0 (typecheck, Prettier, api:check).
- Регрессия `tests/extensions-discovery.spec.ts`: **3 passed**, 11.8 с,
  `SQLPLUS_S10_EXIT=0`, `.tmp/s10-extensions-ui-discovery.log`.
- `pytest -q tests/test_specs_coverage.py tests/test_api_index.py`:
  **17 passed**. `git diff --check` и Prettier обновлённого README: exit 0.
- Runner остановил свой PG16, PG14 listener не менялся. Как в предыдущем
  срезе, внешняя PowerShell-обёртка возвращает 1 при stderr warning Vite;
  результат тестов подтверждён удалённым completion marker 0 и Playwright.

## Осталось

- Общая приёмка S10: admin создаёт viewer/подключение и видит первый запуск;
  отказ core extension guard и последующее реальное SQL-выполнение через UI.
- X1 transport, форма вопроса и save-to-draft остаются отдельным треком.
- Полный API/browser набор, медленная запись и сетевые сбои не проверялись.
