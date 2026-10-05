import { expect, test } from '@playwright/test'
import type { ChartConfig, Column } from '../src/api/report-types'
import { chartData, formatCell } from '../src/lib/report-presentation'

const columns: Column[] = ['month', 'amount', 'group'].map(
  (name, position) => ({
    name,
    pg_type: name === 'amount' ? 'numeric' : 'text',
    label: name,
    format: null,
    visible: true,
    sortable: false,
    is_key: false,
    sensitivity: 'none',
    position,
  }),
)
const config: ChartConfig = {
  type: 'line',
  x: 'month',
  y: 'amount',
  series: 'group',
  stacked: true,
}
const row = (index: number, ...values: unknown[]) => ({
  index,
  values,
  truncated_cells: [],
  links: [],
})

test('S6b chart data: series align to categories, NULL remains a gap and tooltip retains wire precision', () => {
  const data = chartData(config, columns, [
    row(0, 'July', '1.250000000000001', 'A'),
    row(1, 'August', null, 'A'),
    row(2, 'August', '2.000', 'B'),
  ])
  expect(data).toEqual({
    categories: ['July', 'August'],
    series: [
      {
        name: 'A',
        data: [
          [0, 1.250000000000001, '1.250000000000001'],
          [1, null, '—'],
        ],
      },
      {
        name: 'B',
        data: [
          [0, null, '—'],
          [1, 2, '2.000'],
        ],
      },
    ],
  })
  expect(
    chartData({ ...config, series: null, stacked: false }, columns, [
      row(0, null, '9007199254740991', null),
    ]),
  ).toEqual({
    categories: ['—'],
    series: [
      { name: 'amount', data: [[0, 9007199254740991, '9007199254740991']] },
    ],
  })
})

test('S6b chart data: duplicate pairs, nonfinite values, unsafe integers and truncated cells are explicit errors', () => {
  expect(
    chartData(config, columns, [
      row(0, 'July', '1', 'A'),
      row(1, 'July', null, 'A'),
    ]),
  ).toHaveProperty('error', expect.stringContaining('повторяются пары'))
  for (const value of ['NaN', 'Infinity', 'no', '', true, {}, Number.NaN])
    expect(
      chartData(config, columns, [row(0, 'July', value, 'A')]),
      String(value),
    ).toHaveProperty('error', expect.stringContaining('конечным числом'))
  for (const value of ['9007199254740993', '-9007199254740993', '1e309'])
    expect(
      chartData(config, columns, [row(0, 'July', value, 'A')]),
      value,
    ).toHaveProperty('error')
  expect(
    chartData(config, columns, [
      { ...row(0, 'July', '1', 'A'), truncated_cells: [1] },
    ]),
  ).toHaveProperty('error', expect.stringContaining('обрезаны'))
  for (const change of [{ visible: false }, { sensitivity: 'pii' as const }])
    expect(
      chartData(
        config,
        columns.map((column) =>
          column.name === 'amount' ? { ...column, ...change } : column,
        ),
        [row(0, 'July', '1', 'A')],
      ),
    ).toHaveProperty('error')
})

test('S6b formats: decimal rounding and percent scaling preserve bigint/numeric precision', () => {
  const number = { kind: 'number', decimals: 2 } as const
  expect(
    formatCell('9223372036854775807', { kind: 'number', decimals: 0 }),
  ).toBe('9\u00a0223\u00a0372\u00a0036\u00a0854\u00a0775\u00a0807')
  expect(
    formatCell('9007199254740991.49', { kind: 'number', decimals: 1 }),
  ).toBe('9\u00a0007\u00a0199\u00a0254\u00a0740\u00a0991,5')
  expect(formatCell('999.995', number)).toBe('1\u00a0000,00')
  expect(formatCell('-1.005', number)).toBe('-1,01')
  expect(formatCell('0.12345', { kind: 'percent', decimals: 2 })).toBe(
    '12,35\u00a0%',
  )
  expect(formatCell(1e-7, { kind: 'number', decimals: 6 })).toBe('0,000000')
  expect(formatCell(null, number)).toBe('—')
  expect(formatCell(false, { kind: 'boolean' })).toBe('Нет')
  expect(formatCell('2026-10-01T12:34:56+03:00', { kind: 'datetime' })).toBe(
    '2026-10-01T12:34:56+03:00',
  )
  expect(formatCell('<img src=x>', { kind: 'text' })).toBe('<img src=x>')
})
