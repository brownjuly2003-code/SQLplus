import { expect, test } from '@playwright/test'
import { readRun } from '../src/lib/report-data'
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
