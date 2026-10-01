import type { ChartConfig, Column, ColumnFormat } from '../api/report-types'
import type { DataRow } from './report-data'

const decimal = /^(-?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i
const integerFormat = new Intl.NumberFormat('ru-RU', {
  maximumFractionDigits: 0,
})

export function formatCell(
  value: unknown,
  format: ColumnFormat | null,
): string {
  if (value === null || value === undefined) return '—'
  const raw = typeof value === 'object' ? JSON.stringify(value) : String(value)
  if (format?.kind === 'boolean')
    return value === true ? 'Да' : value === false ? 'Нет' : raw
  if (format?.kind !== 'number' && format?.kind !== 'percent') return raw
  const match = decimal.exec(raw)
  if (!match) return raw
  const fraction = match[3] ?? ''
  let coefficient = BigInt(match[2]! + fraction)
  const shift =
    format.decimals +
    (format.kind === 'percent' ? 2 : 0) +
    Number(match[4] ?? 0) -
    fraction.length
  if (shift >= 0) coefficient *= 10n ** BigInt(shift)
  else {
    const divisor = 10n ** BigInt(-shift)
    coefficient = (coefficient + divisor / 2n) / divisor
  }
  const scale = 10n ** BigInt(format.decimals)
  return (
    match[1] +
    integerFormat.format(coefficient / scale) +
    (format.decimals
      ? ',' + (coefficient % scale).toString().padStart(format.decimals, '0')
      : '') +
    (format.kind === 'percent' ? '\u00a0%' : '')
  )
}

export type ChartData =
  | {
      categories: string[]
      series: { name: string; data: [number, number | null, string][] }[]
    }
  | { error: string }

export function chartData(
  config: ChartConfig,
  columns: Column[],
  rows: DataRow[],
): ChartData {
  const x = columns.findIndex((column) => column.name === config.x)
  const y = columns.findIndex((column) => column.name === config.y)
  const group =
    config.series === null
      ? null
      : columns.findIndex((column) => column.name === config.series)
  if (
    [x, y, ...(group === null ? [] : [group])].some(
      (index) =>
        index < 0 ||
        !columns[index]!.visible ||
        columns[index]!.sensitivity !== 'none',
    )
  )
    return {
      error:
        'Настройки графика ссылаются на недоступную колонку. Данные доступны в таблице.',
    }
  const categories: string[] = []
  const indices = new Map<string, number>()
  const series = new Map<
    string,
    { name: string; points: Map<number, [number | null, string]> }
  >()
  for (const row of rows) {
    if (
      row.truncated_cells.some(
        (index) => index === x || index === y || index === group,
      )
    )
      return {
        error: 'Значения для графика обрезаны. Данные доступны в таблице.',
      }
    const category = row.values[x]
    const name = group === null ? null : row.values[group]
    if (
      [category, name].some(
        (value) =>
          value !== null &&
          !['string', 'number', 'boolean'].includes(typeof value),
      )
    )
      return {
        error:
          'Категория графика имеет неподдерживаемое значение. Данные доступны в таблице.',
      }
    const key = JSON.stringify(category)
    let index = indices.get(key)
    if (index === undefined) {
      index = categories.length
      indices.set(key, index)
      categories.push(formatCell(category, null))
    }
    const seriesKey = JSON.stringify(name)
    let bucket = series.get(seriesKey)
    if (!bucket) {
      bucket = {
        name: group === null ? columns[y]!.label : formatCell(name, null),
        points: new Map(),
      }
      series.set(seriesKey, bucket)
    }
    if (bucket.points.has(index))
      return {
        error:
          'В данных повторяются пары категории и серии. График отключён; данные доступны в таблице.',
      }
    const raw = row.values[y]
    let value: number | null = null
    if (raw !== null) {
      if (
        (typeof raw !== 'string' && typeof raw !== 'number') ||
        !decimal.test(String(raw)) ||
        !Number.isFinite(Number(raw))
      )
        return {
          error:
            'Значение оси не является конечным числом. Данные доступны в таблице.',
        }
      value = Number(raw)
      if (Number.isInteger(value) && !Number.isSafeInteger(value))
        return {
          error:
            'Число вне точного диапазона графика. Исходное значение сохранено в таблице.',
        }
    }
    bucket.points.set(index, [value, formatCell(raw, null)])
  }
  return {
    categories,
    series: [...series.values()].map((bucket) => ({
      name: bucket.name,
      data: categories.map((_, index) => [
        index,
        ...(bucket.points.get(index) ?? [null, '—']),
      ]),
    })),
  }
}
