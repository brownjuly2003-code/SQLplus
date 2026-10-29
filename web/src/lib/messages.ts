import { ApiError } from '@/api/client'

export class FormError extends Error {
  constructor(
    public key:
      | 'auth.password_policy'
      | 'auth.password_mismatch'
      | 'connection.secret_required'
      | 'extension.auth_required'
      | 'run.invalid_parameter'
      | 'report.drill_depth_limit'
      | 'report.drill_state_limit'
      | 'export.invalid_file'
      | 'export.revision_changed'
      | 'publication.incompatible_contract_hidden',
    public parameter?: string,
  ) {
    super(key)
  }
}

const messages: Record<string, string> = {
  'auth.invalid':
    'Неверный логин или пароль. После пяти неудачных попыток вход блокируется на 15 минут.',
  'auth.password_policy': 'Используйте пароль длиной от 15 до 1024 символов.',
  'auth.password_mismatch': 'Пароли не совпадают.',
  'auth.reset_token_invalid':
    'Ссылка недействительна или срок её действия истёк.',
  'auth.rate_limited':
    'Слишком много попыток входа с этого адреса. Подождите минуту и повторите.',
  'request.invalid': 'Запрос содержит неверные данные.',
  'connection.tls_required':
    'Для удалённого сервера выберите режим SSL verify-full: только он проверяет сертификат и имя сервера.',
  'connection.secret_required':
    'При смене хоста или порта введите секрет заново: сохранённый не отправляется на новый адрес.',
  'extension.auth_required':
    'При смене адреса сервиса замените или удалите токен: сохранённый не отправляется на новый адрес.',
  'draft.conflict':
    'Черновик изменён в другой сессии. Перезагрузите его перед сохранением.',
  'seal.sort_contract_required':
    'Задайте полный контракт сортировки и tie-breaker для всех ключевых колонок на вкладке «Колонки».',
  'seal.invalid_sort_contract':
    'Исправьте колонки, направление и tie-breaker в контракте сортировки на вкладке «Колонки».',
  'seal.invalid_presentation':
    'Исправьте вид отчёта, настройки графика или форматы на вкладке «Визуализация».',
  'seal.preview_required':
    'Предпросмотр отсутствует или устарел. Выполните предпросмотр перед Seal.',
  'seal.noncanonical_sql':
    'Сохраните SQL в редакторе и повторите предпросмотр.',
  'seal.invalid_parameter_contract':
    'Исправьте определения параметров на вкладке «Дизайн».',
  'idempotency.conflict':
    'Ключ действия уже использован с другими данными. Проверьте результат и подтвердите новое действие.',
  'publication.incompatible_contract':
    'Публикация отклонена: контракты связанных отчётов несовместимы. Проверьте перечисленные отчёты.',
  'publication.incompatible_contract_hidden':
    'Публикация отклонена: новый контракт несовместим со связями из отчётов, которые вам недоступны. Обратитесь к администратору.',
  'resource.conflict':
    'Состояние отчёта изменилось. Перезагрузите актуальные данные перед новым действием.',
  'service.unavailable': 'SQLplus временно недоступен. Повторите позже.',
  'auth.csrf': 'Не удалось подтвердить сеанс. Повторите действие.',
  'common.error': 'Не удалось выполнить действие.',
  'run.invalid_parameter': 'Проверьте значение параметра.',
  'run.denied': 'Нет прав на выполнение отчёта.',
  'run.timeout':
    'Время выполнения отчёта истекло. Уточните параметры и повторите.',
  'run.queue_timeout': 'Очередь занята. Повторите позже.',
  'run.schema_drift': 'Схема источника изменилась. Отчёт требует обновления.',
  'run.connection': 'Не удалось получить данные отчёта. Повторите запрос.',
  'run.unsupported_output_type': 'Тип данных источника не поддерживается.',
  'run.draft_conflict':
    'Версия черновика изменилась во время предпросмотра. Перезагрузите черновик и повторите.',
  'run.connection_unavailable': 'Источник данных недоступен. Повторите позже.',
  'run.driver_error': 'Источник не смог вернуть результат.',
  'run.byte_cap_too_small': 'Результат не помещается в установленный лимит.',
  'run.sql_rejected': 'SQL не прошёл проверку.',
  'run.cancelled': 'Экспорт отменён.',
  'run.aborted': 'Экспорт прерван на сервере.',
  'export.invalid_file':
    'Не удалось подтвердить целостность CSV. Повторите экспорт.',
  'export.revision_changed':
    'Опубликованная ревизия изменилась. Обновите страницу перед экспортом.',
  'report.drill_depth_limit': 'Достигнута максимальная глубина переходов: 5.',
  'report.drill_state_limit':
    'Цепочка переходов не помещается в адрес страницы. Вернитесь на уровень выше.',
  parse_error: 'Ошибка синтаксиса SQL.',
  one_select_statement_required: 'Нужен один запрос SELECT.',
  multiple_statements_not_allowed: 'Допустим только один SQL-запрос.',
  data_modification_not_allowed:
    'Изменение данных запрещено, в том числе внутри WITH.',
  select_into_not_allowed: 'SELECT INTO запрещён.',
  row_locking_not_allowed: 'Блокировка строк запрещена.',
  function_not_allowed: 'Запрос использует запрещённую функцию.',
  nul_character_not_allowed: 'SQL содержит недопустимый нулевой символ.',
  unpaired_surrogate_not_allowed: 'SQL содержит недопустимый символ Unicode.',
  unterminated_block_comment: 'Не закрыт блок комментария.',
  unterminated_escape_string: 'Не закрыта строка с экранированием.',
  unterminated_unicode_string: 'Не закрыта строка Unicode.',
  unterminated_quoted_identifier: 'Не закрыты кавычки имени.',
  unterminated_standard_string: 'Не закрыта строка SQL.',
  unterminated_dollar_quote: 'Не закрыта строка с dollar-кавычками.',
  parameter_left_boundary_required: 'Отделите параметр от предыдущего имени.',
  parameter_name_too_long: 'Имя параметра длиннее 128 символов.',
  parameter_metadata_missing:
    'Добавьте определение параметра, используемого в SQL.',
  parameter_metadata_unused: 'Параметр задан, но не используется в SQL.',
  parameter_type_not_allowed: 'Тип параметра не поддерживается.',
  native_placeholder_reserved:
    'Используйте именованные параметры :name вместо $1.',
  string_continuation_comment_not_supported:
    'Комментарий между частями строкового литерала не поддерживается.',
  duplicate_output_alias: 'Имена колонок результата не должны повторяться.',
  output_alias_required: 'Задайте явное имя каждой колонки результата.',
  invalid_sort_contract: 'Сортировка ссылается на отсутствующую колонку.',
  invalid_link_source: 'Проверьте колонки, используемые в связях.',
}

export function messageFor(error: unknown, login = false) {
  if (error instanceof FormError)
    return {
      key: error.key,
      text:
        messages[error.key]! +
        (error.parameter ? ` Параметр: ${error.parameter}.` : ''),
    }
  if (!(error instanceof ApiError))
    return {
      key: 'service.unavailable',
      text: messages['service.unavailable']!,
    }
  const detail = error.envelope.details.message_key
  // Own keys only: `constructor` or `__proto__` from a response is no message.
  let key =
    typeof detail === 'string' && Object.hasOwn(messages, detail)
      ? detail
      : Object.hasOwn(messages, `run.${error.envelope.error_class}`)
        ? `run.${error.envelope.error_class}`
        : 'common.error'
  if (login && error.status === 401) key = 'auth.invalid'
  // Only the ingress limits the rate (deploy/nginx/sqlplus.conf), and only login.
  else if (login && error.status === 429) key = 'auth.rate_limited'
  else if (
    error.envelope.error_class === 'invalid_request' &&
    detail === undefined
  )
    key = 'request.invalid'
  else if (error.status === 503 && key === 'common.error')
    key = 'service.unavailable'
  else if (error.envelope.error_class === 'csrf') key = 'auth.csrf'
  else if (error.envelope.error_class === 'denied') key = 'run.denied'
  else if (error.envelope.error_class === 'idempotency_conflict')
    key = 'idempotency.conflict'
  const trace =
    (key === 'common.error' || key === 'run.driver_error') &&
    /^[0-9a-f-]{36}$/.test(error.envelope.trace_id)
      ? ` Код: ${error.envelope.trace_id}.`
      : ''
  const name =
    error.envelope.error_class === 'invalid_parameter' &&
    typeof error.envelope.details.name === 'string'
      ? ` Параметр: ${error.envelope.details.name}.`
      : ''
  const position = error.envelope.details.position
  const location =
    error.envelope.error_class === 'sql_rejected' &&
    position &&
    typeof position === 'object' &&
    'line' in position &&
    'column' in position &&
    Number.isInteger(position.line) &&
    Number.isInteger(position.column)
      ? ` строка ${position.line}, столбец ${position.column}.`
      : ''
  return { key, text: messages[key]! + name + location + trace }
}
