import { execFile } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from '@playwright/test'
import { login } from './authoring-helpers'
import { stringifySearch } from '../src/lib/report-state'

// UX-6: fresh API copies of REF-2/REF-3; the canonical view fixtures stay intact.
const suffix = randomUUID().replaceAll('-', '').slice(0, 8)
const lines = `order_lines_1m_s9_${suffix}`
const orders = `orders_s9_${suffix}`
const formula = `formula_s9_${suffix}`
const created: string[] = []
let session: APIRequestContext
let headers: Record<string, string>
let seed: { users: Record<string, string>; connection_id: string }
const revisions = new Map<string, { revision_id: string; sql_hash: string }>()
const fields = [
  'version',
  'sql_text',
  'parameters',
  'columns',
  'sort_contract',
  'visualization',
  'chart_config',
  'budget',
  'export_budget',
  'export_allowed',
  'links',
]

async function carrier(
  slug: string,
  sourceSlug: string,
  overrides: Record<string, unknown> = {},
) {
  const source = {
    ...(await (
      await session.get(`/api/v1/reports/${sourceSlug}/draft`)
    ).json()),
    ...overrides,
  }
  const path = `/api/v1/reports/${slug}`
  const made = await session.post('/api/v1/reports', {
    headers,
    data: {
      slug,
      title: slug,
      folder: 'S9',
      connection_id: source.connection_id,
    },
  })
  expect(made.status(), await made.text()).toBe(201)
  created.push(slug)
  const draft = await (await session.get(`${path}/draft`)).json()
  const body = Object.fromEntries(fields.map((key) => [key, source[key]]))
  Object.assign(body, {
    version: draft.version,
    columns: [],
    links: [],
    sort_contract: null,
    export_allowed: true,
    export_budget: { row_cap: 200000 },
  })
  const saved = await session.put(`${path}/draft`, { headers, data: body })
  expect(saved.status(), await saved.text()).toBe(200)
  const preview = await session.post(`${path}/preview`, {
    headers,
    data: {
      version: (await saved.json()).version,
      parameters: Object.fromEntries(
        source.parameters.map((p: { name: string; default_value: unknown }) => [
          p.name,
          p.default_value,
        ]),
      ),
    },
  })
  expect(preview.status(), await preview.text()).toBe(200)
  expect(
    JSON.parse((await preview.text()).trim().split('\n').at(-1)!).error,
  ).toBeNull()
  const captured = await (await session.get(`${path}/draft`)).json()
  Object.assign(body, {
    version: captured.version,
    columns: source.columns,
    sort_contract: source.sort_contract,
  })
  const ready = await session.put(`${path}/draft`, { headers, data: body })
  expect(ready.status(), await ready.text()).toBe(200)
  const sealed = await session.post(`${path}/seal`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { version: (await ready.json()).version },
  })
  expect(sealed.status(), await sealed.text()).toBe(201)
  const revisionId = (await sealed.json()).revision_id
  const published = await session.post(`${path}/publish`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { revision_id: revisionId },
  })
  expect(published.status(), await published.text()).toBe(200)
  const revision = await (
    await session.get(`${path}/revisions/${revisionId}`)
  ).json()
  revisions.set(slug, { revision_id: revisionId, sql_hash: revision.sql_hash })
  const entries = (await (await session.get(`${path}/acl`)).json()).entries
  for (const [login, user_id] of Object.entries(seed.users))
    entries.push({
      role: null,
      user_id,
      can_view: true,
      can_export: true,
      can_view_pii: login === 'acc_pii',
      can_edit: false,
      can_publish: false,
      can_manage_acl: false,
    })
  expect(
    (await session.put(`${path}/acl`, { headers, data: { entries } })).status(),
  ).toBe(200)
}

test.beforeAll(async ({ playwright, baseURL }) => {
  const python = fileURLToPath(
    new URL(
      process.platform === 'win32'
        ? '../../api/.venv/Scripts/python.exe'
        : '../../api/.venv/bin/python',
      import.meta.url,
    ),
  )
  const { stdout } = await promisify(execFile)(
    python,
    [fileURLToPath(new URL('export_fixture.py', import.meta.url))],
    { encoding: 'utf8', windowsHide: true, timeout: 10000 },
  )
  seed = JSON.parse(stdout)
  session = await playwright.request.newContext({ baseURL })
  expect(
    (
      await session.post('/api/v1/auth/login', {
        data: { login: 'acc_author', password: 'SQLplus-browser-fixture-2026' },
      })
    ).status(),
  ).toBe(200)
  headers = {
    'X-CSRF-Token': (await (await session.get('/api/v1/auth/csrf')).json())
      .csrf_token,
  }
  await carrier(lines, 'order_lines', { connection_id: seed.connection_id })
  await carrier(orders, 'orders_by_month_category')
  await carrier(formula, 'order_lines', {
    sql_text: "SELECT 1::integer AS id, '=1+1'::text AS formula",
    parameters: [],
    columns: [
      {
        name: 'id',
        pg_type: 'integer',
        label: 'id',
        visible: true,
        sortable: true,
        is_key: true,
        sensitivity: 'none',
        position: 0,
        format: null,
        is_link_trigger: false,
      },
      {
        name: 'formula',
        pg_type: 'text',
        label: 'formula',
        visible: true,
        sortable: true,
        is_key: false,
        sensitivity: 'none',
        position: 1,
        format: null,
        is_link_trigger: false,
      },
    ],
    sort_contract: [
      { column: 'id', direction: 'asc', nulls: 'last', tie_breaker: true },
    ],
  })
})

test.afterAll(async () => {
  if (!session) return
  try {
    for (const slug of created) {
      const path = `/api/v1/reports/${slug}`
      const revision = (await (await session.get(path)).json()).report
        .published_revision_id
      if (revision)
        expect(
          (
            await session.post(`${path}/retire`, {
              headers: { ...headers, 'Idempotency-Key': randomUUID() },
              data: { revision_id: revision },
            })
          ).status(),
        ).toBe(200)
    }
  } finally {
    await session.dispose()
  }
})

async function download(page: Page, slug: string) {
  await page.getByRole('button', { name: 'Экспорт CSV', exact: true }).click()
  const exported = page.waitForResponse(`**/reports/${slug}/export`)
  const file = page.waitForEvent('download')
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Экспортировать', exact: true })
    .click()
  const response = await exported
  expect(response.status()).toBe(200)
  const downloaded = await file
  expect(await downloaded.failure()).toBeNull()
  const csv = await readFile((await downloaded.path())!, 'utf8')
  const status = await (
    await page.request.get(
      `/api/v1/runs/${response.headers()['x-sqlplus-trace-id']}`,
    )
  ).json()
  expect(status).toMatchObject({
    kind: 'export',
    status: 'succeeded',
    ...revisions.get(slug),
  })
  expect(await page.pageErrors()).toEqual([])
  return { csv, status }
}

test('UX-6: x1M target yields exactly 200000 data rows and the UI marks truncation', async ({
  page,
}) => {
  await login(page, 'acc_exporter')
  await page.goto(`/r/${lines}`)
  const { csv, status } = await download(page, lines)
  expect(csv.endsWith('\r\n')).toBe(true)
  expect(csv.split('\r\n')).toHaveLength(200002)
  expect(status).toMatchObject({ completeness: 'truncated', row_count: 200000 })
  await expect(page.getByRole('status', { name: 'Экспорт CSV' })).toContainText(
    '200000 строк. Данные усечены',
  )
})

test('UX-6: PII is masked for exporter and disclosed only with can_view_pii', async ({
  page,
  browser,
}) => {
  await login(page, 'acc_exporter')
  await page.goto(`/r/${orders}`)
  const hidden = await download(page, orders)
  expect(hidden.csv).toContain('***')
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const pii = await context.newPage()
    await login(pii, 'acc_pii')
    await pii.goto(`/r/${orders}`)
    const visible = await download(pii, orders)
    expect(visible.csv).not.toContain('***')
    expect(visible.csv).not.toBe(hidden.csv)
    expect(visible.status.row_count).toBe(hidden.status.row_count)
    expect(visible.status.row_count).toBeGreaterThan(0)
  } finally {
    await context.close()
  }
})

test('UX-6: formula guard and explicit applied sorting survive the browser download', async ({
  page,
}) => {
  await login(page, 'acc_exporter')
  const sort = [{ column: 'id', direction: 'desc', nulls: 'last' }]
  await page.goto(`/r/${formula}${stringifySearch({ sort })}`)
  const request = page.waitForRequest(`**/reports/${formula}/export`)
  const { csv } = await download(page, formula)
  expect(csv).toBe("id,formula\r\n1,'=1+1\r\n")
  expect((await request).postDataJSON()).toEqual({
    parameters: {},
    sort,
    bom: false,
  })
})
