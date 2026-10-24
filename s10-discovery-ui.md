# S10 — discovery в оболочке

Срез 2026-10-23 поверх WIP S10, без commit/push и MyFlow.
Предыдущий срез: [core guard](s10-extension-guard.md).

## Поведение

- Shell author/admin читает GET `/api/v1/extensions?kind=nl&limit=100`.
  Viewer не отправляет discovery; прямой `/ask` перенаправляется на 403.
- «Спросить» появляется в desktop/mobile navigation только при непустом
  успешном ответе. Пустой реестр на `/ask` даёт application 404.
- Query key включает principal и pathname; страницы не сохраняют старую
  доступность при уходе. Переходы, включая Back, перечитывают реестр.
  Shell и `/ask` используют общий запрос. Периодического polling нет.
- Ошибка discovery скрывает пункт и не блокирует остальные страницы;
  `/ask` показывает безопасную ошибку и явную кнопку повтора.
- Пока X1 adapter отсутствует, enabled registry открывает состояние
  «Сервис вопросов пока недоступен» с возвратом в каталог. Это локальное
  состояние core, не HTTP 503 и не проверка доступности provider.
  Форма вопроса, selector, пагинация выбора сервиса и ответ — этап X1.
  Для проверки наличия enabled rows достаточно первой страницы discovery.

## Проверки

- До реализации: 2 ожидаемых отказа (нет ссылки; viewer получает 404),
  1 passed. После реализации: `tests/extensions-discovery.spec.ts` —
  **3 passed**, 11.9 с на iMac, `SQLPLUS_S10_EXIT=0`.
- Реальный API: create enabled → ссылка → disable → переход в каталог
  и Back → 404. Проверены admin/author/viewer и пустой реестр.
  Тест удаляет только созданную им запись в отдельной fixture БД.
- Author: 1440/390 px, axe violations отсутствуют, horizontal overflow
  отсутствует, пункт доступен в мобильном sheet; browser pageErrors пуст.
  Axe incomplete отдельно не разобраны, полной WCAG-приёмки не заявлено.
- Снимки `docs/img/s10-discovery-{1440,390}.png` просмотрены.
- `python tools/web_gate.py static`: exit 0 (typecheck, Prettier, api:check).
- Регрессия `tests/foundation.spec.ts`: **29 passed**, 36.1 с на iMac,
  `SQLPLUS_S10_EXIT=0`, `.tmp/s10-discovery-ui-foundation.log`:
  session/logout/401, Ctrl+K, роли, темы, mobile, accessibility, CSP/HSTS.
- `git diff --check` и Prettier для обновлённого web README: exit 0.
- Логи `.tmp/s10-discovery-ui-{red,green}.log`. Удалённый runner завершился
  с кодом 0, остановил свой PG16, PG14 listener не менялся. Внешний запуск
  PowerShell вернул 1 при предупреждении Vite в stderr; результат тестов
  подтверждён удалённым completion marker и итогом Playwright.

## Осталось

- UI управления реестром `/admin/extensions` и общий DoD S10.
- X1 transport и полный интерфейс вопросов остаются отдельным треком.
- Полный API/browser набор и сбой discovery в браузере не проверялись.
