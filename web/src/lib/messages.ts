import { ApiError } from '@/api/client'

export class FormError extends Error {
  constructor(public key: 'auth.password_policy' | 'auth.password_mismatch') {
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
  'service.unavailable': 'SQLplus временно недоступен. Повторите позже.',
  'auth.csrf': 'Не удалось подтвердить сеанс. Повторите действие.',
  'common.error': 'Не удалось выполнить действие.',
}

export function messageFor(error: unknown, login = false) {
  if (error instanceof FormError)
    return { key: error.key, text: messages[error.key]! }
  if (!(error instanceof ApiError))
    return {
      key: 'service.unavailable',
      text: messages['service.unavailable']!,
    }
  const detail = error.envelope.details.message_key
  let key =
    typeof detail === 'string' && messages[detail] ? detail : 'common.error'
  if (login && error.status === 401) key = 'auth.invalid'
  else if (error.status === 423) key = 'auth.locked'
  else if (error.status === 503) key = 'service.unavailable'
  else if (error.envelope.error_class === 'csrf') key = 'auth.csrf'
  const trace =
    key === 'common.error' && /^[0-9a-f-]{36}$/.test(error.envelope.trace_id)
      ? ` Код: ${error.envelope.trace_id}.`
      : ''
  return { key, text: messages[key]! + trace }
}
