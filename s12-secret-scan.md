# S12 — secret scan репозитория (S12-SUPPLY-01)

Срез 2026-10-26 поверх `aef3072`, без MyFlow. Повод — остаток DoD S12:
в S12-SUPPLY-01 (`docs/SECURITY.md` §10) secret scan не делал ни один
инструмент и ни один workflow.

- [x] Зафиксировать CLI-контракт тестами до реализации.
- [x] Реализовать скан рабочего дерева и всей истории, allowlist по SHA-256.
- [x] Прогнать скан на репозитории, разобрать находки, подключить workflow.

## Решение

Решение принял оркестратор.

- Свой инструмент `tools/secret_scan.py`, Python 3.11+, только стандартная
  библиотека, как `supply_check.py`. Gitleaks и trufflehog не установлены, а
  скачивать бинарник ради проверки поставки — сама по себе supply-зависимость.
- Правила по формату, без энтропии: ключи GitHub, OpenAI, Anthropic, AWS,
  Slack, Google, Stripe live, npm, PyPI, xAI, z.ai; private key (PEM, OpenSSH,
  PGP); JWT; пароль в userinfo URL перед `@`, кроме шаблонов `{x}`, `${X}`,
  `$X`, `%s`, `***`; `SQLPLUS_SECRET_KEY` и `SQLPLUS_TARGET_PASSWORD_*`
  в присваивании; файлы ключей по имени (`.env` кроме `.env.example`,
  `.sample`, `.template`; `.key`, `.p12`, `.pfx`, `.jks`, `.keystore`,
  `.kdbx`, `.ppk`; `id_rsa` и родственные, `.pgpass`, `.netrc`, `.pypirc`).
- Пароль в обычном присваивании (`password = "..."`) правилом не стал: проба
  нашла 95 таких мест в дереве, все тестовые пароли, и allowlist из них
  перестал бы что-то значить. Остаток записан в `SECURITY.md` §9.
- Без флага — tracked и untracked, не попавшие под ignore, файлы рабочего
  дерева. `--history` добавляет каждый blob всех refs (`git log --all -m
  --raw`: и разрешения конфликтов merge), каждый путь — для правила по имени —
  и каждый commit message. Находку, которую уже назвало дерево, история не
  повторяет.
- Вывод — место, правило и SHA-256 совпадения, значения нет; пробелы и
  управляющие символы пути экранируются (`\x0a`), чтобы имя файла не подделало
  строку вывода. Некорректный allowlist, каталог вне корня репозитория и
  ошибка git — одна строка без входных данных.
- Allowlist (`docs/security/s12-secrets/allowlist.json`) — пары правило и
  SHA-256 с причиной, строгая схема как у license policy. Пара, а не путь:
  sentinel в двух файлах и в старых версиях файла — одна запись. Запись,
  которой ничего не соответствует, — FAIL прогона с `--history`.
- Workflow `secret-scan.yml`: ubuntu, `fetch-depth: 0`, тесты и скан с
  `--history`; `concurrency`, `paths-ignore: '**.md'` и `timeout-minutes`
  по правилу новых workflow. `ci_local.py` выполняет его на iMac с полной
  историей, так что скан стоит перед каждым push с кодом.

## Результат на репозитории

`python tools/secret_scan.py --history --allowlist docs/security/s12-secrets/allowlist.json`
— `PASS files=520 blobs=1358 commits=142 allowlisted=13`, 5 с. Число blobs
совпало с независимой пробой через `git rev-list --objects --all`. Ключей
провайдеров, private key, JWT и файлов ключей нет ни в дереве, ни в истории.
Первый прогон `ci_local.py` нашёл пример userinfo с паролем в самой этой
заметке; строка переписана без литерала.

13 мест — 6 значений правила `url-credentials`, все sentinels или примеры на
адресах без сервера, каждое просмотрено: base_url и `SQLPLUS_PUBLIC_ORIGIN` с
userinfo, которые API отклоняет; DSN CLI-тестов на `127.0.0.1:9`; DSN на
свободный порт; malformed DSN S12-DISC-01; пример в `docs/EXTENSIONS.md`.
F-string `postgresql://sqlplus:{SENTINEL_DSN_PASSWORD}@` правило считает
шаблоном.

## Тесты

`tests/test_secret_scan.py` — 113 CLI-тестов на временных репозиториях:
каждое правило с местом и без значения в выводе, near misses и шаблоны,
файлы по имени и бинарное содержимое, untracked и ignored, удалённый файл,
сортировка, удалённый из дерева secret, другая ветка и commit message,
разрешение merge, gitlink, symlink наружу (кроме Windows), путь с управляющими символами и пробелом, CRLF,
allowlist (совпадение, пара правило и значение, stale, 20 некорректных
схем), каталог не в корне. Credentials в тестах собираются конкатенацией,
поэтому скан репозитория не находит собственные тесты.

RED: до реализации 108 тестов из 108 падали из-за отсутствующего CLI. 29
мутаций исходника убиты на iMac (Python 3.13.7, git 2.39.2), каждая
компилируется и отличается от исходника: бинарный пропуск, hints, номер
строки, шаблоны пароля, типы private key, `sk-ant-` в правиле OpenAI, регистр
и примеры `.env`, untracked и ignore, `-m` и `--all` у `git log`, commit
messages и их заголовки, порядок дерева и истории, gitlink, stale, экранирование,
корень репозитория, ключ allowlist, пять проверок схемы, числовая сортировка,
шаблон в env-правиле, переход по symlink. Windows — 111 passed до двух
последних случаев, iMac — 113 passed; actionlint 1.7.12 — exit 0.
`ci_local.py` — job `secret-scan/scan` PASS (тесты и скан с `--history`),
verdict INCOMPLETE: оба job `supply-snapshot` идут на `windows-latest`, их
раннер не выполняет; их файлы срез не менял.

## Граница

Закрыт secret scan S12-SUPPLY-01. Открыты утверждение license policy (решение
владельца), provenance artifacts поставки (S14a) и запуск workflow на GitHub.
