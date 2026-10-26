import { expect, test } from '@playwright/test'
import type { Parameter, Revision } from '../src/api/report-types'
import {
  drillSearch,
  encodeState,
  frameSearch,
  maxDepth,
  parseSearch,
  reportSearch,
  searchFits,
  stringifySearch,
  validateRevisionSearch,
  wireValid,
  type ReportSearch,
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

// The router builds the href of a location it parsed from the URL by writing
// the parsed search back: the address a 401 hands to the login screen.
test('S12-DISC-01b codec: an address read from the URL is written back as it came', () => {
  const query = stringifySearch({
    params: { category_id: 1 },
    sort: [{ column: 'amount', direction: 'asc', nulls: 'last' }],
    offset: 100,
    path: [{ slug: 'parent', params: {}, sort: [], offset: 0 }],
  })
  expect(stringifySearch(parseSearch(query))).toBe(query)
  // Text the route refuses comes back as it came too, also at the size limit
  // of a state, where encoding it again would throw, and as a repeated key.
  for (const refused of [
    '?params=AAAA',
    `?sort=${'A'.repeat(87_000)}`,
    '?params=e30&params=e30',
    `?path=${'A'.repeat(50_000)}&path=${'B'.repeat(50_000)}`,
  ]) {
    expect(stringifySearch(parseSearch(refused))).toBe(refused)
    expect(() => reportSearch(parseSearch(refused))).toThrow()
  }
})

test('S8b frames: a drill pushes the state it leaves and a frame restores exactly that state', () => {
  const sort = [
    { column: 'month', direction: 'desc' as const, nulls: 'last' as const },
  ]
  const source = {
    params: { from_date: '1996-07-01', text: 'é', empty: null },
    sort,
    offset: 120,
  }
  const first = drillSearch(source, 'top', { category_id: 1 })
  // The target starts from its own defaults: no sort and no block of the
  // source goes with the drill.
  expect(first).toEqual({
    params: { category_id: 1 },
    path: [{ slug: 'top', ...source }],
  })
  const second = drillSearch({ ...first, sort, offset: 7 }, 'middle', {})
  expect(second).toEqual({
    path: [
      { slug: 'top', ...source },
      { slug: 'middle', params: { category_id: 1 }, sort, offset: 7 },
    ],
  })
  const plain = drillSearch({}, 'plain', {})
  expect(plain).toEqual({
    path: [{ slug: 'plain', params: {}, sort: [], offset: 0 }],
  })
  for (const search of [first, second, plain])
    expect(reportSearch(parseSearch(stringifySearch(search)))).toEqual(search)

  // The breadcrumb builds the URL that Back returns to.
  expect(frameSearch(second.path!, 0)).toEqual(source)
  expect(stringifySearch(frameSearch(second.path!, 0))).toBe(
    stringifySearch(source),
  )
  expect(frameSearch(second.path!, 1)).toEqual({ ...first, sort, offset: 7 })
  expect(stringifySearch(frameSearch(second.path!, 1))).toBe(
    stringifySearch({ ...first, sort, offset: 7 }),
  )
  expect(frameSearch(plain.path!, 0)).toEqual({})
  expect(stringifySearch(frameSearch(plain.path!, 0))).toBe('')

  // A state has one URL whatever order its keys were set in: a sort made in
  // a drill target is added after the path it came with.
  const mixed = stringifySearch({ ...first, offset: 7, sort })
  expect(mixed).toBe(stringifySearch({ sort, offset: 7, ...first }))
  expect(mixed).toMatch(/^\?params=[^&]+&sort=[^&]+&offset=7&path=[^&]+$/)
  expect(stringifySearch({ tab: 'sql', params: { a: 1 } })).toBe(
    stringifySearch({ params: { a: 1 }, tab: 'sql' }),
  )
})

test('S8b frames: the path holds five frames and the URL limit is known before a drill', () => {
  let search: ReportSearch = {}
  for (let depth = 1; depth <= maxDepth; depth++) {
    search = drillSearch(search, `level_${depth}`, { level: depth })
    expect(reportSearch(parseSearch(stringifySearch(search)))).toEqual(search)
  }
  expect(maxDepth).toBe(5)
  expect(search.path).toHaveLength(5)
  expect(() =>
    reportSearch(parseSearch(stringifySearch(drillSearch(search, 'six', {})))),
  ).toThrow()

  // The frame repeats the parameters that are left, so a state that the URL
  // still carries can have no room for one more frame.
  const wide = { params: { text: 'x'.repeat(65480) } }
  expect(searchFits(wide)).toBe(true)
  expect(reportSearch(parseSearch(stringifySearch(wide)))).toEqual(wide)
  const next = drillSearch(wide, 'source', { id: 1 })
  expect(searchFits(next)).toBe(false)
  expect(() => reportSearch(parseSearch(stringifySearch(next)))).toThrow()
  expect(searchFits(drillSearch({ params: { text: 'x' } }, 'source', {}))).toBe(
    true,
  )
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
