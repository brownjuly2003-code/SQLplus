import type { ConnectionFilters } from '@/api/client'
import { InvalidSearch } from './navigation'

export function connectionsSearch(
  search: Record<string, unknown>,
): ConnectionFilters {
  for (const [key, value] of Object.entries(search)) {
    if (key === 'is_active') {
      if (typeof value !== 'boolean') throw new InvalidSearch()
    } else if (key === 'connection_id') {
      if (
        typeof value !== 'string' ||
        !/^[1-9][0-9]{0,18}$/.test(value) ||
        BigInt(value) > 9223372036854775807n
      )
        throw new InvalidSearch()
    } else if (key === 'search' || key === 'cursor') {
      if (
        typeof value !== 'string' ||
        !value ||
        /[\u0000-\u001f\u007f]/.test(value) ||
        (key === 'search' && [...value].length > 256)
      )
        throw new InvalidSearch()
    } else throw new InvalidSearch()
  }
  return search as ConnectionFilters
}

export const connectionBudgets = {
  row_cap: ['Строк в результате', 200000],
  byte_cap: ['Размер результата, байт', 67108864],
  cell_cap: ['Размер ячейки, байт', 65536],
  timeout_ms: ['Ожидание запроса, мс', 60000],
  overall_timeout_ms: ['Общее время, мс', 120000],
  lock_timeout: ['Ожидание блокировки, мс', 1000],
  idle_in_transaction_session_timeout: ['Простой транзакции, мс', 65000],
  queue_timeout_ms: ['Ожидание в очереди, мс', 10000],
} as const
