import { expect, test } from '@playwright/test'
import type { Parameter, Revision } from '../src/api/report-types'
import {
  encodeState,
  parseSearch,
  reportSearch,
  stringifySearch,
  validateRevisionSearch,
  wireValid,
} from '../src/lib/report-state'

test('S6a codec: full canonical state preserves Unicode, nulls and path', () => {
  const state = {
    params: { text: 'Продажи 🍁', enabled: false, empty: null, count: 7 },
    sort: [
      { column: 'amount', direction: 'desc' as const, nulls: 'first' as const },
    ],
    offset: 123,
    path: [{ slug: 'parent', params: { value: 'é' }, sort: [], offset: 0 }],
  }
  const query = stringifySearch(state)
  expect(reportSearch(parseSearch(query))).toEqual(state)
  expect(stringifySearch(reportSearch(parseSearch(query)))).toBe(query)
  expect(encodeState({ b: 2, a: 1 })).toBe(encodeState({ a: 1, b: 2 }))
  expect(encodeState({ value: 'é' })).toBe('eyJ2YWx1ZSI6IsOpIn0')
  for (const invalid of [
    '?params=!',
    '?params=e30=&params=e30',
    '?offset=-1',
    '?offset=01',
    '?offset=9007199254740992',
    '?unknown=1',
    '?sort=W10=',
  ]) {
    expect(() => reportSearch(parseSearch(invalid))).toThrow()
  }
  expect(() => reportSearch({ path: Array(6).fill(state.path[0]) })).toThrow()
  expect(() =>
    reportSearch({
      params: { text: 'x'.repeat(33000) },
      path: [
        {
          slug: 'parent',
          params: { text: 'x'.repeat(33000) },
          sort: [],
          offset: 0,
        },
      ],
    }),
  ).toThrow()
})

test('S6a codec: revision budget rejects offsets at the real view cap', () => {
  const revision: Revision = {
    revision_id: 'test',
    revision_no: 1,
    visualization: 'table',
    chart_config: null,
    parameters: [],
    columns: [],
    sort_contract: [],
    budget: {},
  }
  expect(() => validateRevisionSearch({ offset: 499 }, revision)).not.toThrow()
  expect(() => validateRevisionSearch({ offset: 500 }, revision)).toThrow()
  revision.budget.row_cap = 150
  expect(() => validateRevisionSearch({ offset: 149 }, revision)).not.toThrow()
  expect(() => validateRevisionSearch({ offset: 150 }, revision)).toThrow()
})

test('S6a parameters: client wire validation follows server bounds', () => {
  const parameter = (pg_type: Parameter['pg_type']): Parameter => ({
    name: 'value',
    pg_type,
    ui_type: 'text',
    required: false,
    default_value: null,
    allowed_values: null,
    sensitivity: 'none',
    position: 0,
  })
  const cases: [
    Parameter['pg_type'],
    string | number | boolean | null,
    boolean,
  ][] = [
    ['bigint', '-0', false],
    ['bigint', '9223372036854775807', true],
    ['bigint', '9223372036854775808', false],
    ['numeric', '1'.repeat(257), false],
    ['numeric', '-0.25', true],
    ['numeric', 1.25, false],
    ['date', '0000-01-01', false],
    ['date', '2024-02-29', true],
    ['date', '2023-02-29', false],
    ['timestamptz', '2026-02-30T10:00:00Z', false],
    ['timestamptz', '2026-09-30t12:00:00z', true],
    ['timestamptz', '2026-09-30T24:00:00Z', false],
    ['uuid', 'ABCDEF00-0000-0000-0000-000000000000', false],
    ['uuid', 'abcdef00-0000-0000-0000-000000000000', true],
    ['text', 'x'.repeat(65537), false],
    ['text', '\ud800', false],
    ['text', 'Продажи', true],
    ['integer', 2147483648, false],
    ['smallint', -32768, true],
    ['boolean', false, true],
  ]
  for (const [type, value, valid] of cases)
    expect(wireValid(parameter(type), value), type).toBe(valid)
})
