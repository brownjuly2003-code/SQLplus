import type { AdminRun, RunFilters } from '@/api/client'
import { InvalidSearch } from './navigation'

export const runStates: Record<AdminRun['status'], string> = {
  running: 'Выполняется',
  succeeded: 'Успешно',
  failed: 'Ошибка',
  cancelled: 'Отменён',
  aborted: 'Прерван',
}

export const runErrors: Record<NonNullable<AdminRun['error_class']>, string> = {
  invalid_parameter: 'Неверный параметр',
  denied: 'Нет прав',
  sql_rejected: 'SQL отклонён',
  timeout: 'Превышено время выполнения',
  byte_cap: 'Превышен лимит размера',
  queue_timeout: 'Очередь занята',
  schema_drift: 'Схема источника изменилась',
  draft_conflict: 'Черновик изменился',
  connection: 'Источник недоступен',
  driver: 'Ошибка источника',
  cancelled: 'Отменён до завершения',
  deadline_reaper: 'Прерван сервером по сроку',
}

export const runCompleteness: Record<
  NonNullable<AdminRun['completeness']>,
  string
> = {
  complete: 'Полный результат',
  complete_empty: 'Пустой результат',
  truncated: 'Результат усечён',
}

export const runKinds: Record<AdminRun['kind'], string> = {
  view: 'Просмотр',
  preview: 'Предпросмотр',
  drill: 'Переход',
  export: 'Экспорт CSV',
  ext: 'Расширение',
}

// Outcomes that SCREENS §2.3 names as Admin run-row states.
const outcomeKeys: Partial<Record<string, string>> = {
  timeout: 'run.timeout',
  queue_timeout: 'run.queue_timeout',
  schema_drift: 'run.schema_drift',
  truncated: 'run.truncated',
}

export function outcomeKey(
  run: Pick<AdminRun, 'error_class' | 'completeness'>,
) {
  return outcomeKeys[run.error_class ?? run.completeness ?? '']
}

export const identityKeys = ['user_id', 'report_id', 'connection_id'] as const

const idPattern = /^[1-9][0-9]{0,18}$/
export const tracePattern =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const timestampPattern =
  /^([0-9]{4})-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.([0-9]{1,6}))?Z$/

/** An RFC 3339 UTC instant the API accepts, padded to compare as text. */
export function instantKey(value: string): string | null {
  const match = timestampPattern.exec(value)
  if (!match || match[1] === '0000') return null
  const date = new Date(value)
  if (
    Number.isNaN(date.getTime()) ||
    date.toISOString().slice(0, 19) !== value.slice(0, 19)
  )
    return null
  return `${value.slice(0, 19)}.${(match[2] ?? '').padEnd(6, '0')}Z`
}

export function runsSearch(search: Record<string, unknown>): RunFilters {
  for (const [key, value] of Object.entries(search)) {
    if (value === undefined) continue
    if (typeof value !== 'string' || !value) throw new InvalidSearch()
    if ((identityKeys as readonly string[]).includes(key)) {
      if (!idPattern.test(value) || BigInt(value) > 9223372036854775807n)
        throw new InvalidSearch()
    } else if (key === 'status') {
      if (!Object.hasOwn(runStates, value)) throw new InvalidSearch()
    } else if (key === 'error_class') {
      if (!Object.hasOwn(runErrors, value)) throw new InvalidSearch()
    } else if (key === 'completeness') {
      if (!Object.hasOwn(runCompleteness, value)) throw new InvalidSearch()
    } else if (key === 'trace_id') {
      if (!tracePattern.test(value)) throw new InvalidSearch()
    } else if (key === 'started_from' || key === 'started_to') {
      if (instantKey(value) === null) throw new InvalidSearch()
    } else if (key === 'cursor') {
      if (/[\u0000-\u001f\u007f]/.test(value)) throw new InvalidSearch()
    } else throw new InvalidSearch()
  }
  const { started_from: from, started_to: to } = search
  if (
    typeof from === 'string' &&
    typeof to === 'string' &&
    instantKey(from)! > instantKey(to)!
  )
    throw new InvalidSearch()
  return search as RunFilters
}

function pad(value: number, length = 2) {
  return String(value).padStart(length, '0')
}

/** The value of a datetime-local control for a UTC instant, in local time. */
export function localInput(value: string | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  return (
    `${pad(date.getFullYear(), 4)}-${pad(date.getMonth() + 1)}-` +
    `${pad(date.getDate())}T${pad(date.getHours())}:` +
    `${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  )
}

/** The canonical UTC instant of a datetime-local value, or null. */
export function utcInstant(value: string): string | null {
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?$/.test(value))
    return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  const instant = date.toISOString().replace('.000Z', 'Z')
  return instantKey(instant) === null ? null : instant
}

export function localTime(value: string | null) {
  return value ? new Date(value).toLocaleString('ru-RU') : '—'
}

export function duration(value: number | null) {
  if (value === null) return '—'
  return value < 10_000
    ? `${value.toLocaleString('ru-RU')} мс`
    : `${(value / 1000).toLocaleString('ru-RU', { maximumFractionDigits: 1 })} с`
}

const rowWords: Partial<Record<Intl.LDMLPluralRule, string>> = {
  one: 'строка',
  few: 'строки',
}
const plural = new Intl.PluralRules('ru-RU')

export function rowCount(count: number) {
  return `${count.toLocaleString('ru-RU')} ${rowWords[plural.select(count)] ?? 'строк'}`
}

export function size(bytes: number) {
  if (bytes < 1024) return `${bytes.toLocaleString('ru-RU')} Б`
  const units = ['КБ', 'МБ', 'ГБ']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toLocaleString('ru-RU', { maximumFractionDigits: 1 })} ${units[unit]}`
}
