# S12 — R3-ревью

R3 по `plan.md`: конец S12, `/security-review` и sol, threat model и
adversarial-корпус. Срез 2026-10-26 поверх `80f1152`, без MyFlow.

- [x] `/security-review` по ветке: 42 коммита `origin/main...HEAD`
      (merge-base `c568338`), с S12 (`58ba08f`) и концом S10.
- [ ] Проход sol по тому же диапазону.

## `/security-review`

Один субагент (Opus) читал код ветки: `api/src`, `web/src` без
`generated.ts`, `tools/supply_*.py`, `supply-snapshot.yml`,
`web/vite.config.ts`, всего около 9,5 тыс. добавленных строк. Порог — >80 %
уверенности в эксплуатации; documented accepted residual в `SECURITY.md`
находкой не считается, если код ему соответствует.

Итог: находок выше порога нет, фильтр ложных срабатываний запускать было не на
что. Находки ревью 2026-10-24 в текущем коде закрыты.

Проверено: сессии, вход, CSRF и reset-токены; drill, export, run status и
маскирование; seal, publish, ACL и catalog; admin API (guard, CSRF, SQL только
из allowlist, cursors с HMAC, DTO без секретов); targets (TLS-политика, `env_var`,
secret при смене host/port, `DISCARD ALL`); web (нет `dangerouslySetInnerHTML`,
`innerHTML`, `eval`, HTML-шаблонов grid); supply-скрипты и workflow.

Отклонено субагентом как не новое или ниже порога:

- connection с `env_var` другой connection на свой host — accepted residual
  S12-TARGET-06 в `SECURITY.md`, код ему соответствует;
- admin выпускает reset-link другому admin — полномочие admin, как у CLI;
- смена `dbname` или `username` без secret — разрешена контрактом
  S12-TARGET-06, пароль уходит только по SCRAM на тот же host и port;
- сравнение origin в PATCH `base_url` extension — исходящих запросов нет,
  endpoint только admin;
- formula guard CSV (`execution/stream.py:52`, S9a, в этой ветке) ставит
  apostrophe только перед `=`, `+`, `-`, `@`, как в `API.md`; ведущие TAB и
  CR, которые OWASP тоже перечисляет, не экранируются. Уверенность в
  эксплуатации ниже порога: нужен табличный редактор, который отрезает
  ведущий TAB или CR и вычисляет формулу. Передано sol.
