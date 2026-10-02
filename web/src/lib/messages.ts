import { ApiError } from '@/api/client'

export class FormError extends Error {
  constructor(
    public key:
      | 'auth.password_policy'
      | 'auth.password_mismatch'
      | 'run.invalid_parameter',
    public parameter?: string,
  ) {
    super(key)
  }
}

const messages: Record<string, string> = {
  'auth.invalid': 'Неверный логин или пароль.',
  'auth.locked': 'Вход временно заблокирован. Повторите позже.',
  'auth.password_policy': 'Используйте пароль длиной от 15 до 1024 символов.',
  'auth.password_mismatch': 'Пароли не совпадают.',
  'auth.reset_token_invalid':
    'Ссылка недействительна или срок её действия истёк.',
  'request.invalid': 'Запрос содержит неверные данные.',
  'draft.conflict':
    'Черновик изменён в другой сессии. Перезагрузите его перед сохранением.',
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
  let key =
    typeof detail === 'string' && messages[detail]
      ? detail
      : messages[`run.${error.envelope.error_class}`]
        ? `run.${error.envelope.error_class}`
        : 'common.error'
  if (login && error.status === 401) key = 'auth.invalid'
  else if (
    error.envelope.error_class === 'invalid_request' &&
    detail === undefined
  )
    key = 'request.invalid'
  else if (error.status === 423) key = 'auth.locked'
  else if (error.status === 503 && key === 'common.error')
    key = 'service.unavailable'
  else if (error.envelope.error_class === 'csrf') key = 'auth.csrf'
  const trace =
    key === 'common.error' && /^[0-9a-f-]{36}$/.test(error.envelope.trace_id)
      ? ` Код: ${error.envelope.trace_id}.`
      : ''
  const name =
    error.envelope.error_class === 'invalid_parameter' &&
    typeof error.envelope.details.name === 'string'
      ? ` Параметр: ${error.envelope.details.name}.`
      : ''
  return { key, text: messages[key]! + name + trace }
}
