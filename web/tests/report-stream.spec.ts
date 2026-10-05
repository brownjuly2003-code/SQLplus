import { expect, test } from '@playwright/test'
import type { IDatasource, IGetRowsParams } from 'ag-grid-community'
import { drillNavigation, keepDrillBlock } from '../src/lib/drill-block'
import {
  readRun,
  reportDatasource,
  type GridResult,
} from '../src/lib/report-data'
import type { Column } from '../src/api/report-types'

const columns: Column[] = [
  {
    name: 'text',
    pg_type: 'text',
    label: 'Текст',
    format: null,
    visible: true,
    sortable: true,
    is_key: true,
    sensitivity: 'none',
    position: 0,
  },
]
const header = {
  type: 'header',
  trace_id: '00000000-0000-4000-8000-000000000001',
  columns: [
    { name: 'text', pg_type: 'text', wire_type: 'text', masked: false },
  ],
  page: { offset: 10, size: 100 },
}
const row = {
  type: 'row',
  index: 10,
  values: ['Продажи 🍁'],
  links: [],
  truncated_cells: [],
}
const trailer = {
  type: 'trailer',
  completeness: 'complete',
  stats: { duration_ms: 12, row_count: 1, byte_count: 100 },
  truncation_reasons: [],
  error: null,
}
const response = (records: unknown[]) =>
  new Response(
    records.map((record) => JSON.stringify(record)).join('\n') + '\n',
    { headers: { 'Content-Type': 'application/x-ndjson' } },
  )

test('S6a NDJSON: UTF-8 chunk boundaries preserve data until a successful trailer', async () => {
  const bytes = new TextEncoder().encode(
    [header, row, trailer].map((record) => JSON.stringify(record)).join('\n') +
      '\n',
  )
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    },
  })
  const result = await readRun(
    new Response(stream, {
      headers: { 'Content-Type': 'application/x-ndjson' },
    }),
    10,
    100,
    columns,
  )
  expect(result.rows[0]!.values).toEqual(['Продажи 🍁'])
  expect(result.terminal).toBe(true)
})

test('S6a NDJSON: incomplete or invalid blocks are rejected in full', async () => {
  for (const records of [
    [header, row],
    [header, { ...row, index: 11 }, trailer],
    [header, row, { ...trailer, stats: { ...trailer.stats, row_count: 2 } }],
    [header, row, trailer, row],
    [header, { ...row, truncated_cells: [1] }, trailer],
    [
      header,
      {
        ...trailer,
        completeness: 'truncated',
        stats: { ...trailer.stats, row_count: 0 },
        truncation_reasons: ['byte_cap'],
      },
    ],
  ]) {
    await expect(
      readRun(response(records), 10, 100, columns),
    ).rejects.toMatchObject({ envelope: { error_class: 'connection' } })
  }
  await expect(
    readRun(
      response([
        header,
        row,
        {
          ...trailer,
          completeness: null,
          error: { error_class: 'timeout', message_key: 'run.timeout' },
        },
      ]),
      10,
      100,
      columns,
    ),
  ).rejects.toMatchObject({
    envelope: { error_class: 'timeout', trace_id: header.trace_id },
  })
})

test('S6a NDJSON: page and byte limits continue; row and cell-only limits terminate', async () => {
  for (const [reasons, terminal] of [
    [['page_size'], false],
    [['byte_cap'], false],
    [['row_cap'], true],
    [['cell_cap'], true],
    [['cell_cap', 'page_size'], false],
  ] as const) {
    const result = await readRun(
      response([
        header,
        row,
        { ...trailer, completeness: 'truncated', truncation_reasons: reasons },
      ]),
      10,
      100,
      columns,
    )
    expect(result.terminal).toBe(terminal)
  }
})

test('S6a NDJSON: a terminal error drains the response and rejects trailing records', async () => {
  const errorTrailer = {
    ...trailer,
    completeness: null,
    error: { error_class: 'timeout', message_key: 'run.timeout' },
  }
  let sent = false
  let cancelled = false
  const stream = new ReadableStream<Uint8Array>(
    {
      pull(controller) {
        if (sent) controller.close()
        else {
          sent = true
          controller.enqueue(
            new TextEncoder().encode(
              [header, row, errorTrailer]
                .map((record) => JSON.stringify(record))
                .join('\n') + '\n',
            ),
          )
        }
      },
      cancel() {
        cancelled = true
      },
    },
    { highWaterMark: 0 },
  )
  await expect(
    readRun(
      new Response(stream, {
        headers: { 'Content-Type': 'application/x-ndjson' },
      }),
      10,
      100,
      columns,
    ),
  ).rejects.toMatchObject({ envelope: { error_class: 'timeout' } })
  expect(cancelled).toBe(false)
  await expect(
    readRun(response([header, row, errorTrailer, row]), 10, 100, columns),
  ).rejects.toMatchObject({ envelope: { error_class: 'connection' } })
})

const link = {
  revision_link_id: '9223372036854775807',
  trigger_column: 'text',
  label: 'К цели',
  target_slug: 'target-report_1',
  params: { category: 7, empty: null },
}

test('S8b NDJSON: a row keeps its link descriptors and a malformed one rejects the block', async () => {
  const links = [link, { ...link, revision_link_id: '1', params: {} }]
  const result = await readRun(
    response([header, { ...row, links }, trailer]),
    10,
    100,
    columns,
  )
  expect(result.rows[0]!.links).toEqual(links)
  for (const broken of [
    { ...link, target: 'other' },
    Object.fromEntries(Object.entries(link).filter(([key]) => key !== 'label')),
    { ...link, trigger_column: 'missing' },
    { ...link, revision_link_id: 7 },
    { ...link, revision_link_id: '07' },
    { ...link, revision_link_id: '-1' },
    { ...link, revision_link_id: '1'.repeat(20) },
    { ...link, label: null },
    { ...link, target_slug: '../admin' },
    { ...link, target_slug: '' },
    { ...link, params: [] },
    { ...link, params: null },
    'link',
    null,
  ])
    await expect(
      readRun(
        response([header, { ...row, links: [link, broken] }, trailer]),
        10,
        100,
        columns,
      ),
      JSON.stringify(broken),
    ).rejects.toMatchObject({ envelope: { error_class: 'connection' } })
  for (const value of [undefined, null, {}, 'links'])
    await expect(
      readRun(
        response([header, { ...row, links: value }, trailer]),
        10,
        100,
        columns,
      ),
      JSON.stringify(value),
    ).rejects.toMatchObject({ envelope: { error_class: 'connection' } })
})

test('S8b NDJSON: the answer to a drill names the columns of its target and has no warnings', async () => {
  const answer = [
    {
      ...header,
      page: { offset: 0, size: 100 },
      columns: [
        { name: 'id', pg_type: 'integer', wire_type: 'number', masked: false },
        { name: 'name', pg_type: 'text', wire_type: 'text', masked: false },
      ],
    },
    {
      type: 'row',
      index: 0,
      values: [1, 'Beverages'],
      links: [{ ...link, trigger_column: 'name' }],
      truncated_cells: [],
    },
    trailer,
  ]
  const result = await readRun(response(answer), 0, 100, undefined, false)
  expect(result.columns.map((column) => [column.name, column.pg_type])).toEqual(
    [
      ['id', 'integer'],
      ['name', 'text'],
    ],
  )
  expect(result.warnings).toEqual([])
  expect(result.rows[0]!.values).toEqual([1, 'Beverages'])
  expect(result.rows[0]!.links[0]!.trigger_column).toBe('name')
  // The trigger is checked against the columns the answer itself names.
  await expect(
    readRun(
      response([
        answer[0],
        { ...answer[1], links: [{ ...link, trigger_column: 'text' }] },
        trailer,
      ]),
      0,
      100,
      undefined,
      false,
    ),
  ).rejects.toMatchObject({ envelope: { error_class: 'connection' } })
  // A preview is read without columns as well, and it must bring warnings.
  await expect(readRun(response(answer), 0, 100)).rejects.toMatchObject({
    envelope: { error_class: 'connection' },
  })
  const preview = await readRun(
    response([{ ...answer[0], warnings: ['w'] }, answer[1], trailer]),
    0,
    100,
  )
  expect(preview.warnings).toEqual(['w'])
})

test('S8b drill block: the answer opens the grid of its target once and is given to nothing else', async () => {
  const runs: { offset: number; page_size: number }[] = []
  const original = globalThis.fetch
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith('/auth/csrf'))
      return new Response(JSON.stringify({ csrf_token: 'token' }), {
        headers: { 'Content-Type': 'application/json' },
      })
    const body = JSON.parse(String(init!.body)) as (typeof runs)[number]
    runs.push(body)
    return response([
      { ...header, page: { offset: body.offset, size: body.page_size } },
      { ...row, index: body.offset, values: ['run'] },
      trailer,
    ])
  }) as typeof fetch
  try {
    const block = await readRun(
      response([
        { ...header, page: { offset: 0, size: 100 } },
        { ...row, index: 0, values: ['drill'] },
        { ...row, index: 1, values: ['drill 2'] },
        { ...trailer, stats: { ...trailer.stats, row_count: 2 } },
      ]),
      0,
      100,
      undefined,
      false,
    )
    const results: GridResult[] = []
    const options: Parameters<typeof reportDatasource>[0] = {
      slug: 'target',
      search: { params: { id: 1 } },
      columns,
      rowCap: 500,
      baseOffset: 0,
      onResult: (value) => results.push(value),
      onError: () => {},
    }
    const load = (datasource: IDatasource) =>
      new Promise<string[] | null>((resolve) =>
        datasource.getRows({
          startRow: 0,
          endRow: 100,
          successCallback: (rows: { values: string[] }[]) =>
            resolve(rows.map((item) => item.values[0]!)),
          failCallback: () => resolve(null),
          sortModel: [],
          filterModel: null,
        } as unknown as IGetRowsParams),
      )
    const open = (change: Partial<typeof options> = {}) =>
      load(reportDatasource({ ...options, ...change }))
    const keep = () => {
      keepDrillBlock('target', { id: 1 }, block)
      // The router reports the navigation of the drill itself.
      drillNavigation()
    }

    keep()
    expect(await open()).toEqual(['drill', 'drill 2'])
    expect(runs).toEqual([])
    expect(results.at(-1)).toMatchObject({
      traceId: block.traceId,
      start: 0,
      end: 2,
      loadedCount: 2,
    })
    // The answer is spent: the same state opened again runs the report.
    expect(await open()).toEqual(['run'])
    expect(runs).toMatchObject([{ offset: 0, page_size: 100 }])

    // A grid in another state runs its own report and spends the answer too.
    for (const change of [
      { slug: 'other' },
      { search: { params: { id: 2 } } },
      { search: {} },
      {
        search: {
          params: { id: 1 },
          sort: [
            {
              column: 'text',
              direction: 'asc' as const,
              nulls: 'last' as const,
            },
          ],
        },
      },
      { baseOffset: 100 },
      { rowCap: 1 },
      { columns: [{ ...columns[0]!, pg_type: 'integer' as const }] },
    ]) {
      keep()
      const before = runs.length
      await open(change)
      expect(runs.length, JSON.stringify(change)).toBe(before + 1)
      expect(await open(), JSON.stringify(change)).toEqual(['run'])
    }

    // Only the request that opens a grid may take the answer.
    const grid = reportDatasource(options)
    await load(grid)
    keep()
    let before = runs.length
    await load(grid)
    expect(runs.length).toBe(before + 1)
    expect(await open()).toEqual(['drill', 'drill 2'])
    expect(runs.length).toBe(before + 1)

    // Any navigation after the one of the drill releases the answer.
    keep()
    drillNavigation()
    before = runs.length
    expect(await open()).toEqual(['run'])
    expect(runs.length).toBe(before + 1)
  } finally {
    globalThis.fetch = original
  }
})
