import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import {
  expect,
  test,
  type APIRequestContext,
  type APIResponse,
  type Browser,
  type BrowserContext,
  type Page,
  type Response,
} from '@playwright/test'
import { login } from './authoring-helpers'
import { scrollTopUntil } from './grid-scroll'
import { keepStreamBodies, streamText } from './stream-body'
import { parseSearch, reportSearch } from '../src/lib/report-state'

// S8 acceptance (plan.md S8 DoD; docs/ACCEPTANCE.md §3.2, UX-3, UX-4 and the
// S8 part of UI-5): the drill chain REF-1 → REF-2 → REF-3 of the canon.
//
// The carriers are three reports the spec creates through the API with the
// content and the links of §4.1–§4.3: the slugs `…_s8` in the folder S8. Links
// made in the editor are the proof of S7b, whose carriers are retired at the
// end of that spec; the canonical API fixtures carry no links and must not get
// new revisions. What the reader does goes through the UI. The bodies of the
// negative checks are sent through the request context of a session of the
// same reader, with the CSRF token of that session (§5.5).
//
// The tests share the carriers and run in order.
test.describe.configure({ mode: 'serial' })

type Link = {
  trigger_column: string
  target_report_id: string
  target_param_contract_hash: string
  mapping: Record<string, string>
  label: string
  mode: string
}
type Column = { name: string; is_link_trigger: boolean } & Record<
  string,
  unknown
>
type Draft = {
  version: number
  sql_text: string
  columns: Column[]
  links: Link[]
} & Record<string, unknown>
type Sealed = { revision_id: string; revision_no: number }
type View = {
  report: { report_id: string; published_revision_id: string }
  revision: Sealed & { param_contract_hash: string }
}
type Drill = {
  source_revision_id: string
  link_id: string
  values: Record<string, unknown>
  offset: number
  page_size: number
}
type Call = { slug: string; kind: string; body: Record<string, unknown> }
type Answer = Response | APIResponse

const password = 'SQLplus-browser-fixture-2026'
const parameter = (
  name: string,
  pg_type: string,
  required: boolean,
  default_value: string | number | null,
  position: number,
) => ({
  name,
  pg_type,
  ui_type: pg_type === 'date' ? 'date' : 'number',
  required,
  default_value,
  allowed_values: null,
  sensitivity: 'none',
  position,
})
type Carrier = {
  section: string
  slug: string
  title: string
  parameters: ReturnType<typeof parameter>[]
  labels: Record<string, string>
  keys: string[]
  sort: string[]
}
const lines: Carrier = {
  section: '4.3',
  slug: 'order_lines_s8',
  title: 'Строки заказа',
  parameters: [parameter('order_id', 'integer', false, null, 0)],
  labels: {},
  keys: ['order_id', 'product_id'],
  sort: ['order_id', 'product_id'],
}
const orders: Carrier = {
  section: '4.2',
  slug: 'orders_by_month_category_s8',
  title: 'Заказы за месяц по категории',
  parameters: [
    parameter('month', 'date', true, '1997-07-01', 0),
    parameter('category_id', 'smallint', true, 1, 1),
  ],
  labels: {
    order_id: 'Заказ',
    order_date: 'Дата',
    customer_id: 'Клиент',
    ship_name: 'Грузополучатель',
    ship_country: 'Страна',
    freight: 'Фрахт',
    order_sales: 'Сумма',
  },
  keys: ['order_id'],
  sort: ['order_date', 'order_id'],
}
const sales: Carrier = {
  section: '4.1',
  slug: 'sales_by_month_category_s8',
  title: 'Продажи по месяцам и категориям',
  parameters: [
    parameter('from_date', 'date', true, '1996-07-01', 0),
    parameter('to_date', 'date', true, '1998-06-01', 1),
  ],
  labels: {
    month: 'Месяц',
    category_id: 'Код категории',
    category_name: 'Категория',
    units: 'Штук',
    sales_amount: 'Сумма продаж',
    order_count: 'Заказов',
  },
  keys: ['month', 'category_id'],
  sort: ['month', 'category_id'],
}
const chart = {
  type: 'bar',
  x: 'month',
  y: 'sales_amount',
  series: 'category_name',
  stacked: false,
}
// docs/ACCEPTANCE.md §4.1 and §4.2: the two links of the chain.
type Wanted = {
  trigger: string
  target: Carrier
  mapping: Record<string, string>
  label: string
}
const fromSales: Wanted = {
  trigger: 'category_id',
  target: orders,
  mapping: { month: 'month', category_id: 'category_id' },
  label: 'Заказы за месяц по категории',
}
const fromOrders: Wanted = {
  trigger: 'order_id',
  target: lines,
  mapping: { order_id: 'order_id' },
  label: 'Строки заказа',
}

const root = fileURLToPath(new URL('../../', import.meta.url))
const path = (slug: string) => `/api/v1/reports/${slug}`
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
const plain = (link: Link) => ({
  trigger_column: link.trigger_column,
  target_report_id: String(link.target_report_id),
  target_param_contract_hash: link.target_param_contract_hash,
  mapping: link.mapping,
  label: link.label,
  mode: link.mode,
})
const wanted = (link: Wanted, target: View) => ({
  trigger_column: link.trigger,
  target_report_id: target.report.report_id,
  target_param_contract_hash: target.revision.param_contract_hash,
  mapping: link.mapping,
  label: link.label,
  mode: 'navigate',
})
const body = (draft: Draft) =>
  Object.fromEntries(
    fields.map((key) => [
      key,
      key === 'links' ? draft.links.map(plain) : draft[key],
    ]),
  )

// The API session of the author: its own context and CSRF token, so that no
// page of a test loses its token to a write made here.
let session: BrowserContext | undefined
let api: APIRequestContext
let headers: Record<string, string>
const created: string[] = []
// The published revision of every carrier, and its ACL with and without the
// entry of the reader.
const views = new Map<string, View>()
const rights = new Map<string, { bare: unknown[]; granted: unknown[] }>()

// Read the canonical SQL verbatim, avoiding a second drifting definition of §4.
async function referenceSQL(section: string) {
  const acceptance = await readFile(`${root}/docs/ACCEPTANCE.md`, 'utf8')
  const part = acceptance.split(`### ${section} REF-`)[1]?.split('\n### ')[0]
  const query = part?.match(/```sql\r?\n([\s\S]*?)\r?\n```/)?.[1]
  expect(query, `canonical SQL §${section}`).toBeTruthy()
  return query!.replaceAll('\r\n', '\n')
}
async function read(slug: string): Promise<Draft> {
  const response = await api.get(`${path(slug)}/draft`)
  expect(response.status(), `draft of ${slug}`).toBe(200)
  return response.json()
}
async function write(slug: string, draft: Draft): Promise<Draft> {
  const response = await api.put(`${path(slug)}/draft`, {
    headers,
    data: body(draft),
  })
  expect(response.status(), `write ${slug}: ${await response.text()}`).toBe(200)
  return response.json()
}
async function capture(
  slug: string,
  version: number,
  parameters: Record<string, unknown>,
) {
  const response = await api.post(`${path(slug)}/preview`, {
    headers,
    data: { version, parameters },
  })
  expect(response.status(), `preview of ${slug}`).toBe(200)
  expect(
    JSON.parse((await response.text()).trim().split('\n').at(-1)!).error,
    `preview trailer of ${slug}`,
  ).toBeNull()
}
async function seal(slug: string): Promise<Sealed> {
  const sealed = await api.post(`${path(slug)}/seal`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { version: (await read(slug)).version },
  })
  expect(sealed.status(), `seal ${slug}: ${await sealed.text()}`).toBe(201)
  return sealed.json()
}
async function view(slug: string): Promise<View> {
  const response = await api.get(path(slug))
  expect(response.status(), `report ${slug}`).toBe(200)
  return response.json()
}
// The content of a carrier: SQL and parameters, then the settings of the
// captured columns and the link, the way web/tests/report_fixture.py makes
// the API fixtures.
async function content(
  carrier: Carrier,
  sqlText: string,
  parameters: Carrier['parameters'],
  values: Record<string, unknown>,
  link?: Wanted,
) {
  let draft = await write(carrier.slug, {
    ...(await read(carrier.slug)),
    sql_text: sqlText,
    parameters,
  })
  await capture(carrier.slug, draft.version, values)
  draft = await read(carrier.slug)
  draft = await write(carrier.slug, {
    ...draft,
    columns: draft.columns.map((column) => ({
      ...column,
      label: carrier.labels[column.name] ?? column.name,
      visible: true,
      sortable: column.name !== 'ship_name',
      is_key: carrier.keys.includes(column.name),
      sensitivity: column.name === 'ship_name' ? 'pii' : 'none',
      is_link_trigger: column.name === link?.trigger,
      ...(carrier === sales && column.name === 'month'
        ? { format: { kind: 'date' } }
        : {}),
      ...(carrier === sales && column.name === 'sales_amount'
        ? { format: { kind: 'number', decimals: 2 } }
        : {}),
    })),
    sort_contract: carrier.sort.map((column) => ({
      column,
      direction: 'asc',
      nulls: 'last',
      tie_breaker: carrier.keys.includes(column),
    })),
    visualization: 'table',
    chart_config: carrier === sales ? chart : null,
    export_allowed: true,
    links: link ? [wanted(link, await view(link.target.slug))] : [],
  })
  await capture(carrier.slug, draft.version, values)
}
async function carry(carrier: Carrier, connectionId: string, link?: Wanted) {
  const made = await api.post('/api/v1/reports', {
    headers,
    data: {
      slug: carrier.slug,
      title: carrier.title,
      folder: 'S8',
      connection_id: connectionId,
    },
  })
  expect(made.status(), `carrier ${carrier.slug}: ${await made.text()}`).toBe(
    201,
  )
  created.push(carrier.slug)
  await content(
    carrier,
    await referenceSQL(carrier.section),
    carrier.parameters,
    Object.fromEntries(
      carrier.parameters.map((p) => [p.name, p.default_value]),
    ),
    link,
  )
  const first = await seal(carrier.slug)
  expect(first.revision_no, `first revision of ${carrier.slug}`).toBe(1)
  const published = await api.post(`${path(carrier.slug)}/publish`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { revision_id: first.revision_id },
  })
  expect(
    published.status(),
    `publish ${carrier.slug}: ${await published.text()}`,
  ).toBe(200)
}
// can_view is the only right of the reader on a carrier: with its entry taken
// away nothing else changes.
async function grant(slug: string, allowed: boolean) {
  const entries = rights.get(slug)!
  const response = await api.put(`${path(slug)}/acl`, {
    headers,
    data: { entries: allowed ? entries.granted : entries.bare },
  })
  expect(response.status(), `ACL of ${slug}: ${await response.text()}`).toBe(
    200,
  )
}

test.beforeAll(async ({ browser }) => {
  test.setTimeout(180_000)
  session = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  api = session.request
  const auth = await api.post('/api/v1/auth/login', {
    data: { login: 'acc_author', password },
  })
  expect(auth.status(), 'carrier author login').toBe(200)
  headers = { 'x-csrf-token': (await auth.json()).csrf_token }
  const choices = await api.get('/api/v1/connections')
  expect(choices.status(), 'connections').toBe(200)
  const connection = (await choices.json()).items.find(
    (c: { name: string }) => c.name === 'northwind',
  )
  expect(connection, 'northwind fixture connection').toBeDefined()
  // Targets first: a link is sealed only against a published target.
  for (const [carrier, link] of [
    [lines, undefined],
    [orders, fromOrders],
    [sales, fromSales],
  ] as const)
    await carry(carrier, connection.connection_id, link)

  const directory = await api.get(
    `${path(sales.slug)}/acl/principals?limit=100&search=acc_viewer`,
  )
  expect(directory.status(), 'directory').toBe(200)
  const reader = (await directory.json()).items.find(
    (item: { login: string }) => item.login === 'acc_viewer',
  )
  expect(reader, 'acc_viewer in the directory').toBeDefined()
  for (const carrier of [lines, orders, sales]) {
    const acl = await api.get(`${path(carrier.slug)}/acl`)
    expect(acl.status(), `ACL of ${carrier.slug}`).toBe(200)
    const bare: unknown[] = (await acl.json()).entries
    rights.set(carrier.slug, {
      bare,
      granted: [
        ...bare,
        {
          role: null,
          user_id: reader.user_id,
          can_view: true,
          can_view_pii: false,
          can_export: false,
          can_edit: false,
          can_publish: false,
          can_manage_acl: false,
        },
      ],
    })
    await grant(carrier.slug, true)
    views.set(carrier.slug, await view(carrier.slug))
  }
})

// The catalog, the palette and the report specs share this database: the
// carriers are retired, also after a failed test.
test.afterAll(async () => {
  test.setTimeout(120_000)
  const failures: unknown[] = []
  try {
    // Sources before their targets.
    for (const slug of created.splice(0).reverse()) {
      try {
        const published = (await view(slug)).report.published_revision_id
        if (published) {
          const retired = await api.post(`${path(slug)}/retire`, {
            headers: { ...headers, 'Idempotency-Key': randomUUID() },
            data: { revision_id: published },
          })
          expect(
            retired.status(),
            `retire ${slug}: ${await retired.text()}`,
          ).toBe(200)
        }
      } catch (error) {
        failures.push(error)
      }
    }
  } finally {
    await session?.close()
  }
  expect(failures, 'cleanup must leave no carrier published').toEqual([])
})
test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

const cell = (page: Page, row: number, column: string) =>
  page.locator(`[row-id="${row}"] [col-id="${column}"]`)
const link = (page: Page, row: number, column: string) =>
  cell(page, row, column).locator('.report-cell-link')
const state = (page: Page) =>
  reportSearch(parseSearch(new URL(page.url()).search))
const trail = (page: Page) =>
  page.getByRole('navigation', { name: 'Путь переходов' })
const heading = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })
const header = (page: Page, name: string) =>
  page.getByRole('columnheader', { name, exact: true })
// A parameter of the report form: REF-3 has a column of the same name.
const field = (page: Page, name: string) =>
  page
    .getByRole('form', { name: 'Параметры отчёта' })
    .getByLabel(name, { exact: true })

/** Every run and drill the page asks for, in the order of the requests. */
function watch(page: Page) {
  const calls: Call[] = []
  page.on('request', (request) => {
    const match = /\/api\/v1\/reports\/([^/]+)\/(run|drill)$/.exec(
      request.url(),
    )
    if (match)
      calls.push({
        slug: match[1]!,
        kind: match[2]!,
        body: request.postDataJSON(),
      })
  })
  return calls
}
const drills = (calls: Call[]) => calls.filter((call) => call.kind === 'drill')
const runs = (calls: Call[]) => calls.filter((call) => call.kind === 'run')

async function records(response: Answer) {
  return (await streamText(response))
    .trimEnd()
    .split('\n')
    .map((line) => JSON.parse(line))
}
// Click a header and wait until the grid shows the answer of the run with
// that sort. The click replaces the grid: what is read or scrolled before the
// new one has its block belongs to the screen that is going away.
async function sortBy(
  page: Page,
  slug: string,
  name: string,
  column: string,
  direction: 'asc' | 'desc',
) {
  const pending = page.waitForResponse((response) => {
    if (!response.url().endsWith(`${path(slug)}/run`)) return false
    const first = response.request().postDataJSON()?.sort?.[0]
    return first?.column === column && first.direction === direction
  })
  await header(page, name).click()
  const answer = await records(await pending)
  await expect(page.locator('.report-trace code')).toHaveText(
    answer[0].trace_id,
  )
  await expect(header(page, name)).toHaveAttribute(
    'aria-sort',
    direction === 'asc' ? 'ascending' : 'descending',
  )
  return answer
}
// Do what starts a drill of the source and wait for its answer.
async function follow(
  page: Page,
  source: string,
  start: () => Promise<unknown>,
) {
  const pending = page.waitForResponse(`**${path(source)}/drill`)
  await start()
  const response = await pending
  return { response, body: response.request().postDataJSON() as Drill }
}
// The run made under a trace, or the status of the answer when there is none.
async function run(request: APIRequestContext, trace: string) {
  const response = await request.get(`/api/v1/runs/${trace}`)
  return response.ok() ? response.json() : response.status()
}
// A drill refused before the target is asked: the envelope carries the class,
// and no run was made under its trace.
async function refused(
  request: APIRequestContext,
  response: Answer,
  status: number,
  errorClass: string,
) {
  expect(response.status()).toBe(status)
  const envelope = await response.json()
  expect(envelope.error_class).toBe(errorClass)
  expect(
    await run(request, envelope.trace_id),
    'a refused drill makes no run',
  ).toBe(404)
  return envelope
}
// A new session of the reader for requests the UI does not make: its own
// cookies and its own CSRF token (§5.5).
async function readerSession(browser: Browser, baseURL: string | undefined) {
  const context = await browser.newContext({ baseURL })
  const auth = await context.request.post('/api/v1/auth/login', {
    data: { login: 'acc_viewer', password },
  })
  expect(auth.status(), 'reader login').toBe(200)
  return {
    context,
    request: context.request,
    headers: { 'X-CSRF-Token': (await auth.json()).csrf_token as string },
  }
}
// The text of every rendered cell of the grid, by rows. The rows are found by
// the id the grid gives them: the classes of its containers are its own.
const shownRows = (page: Page) =>
  page.locator('.report-grid [row-id]').evaluateAll((rows) =>
    rows
      .map((row) => ({
        index: Number(row.getAttribute('row-id')),
        cells: [...row.querySelectorAll('[col-id]')]
          .sort(
            (a, b) =>
              Number(a.getAttribute('aria-colindex')) -
              Number(b.getAttribute('aria-colindex')),
          )
          .map((item) => item.textContent),
      }))
      .filter((row) => row.cells.length)
      .sort((a, b) => a.index - b.index)
      .map((row) => row.cells),
  )
// Tab from where the focus is until a cell of the grid has it. The stops are
// returned: a trap would keep the focus out of the grid.
async function tabToGrid(page: Page) {
  const stops: string[] = []
  while (stops.length < 40) {
    await page.keyboard.press('Tab')
    const stop = await page.evaluate(() => {
      const element = document.activeElement
      if (!element || element === document.body) return 'body'
      if (element.classList.contains('ag-cell'))
        return `cell ${element.closest('[row-id]')?.getAttribute('row-id')} ${element.getAttribute('col-id')}`
      if (element.classList.contains('ag-header-cell'))
        return `header ${element.getAttribute('col-id')}`
      return `${element.tagName.toLowerCase()} ${
        element.getAttribute('name') ??
        element.getAttribute('aria-label') ??
        element.textContent?.trim().slice(0, 40) ??
        ''
      }`
    })
    stops.push(stop)
    if (stop.startsWith('cell ')) return stops
  }
  throw new Error(`Tab does not reach the grid: ${stops.join(' → ')}`)
}
// A date field is several stops of one element.
const collapsed = (stops: string[]) =>
  stops.filter((stop, index) => stop !== stops[index - 1])

test('§3.2, UX-3 step 1, UX-4 steps 1–3: the reader drills REF-1 → REF-2 → REF-3; Back twice and the breadcrumb restore parameters, sort and offset', async ({
  page,
}) => {
  test.setTimeout(180_000)
  await login(page, 'acc_viewer')
  const calls = watch(page)
  await page.goto('/?folder=S8')
  await page
    .locator(`a[href="/r/${sales.slug}"]`)
    .and(page.getByRole('link', { name: sales.title, exact: true }))
    .click()
  await expect(heading(page, sales.title)).toBeVisible()
  await expect(cell(page, 0, 'month')).toBeVisible()
  await expect(field(page, 'from_date')).toHaveValue('1996-07-01')
  await expect(field(page, 'to_date')).toHaveValue('1998-06-01')

  // UX-4 step 1: another sort and a block that does not start at row 0.
  const sort = [
    {
      column: 'sales_amount',
      direction: 'desc' as const,
      nulls: 'last' as const,
    },
  ]
  for (const direction of ['asc', 'desc'] as const)
    await sortBy(
      page,
      sales.slug,
      sales.labels.sales_amount!,
      'sales_amount',
      direction,
    )
  expect(state(page)).toEqual({ sort })
  await scrollTopUntil(page, 40 * 34, async () => {
    expect(state(page)).toEqual({ sort, offset: 40 })
  })
  const first = page.url()
  const names = Object.keys(sales.labels)
  const shown = (row: number) =>
    Promise.all(names.map((column) => cell(page, row, column).innerText()))
  const top = await shown(40)
  const picked = await cell(page, 42, 'category_id').innerText()

  // §3.2 step 2: the trigger cell of a row opens REF-2 with its month and
  // category.
  await expect(link(page, 42, 'category_id')).toHaveAttribute(
    'title',
    fromSales.label,
  )
  const one = await follow(page, sales.slug, () =>
    link(page, 42, 'category_id').click(),
  )
  expect(one.response.status()).toBe(200)
  const opened = await records(one.response)
  expect(one.body).toEqual({
    source_revision_id: views.get(sales.slug)!.revision.revision_id,
    link_id: expect.stringMatching(/^[1-9][0-9]*$/),
    values: expect.any(Object),
    offset: 0,
    page_size: 100,
  })
  expect(Object.keys(one.body.values).sort()).toEqual([...names].sort())
  const params = {
    month: one.body.values.month,
    category_id: one.body.values.category_id,
  }
  expect(String(params.category_id)).toBe(picked)
  await expect(page).toHaveURL(new RegExp(`/r/${orders.slug}\\?`))
  const left = { slug: sales.slug, params: {}, sort, offset: 40 }
  expect(state(page)).toEqual({ params, path: [left] })
  await expect(heading(page, orders.title)).toBeFocused()
  await expect(field(page, 'month')).toHaveValue(String(params.month))
  await expect(field(page, 'category_id')).toHaveValue(
    String(params.category_id),
  )
  const rows = opened.filter((line) => line.type === 'row')
  expect(rows.length).toBeGreaterThan(0)
  const order = rows[0].values[
    opened[0].columns.findIndex(
      (column: { name: string }) => column.name === 'order_id',
    )
  ] as number
  await expect(cell(page, 0, 'order_id')).toHaveText(String(order))
  await expect(page.locator('.report-run-status')).toContainText(
    `Загружено ${rows.length} строк`,
  )
  await expect(page.locator('.report-trace code')).toHaveText(
    opened[0].trace_id,
  )
  // The reader has no can_view_pii: the masked column is no link.
  await expect(cell(page, 0, 'ship_name')).toHaveText('***')
  await expect(link(page, 0, 'ship_name')).toHaveCount(0)
  // The answer to the drill is the first block of the target.
  expect(calls.filter((call) => call.slug === orders.slug)).toEqual([])
  await expect
    .poll(() => run(page.request, opened[0].trace_id))
    .toMatchObject({
      kind: 'drill',
      status: 'succeeded',
      revision_id: views.get(orders.slug)!.revision.revision_id,
    })

  // §3.2 step 3: the trigger cell of an order opens REF-3.
  const second = page.url()
  const dated = await cell(page, 0, 'order_date').innerText()
  await expect(link(page, 0, 'order_id')).toHaveAttribute(
    'title',
    fromOrders.label,
  )
  const two = await follow(page, orders.slug, () =>
    link(page, 0, 'order_id').click(),
  )
  expect(two.response.status()).toBe(200)
  const last = await records(two.response)
  expect(two.body).toEqual({
    source_revision_id: views.get(orders.slug)!.revision.revision_id,
    link_id: expect.stringMatching(/^[1-9][0-9]*$/),
    values: expect.any(Object),
    offset: 0,
    page_size: 100,
  })
  expect(two.body.link_id).not.toBe(one.body.link_id)
  // The masked value is not sent back with the row.
  expect(Object.keys(two.body.values).sort()).toEqual(
    Object.keys(orders.labels)
      .filter((name) => name !== 'ship_name')
      .sort(),
  )
  expect(two.body.values.order_id).toBe(order)
  await expect(page).toHaveURL(new RegExp(`/r/${lines.slug}\\?`))
  const middle = { slug: orders.slug, params, sort: [], offset: 0 }
  expect(state(page)).toEqual({
    params: { order_id: order },
    path: [left, middle],
  })
  await expect(heading(page, lines.title)).toBeFocused()
  await expect(field(page, 'order_id')).toHaveValue(String(order))
  await expect(cell(page, 0, 'order_id')).toHaveText(String(order))
  expect(calls.filter((call) => call.slug === lines.slug)).toEqual([])
  await expect
    .poll(() => run(page.request, last[0].trace_id))
    .toMatchObject({
      kind: 'drill',
      status: 'succeeded',
      revision_id: views.get(lines.slug)!.revision.revision_id,
    })

  // §3.2 step 6: three levels, and every frame is the URL Back returns to.
  const crumbs = trail(page).getByRole('link')
  await expect(crumbs).toHaveText([
    'Каталог',
    sales.title,
    orders.title,
    lines.title,
  ])
  await expect(crumbs.last()).toHaveAttribute('aria-current', 'page')
  for (const [index, url] of [first, second].entries())
    expect(
      new URL((await crumbs.nth(index + 1).getAttribute('href'))!, page.url())
        .href,
      `frame ${index}`,
    ).toBe(url)

  // §3.2 steps 4 and 5: Back restores each screen from its URL and runs it.
  let before = runs(calls).length
  await page.goBack()
  await expect(page).toHaveURL(second)
  await expect(cell(page, 0, 'order_id')).toHaveText(String(order))
  await expect(cell(page, 0, 'order_date')).toHaveText(dated)
  await expect(field(page, 'month')).toHaveValue(String(params.month))
  await expect(field(page, 'category_id')).toHaveValue(
    String(params.category_id),
  )
  await expect(header(page, orders.labels.order_date!)).toHaveAttribute(
    'aria-sort',
    'ascending',
  )
  await expect(trail(page).getByRole('link')).toHaveText([
    'Каталог',
    sales.title,
    orders.title,
  ])
  expect(runs(calls).slice(before)).toMatchObject([
    { slug: orders.slug, body: { parameters: params, offset: 0 } },
  ])

  before = runs(calls).length
  await page.goBack()
  await expect(page).toHaveURL(first)
  await expect(header(page, sales.labels.sales_amount!)).toHaveAttribute(
    'aria-sort',
    'descending',
  )
  // The block of the offset: its first row is the row the reader left on top.
  await expect(cell(page, 40, 'month')).toHaveText(top[0]!)
  expect(await shown(40)).toEqual(top)
  await expect(page.locator('[row-id="39"]')).toHaveCount(0)
  await expect(trail(page)).toHaveCount(0)
  expect(runs(calls).slice(before)).toMatchObject([
    { slug: sales.slug, body: { parameters: {}, sort, offset: 40 } },
  ])
  expect(drills(calls)).toHaveLength(2)
})

test('UX-4 step 4: the copied address of REF-3 opens the same screen for a colleague and is refused without can_view', async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(180_000)
  await login(page, 'acc_viewer')
  await page.goto(`/r/${sales.slug}`)
  await expect(link(page, 0, 'category_id')).toBeVisible()
  await follow(page, sales.slug, () => link(page, 0, 'category_id').click())
  await expect(heading(page, orders.title)).toBeFocused()
  // REF-2 is left sorted, so the address carries a frame with a sort.
  for (const direction of ['asc', 'desc'] as const)
    await sortBy(
      page,
      orders.slug,
      orders.labels.order_sales!,
      'order_sales',
      direction,
    )
  await expect(link(page, 0, 'order_id')).toBeVisible()
  const second = page.url()
  expect(state(page).sort).toEqual([
    { column: 'order_sales', direction: 'desc', nulls: 'last' },
  ])
  const order = await cell(page, 0, 'order_id').innerText()
  await follow(page, orders.slug, () => link(page, 0, 'order_id').click())
  await expect(heading(page, lines.title)).toBeFocused()
  await expect(cell(page, 0, 'order_id')).toHaveText(order)
  const copied = page.url()
  expect(state(page).path).toHaveLength(2)
  const status = await page.locator('.report-run-status').innerText()
  const screen = await shownRows(page)
  expect(screen.length).toBeGreaterThan(0)
  // §4.3: eight columns, the order first.
  expect(screen[0]).toHaveLength(8)
  expect(screen[0]![0]).toBe(order)
  const frames = await trail(page)
    .getByRole('link')
    .evaluateAll((items) => items.map((item) => item.getAttribute('href')))

  const colleague = await browser.newContext({ baseURL })
  try {
    const other = await colleague.newPage()
    await login(other, 'acc_viewer')
    const calls = watch(other)
    await other.goto(copied)
    await expect(heading(other, lines.title)).toBeVisible()
    await expect(field(other, 'order_id')).toHaveValue(order)
    await expect(cell(other, 0, 'order_id')).toHaveText(order)
    await expect(other.locator('.report-run-status')).toHaveText(status)
    expect(await shownRows(other)).toEqual(screen)
    await expect(trail(other).getByRole('link')).toHaveText([
      'Каталог',
      sales.title,
      orders.title,
      lines.title,
    ])
    expect(
      await trail(other)
        .getByRole('link')
        .evaluateAll((items) => items.map((item) => item.getAttribute('href'))),
    ).toEqual(frames)
    // The address is run as it is: no drill is repeated for it.
    expect(calls).toMatchObject([
      {
        slug: lines.slug,
        kind: 'run',
        body: { parameters: { order_id: Number(order) }, offset: 0 },
      },
    ])
    // The breadcrumb of the address leads to the screen REF-2 was left on.
    await trail(other).getByRole('link').nth(2).click()
    await expect(other).toHaveURL(second)
    await expect(heading(other, orders.title)).toBeFocused()
    await expect(header(other, orders.labels.order_sales!)).toHaveAttribute(
      'aria-sort',
      'descending',
    )
    await expect(cell(other, 0, 'order_id')).toHaveText(order)
    expect(drills(calls)).toEqual([])
    expect(await other.pageErrors()).toEqual([])
  } finally {
    await colleague.close()
  }

  // Without can_view on REF-3 the same address is a refusal, not data.
  await grant(lines.slug, false)
  try {
    const stranger = await browser.newContext({ baseURL })
    try {
      const other = await stranger.newPage()
      await login(other, 'acc_viewer')
      const calls = watch(other)
      await other.goto(copied)
      await expect(other).toHaveURL('/403')
      await expect(heading(other, 'Недостаточно прав')).toBeVisible()
      await expect(
        other.locator('[data-message-key="route.forbidden"]'),
      ).toHaveText('Недостаточно прав для этого раздела.')
      await expect(other.getByRole('grid')).toHaveCount(0)
      expect(calls).toEqual([])
      expect(await other.pageErrors()).toEqual([])
    } finally {
      await stranger.close()
    }
  } finally {
    await grant(lines.slug, true)
  }
  await page.reload()
  await expect(cell(page, 0, 'order_id')).toHaveText(order)
})

test('UX-3 step 2, SEC-S8-02: the same link is refused once the reader loses can_view on its target', async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(180_000)
  await login(page, 'acc_viewer')
  const calls = watch(page)
  await page.goto(`/r/${sales.slug}`)
  await expect(link(page, 0, 'category_id')).toBeVisible()
  const saved = page.url()

  // Control (+): with can_view on the target the link is followed.
  await cell(page, 0, 'category_id').focus()
  const control = await follow(page, sales.slug, () =>
    page.keyboard.press('Enter'),
  )
  expect(control.response.status()).toBe(200)
  const trace = (await records(control.response))[0].trace_id
  await expect(heading(page, orders.title)).toBeFocused()
  await expect
    .poll(() => run(page.request, trace))
    .toMatchObject({ kind: 'drill', status: 'succeeded' })
  const target = state(page).params
  await page.goBack()
  await expect(page).toHaveURL(saved)
  await expect(link(page, 0, 'category_id')).toBeVisible()

  // Negative (−): only can_view on the target is taken away.
  await grant(orders.slug, false)
  try {
    // The grid still shows the link it was given: the UI gets the refusal.
    await cell(page, 0, 'category_id').focus()
    const denied = await follow(page, sales.slug, () =>
      page.keyboard.press('Enter'),
    )
    expect(denied.body).toEqual(control.body)
    expect(
      await refused(page.request, denied.response, 403, 'denied'),
    ).toMatchObject({ details: { message_key: 'auth.denied' } })
    const alert = page.getByRole('alert')
    await expect(alert).toHaveAttribute('data-message-key', 'run.denied')
    await expect(alert).toContainText('Нет прав на выполнение отчёта.')
    await expect(cell(page, 0, 'category_id')).toBeFocused()
    expect(page.url()).toBe(saved)
    await expect(cell(page, 0, 'month')).toBeVisible()
    await expect(page.locator('.report-run-status')).not.toContainText(
      'Выполняется переход',
    )

    // §5.5: the same body from a new session of the reader, with its token.
    const fresh = await readerSession(browser, baseURL)
    try {
      const again = await fresh.request.post(`${path(sales.slug)}/drill`, {
        headers: fresh.headers,
        data: control.body,
      })
      await refused(fresh.request, again, 403, 'denied')
      // The source no longer offers the link, and the target is closed.
      const source = await fresh.request.post(`${path(sales.slug)}/run`, {
        headers: fresh.headers,
        data: { parameters: {}, offset: 0, page_size: 100 },
      })
      expect(source.status()).toBe(200)
      const served = (await records(source)).filter(
        (line) => line.type === 'row',
      )
      expect(served.length).toBeGreaterThan(0)
      expect(served.flatMap((line) => line.links)).toEqual([])
      const direct = await fresh.request.post(`${path(orders.slug)}/run`, {
        headers: fresh.headers,
        data: { parameters: target, offset: 0, page_size: 100 },
      })
      expect(direct.status()).toBe(403)
      expect((await direct.json()).error_class).toBe('denied')
    } finally {
      await fresh.context.close()
    }

    // A reloaded source has plain text in the trigger column, and the typed
    // address of the target is a refusal.
    await page.reload()
    await expect(cell(page, 0, 'category_id')).toHaveText(
      String(control.body.values.category_id),
    )
    await expect(link(page, 0, 'category_id')).toHaveCount(0)
    await cell(page, 0, 'category_id').focus()
    await page.keyboard.press('Enter')
    await page.goto(`/r/${orders.slug}`)
    await expect(page).toHaveURL('/403')
    await expect(page.getByRole('grid')).toHaveCount(0)
    expect(drills(calls)).toHaveLength(2)
    expect(calls.filter((call) => call.slug === orders.slug)).toEqual([])
  } finally {
    await grant(orders.slug, true)
  }

  // With the right back the same link is offered and followed again.
  await page.goto(`/r/${sales.slug}`)
  await expect(link(page, 0, 'category_id')).toBeVisible()
  await cell(page, 0, 'category_id').focus()
  const restored = await follow(page, sales.slug, () =>
    page.keyboard.press('Enter'),
  )
  expect(restored.response.status()).toBe(200)
  expect(restored.body).toEqual(control.body)
  await expect(heading(page, orders.title)).toBeFocused()
})

test('UX-3 steps 2 and 3, SEC-S8-01: a link of another revision is denied, and a body that names a target or a mapping is refused', async ({
  page,
}) => {
  await login(page, 'acc_viewer')
  await page.goto(`/r/${sales.slug}`)
  await expect(link(page, 0, 'category_id')).toBeVisible()
  // Control (+): the drill REF-1 → REF-2 the UI makes, and the same body sent
  // again with the token of the session.
  const control = await follow(page, sales.slug, () =>
    link(page, 0, 'category_id').click(),
  )
  expect(control.response.status()).toBe(200)
  const opened = await records(control.response)
  await expect(heading(page, orders.title)).toBeFocused()
  const token = control.response.request().headers()['x-csrf-token']
  expect(token, 'CSRF token of the session').toBeTruthy()
  const send = (
    slug: string,
    data: unknown,
    sent: Record<string, string> = { 'X-CSRF-Token': token! },
  ) => page.request.post(`${path(slug)}/drill`, { data, headers: sent })
  const repeated = await send(sales.slug, control.body)
  expect(repeated.status()).toBe(200)
  const again = (await records(repeated))[0].trace_id
  expect(again).not.toBe(opened[0].trace_id)
  await expect
    .poll(() => run(page.request, again))
    .toMatchObject({
      kind: 'drill',
      status: 'succeeded',
      revision_id: views.get(orders.slug)!.revision.revision_id,
    })

  // SEC-S8-01: only link_id changes, to the link REF-2 → REF-3 that exists
  // and that the reader may follow from REF-2.
  const foreign = opened
    .find((line) => line.type === 'row')
    .links.find(
      (item: { trigger_column: string }) => item.trigger_column === 'order_id',
    ).revision_link_id
  expect(foreign).toMatch(/^[1-9][0-9]*$/)
  expect(foreign).not.toBe(control.body.link_id)
  await refused(
    page.request,
    await send(sales.slug, { ...control.body, link_id: foreign }),
    403,
    'denied',
  )
  // The slug of the URL is the source of a link and never makes one: the body
  // of REF-1 is no drill of REF-2 or of REF-3.
  for (const slug of [orders.slug, lines.slug])
    await refused(page.request, await send(slug, control.body), 403, 'denied')

  // Step 3: the DTO has no target and no mapping. This is a check of the
  // body, not of the ACL.
  for (const extra of [
    { target: lines.slug },
    { target_slug: lines.slug },
    { mapping: { order_id: 'category_id' } },
  ])
    await refused(
      page.request,
      await send(sales.slug, { ...control.body, ...extra }),
      400,
      'invalid_request',
    )

  // §5.5 step 3: without the token the refusal is of CSRF and proves no ACL.
  const bare = await send(sales.slug, control.body, {})
  expect(bare.status()).toBe(403)
  expect((await bare.json()).error_class).toBe('csrf')
  // None of the refusals has changed what the session may do.
  expect((await send(sales.slug, control.body)).status()).toBe(200)
})

test('UX-3 step 4: a NULL trigger makes no link, and a body that names its row is refused', async ({
  page,
}) => {
  // «Категории: переходы» of report_fixture.py: odd_id comes from a LEFT JOIN
  // and is NULL in every second row.
  await login(page, 'acc_viewer')
  const calls = watch(page)
  await page.goto('/r/drill_categories')
  await expect(cell(page, 1, 'category_name')).toHaveText('Condiments')
  const saved = page.url()
  await expect(link(page, 0, 'odd_id')).toHaveText('1')
  await expect(cell(page, 1, 'odd_id')).toHaveText('—')
  await expect(link(page, 1, 'odd_id')).toHaveCount(0)
  // Enter on the cell follows nothing: the focus stays in the grid.
  await cell(page, 1, 'odd_id').focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('ArrowLeft')
  await expect(cell(page, 1, 'category_name')).toBeFocused()
  expect(page.url()).toBe(saved)
  expect(drills(calls)).toEqual([])

  // Control (+): the link of the row above, as the UI sends it.
  const control = await follow(page, 'drill_categories', () =>
    link(page, 0, 'odd_id').click(),
  )
  expect(control.response.status()).toBe(200)
  expect(control.body.values).toEqual({
    category_id: 1,
    category_name: 'Beverages',
    odd_id: 1,
  })
  await expect(page).toHaveURL(/\/r\/drill_products\?/)
  // Negative (−): the same link with the row whose trigger is NULL.
  const forged = await page.request.post(`${path('drill_categories')}/drill`, {
    headers: {
      'X-CSRF-Token': control.response.request().headers()['x-csrf-token']!,
    },
    data: {
      ...control.body,
      values: { category_id: 2, category_name: 'Condiments', odd_id: null },
    },
  })
  await refused(page.request, forged, 400, 'invalid_request')
})

test('UI-5 S8: the chain to REF-3 is walked with the keyboard alone, and the focus is never trapped', async ({
  page,
}, info) => {
  test.setTimeout(180_000)
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/')
  const calls = watch(page)

  // §3.2 step 1: the palette opens REF-1.
  await page.keyboard.press('Control+k')
  await expect(
    page.getByRole('combobox', { name: 'Поиск отчётов' }),
  ).toBeFocused()
  await page.keyboard.type(sales.slug)
  const found = page.getByRole('option')
  await expect(found).toHaveCount(1)
  await expect(found).toContainText(sales.title)
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(`/r/${sales.slug}`)
  await expect(heading(page, sales.title)).toBeFocused()
  await expect(cell(page, 0, 'month')).toBeVisible()

  // Tab leaves the heading, passes the form and the headers and enters the
  // grid; the arrows reach the trigger cell.
  const toSales = await tabToGrid(page)
  await info.attach('tab-stops-ref-1', {
    body: toSales.join('\n'),
    contentType: 'text/plain',
  })
  expect(collapsed(toSales)).toEqual([
    'input from_date',
    'input to_date',
    'button Выполнить',
    'button Таблица',
    'button График',
    ...Object.keys(sales.labels).map((name) => `header ${name}`),
    'cell 0 month',
  ])
  await page.keyboard.press('ArrowRight')
  await expect(cell(page, 0, 'category_id')).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await expect(cell(page, 2, 'category_id')).toBeFocused()
  const one = await follow(page, sales.slug, () => page.keyboard.press('Enter'))
  expect(one.response.status()).toBe(200)
  await expect(page).toHaveURL(new RegExp(`/r/${orders.slug}\\?`))
  const params = {
    month: one.body.values.month,
    category_id: one.body.values.category_id,
  }
  const left = { slug: sales.slug, params: {}, sort: [], offset: 0 }
  expect(state(page)).toEqual({ params, path: [left] })
  // The transition puts the focus on the heading of the target, and Tab goes
  // on from there.
  await expect(heading(page, orders.title)).toBeFocused()
  await expect(cell(page, 0, 'order_id')).toBeVisible()
  const toOrders = await tabToGrid(page)
  await info.attach('tab-stops-ref-2', {
    body: toOrders.join('\n'),
    contentType: 'text/plain',
  })
  expect(collapsed(toOrders)).toEqual([
    'input month',
    'input category_id',
    'button Выполнить',
    ...Object.keys(orders.labels).map((name) => `header ${name}`),
    'cell 0 order_id',
  ])
  const second = page.url()
  const two = await follow(page, orders.slug, () =>
    page.keyboard.press('Enter'),
  )
  expect(two.response.status()).toBe(200)
  await expect(page).toHaveURL(new RegExp(`/r/${lines.slug}\\?`))
  expect(state(page)).toEqual({
    params: { order_id: two.body.values.order_id },
    path: [left, { slug: orders.slug, params, sort: [], offset: 0 }],
  })
  await expect(heading(page, lines.title)).toBeFocused()
  await expect(cell(page, 0, 'order_id')).toHaveText(
    String(two.body.values.order_id),
  )

  // The way back is in reach of the keyboard too: the breadcrumb is the stop
  // before the heading, and the screen it opens is left by Tab again.
  await page.keyboard.press('Shift+Tab')
  await expect(trail(page).getByRole('link').nth(2)).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(second)
  await expect(heading(page, orders.title)).toBeFocused()
  await expect(cell(page, 0, 'order_id')).toBeVisible()
  expect((await tabToGrid(page)).at(-1)).toBe('cell 0 order_id')
  expect(drills(calls)).toHaveLength(2)
  expect(runs(calls).map((call) => call.slug)).toEqual([
    sales.slug,
    orders.slug,
  ])
})

test('UX-3 step 5: publishing a revision of REF-3 with another parameter contract is refused with the list of its sources', async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(180_000)
  const before = views.get(lines.slug)!
  // §4.3 with one more required parameter: sealed as revision 2, not published.
  await content(
    lines,
    `${await referenceSQL(lines.section)}\n  AND od.product_id >= :min_product_id`,
    [
      ...lines.parameters,
      parameter('min_product_id', 'integer', true, null, 1),
    ],
    { order_id: null, min_product_id: 1 },
  )
  const sealed = await seal(lines.slug)
  expect(sealed.revision_no, 'the revision with the other contract').toBe(2)

  await login(page)
  await page.goto(`/authoring/${lines.slug}`)
  await expect(page.getByText(/Опубликованная ревизия: 1 /)).toBeVisible()
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${lines.slug}/publish`) &&
      r.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Publish', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await expect(
    dialog.getByLabel('Ревизия для публикации', { exact: true }),
  ).toHaveValue(sealed.revision_id)
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const response = await pending
  expect(response.status()).toBe(409)
  expect(response.request().postDataJSON()).toMatchObject({
    revision_id: sealed.revision_id,
  })
  expect(await response.json()).toMatchObject({
    error_class: 'conflict',
    details: {
      message_key: 'publication.incompatible_contract',
      links: [{ report_slug: orders.slug, trigger_column: 'order_id' }],
    },
  })
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(
    page.locator('[data-message-key="publication.incompatible_contract"]'),
  ).toHaveText(
    'Публикация отклонена: контракты связанных отчётов несовместимы. Проверьте перечисленные отчёты.',
  )
  await expect(
    page
      .getByRole('list', { name: 'Отчёты с несовместимыми контрактами' })
      .getByRole('listitem'),
  ).toHaveText([orders.slug])
  await expect(page.getByText(/Опубликованная ревизия: 1 /)).toBeVisible()
  expect(await view(lines.slug), 'the publication of REF-3').toMatchObject({
    report: { published_revision_id: before.report.published_revision_id },
    revision: {
      revision_no: 1,
      param_contract_hash: before.revision.param_contract_hash,
    },
  })

  // The source keeps its link: the reader still drills REF-2 → REF-3.
  const reader = await browser.newContext({ baseURL })
  try {
    const other = await reader.newPage()
    await login(other, 'acc_viewer')
    await other.goto(`/r/${orders.slug}`)
    await expect(link(other, 0, 'order_id')).toBeVisible()
    const made = await follow(other, orders.slug, () =>
      link(other, 0, 'order_id').click(),
    )
    expect(made.response.status()).toBe(200)
    await expect(heading(other, lines.title)).toBeFocused()
    await expect(other.getByText('Ревизия 1', { exact: true })).toBeVisible()
    await expect(cell(other, 0, 'order_id')).toHaveText(
      String(made.body.values.order_id),
    )
    expect(await other.pageErrors()).toEqual([])
  } finally {
    await reader.close()
  }
})

test('S8 DoD: a pii column is not offered as a link trigger, and the API refuses a link on it', async ({
  page,
}) => {
  await login(page)
  await page.goto(`/authoring/${orders.slug}?tab=links`)
  await expect(
    page.getByRole('heading', { name: 'Связи', exact: true }),
  ).toBeVisible()
  await page
    .getByRole('button', { name: 'Добавить связь', exact: true })
    .click()
  const offered = await page
    .getByLabel('Колонка-триггер', { exact: true })
    .locator('option')
    .evaluateAll((options) =>
      options
        .map((option) => (option as HTMLOptionElement).value)
        .filter(Boolean),
    )
  expect([...offered].sort()).toEqual(
    Object.keys(orders.labels)
      .filter((name) => name !== 'ship_name')
      .sort(),
  )
  await page.getByRole('button', { name: 'Отмена', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // The same rule at the API: a second link of the draft on a column.
  const original = await read(orders.slug)
  expect(
    original.columns.find((column) => column.name === 'ship_name'),
  ).toMatchObject({ visible: true, sensitivity: 'pii', is_link_trigger: false })
  const linked = (draft: Draft, name: string): Draft => ({
    ...draft,
    columns: draft.columns.map((column) =>
      column.name === name ? { ...column, is_link_trigger: true } : column,
    ),
    links: [...draft.links, { ...draft.links[0]!, trigger_column: name }],
  })
  // Control (+): a column that is not sensitive is accepted as a trigger.
  await write(orders.slug, linked(original, 'ship_country'))
  const accepted = await read(orders.slug)
  expect(accepted.links.map((item) => item.trigger_column).sort()).toEqual([
    'order_id',
    'ship_country',
  ])
  // Negative (−): only the column changes, to the pii one.
  const forged = await api.put(`${path(orders.slug)}/draft`, {
    headers,
    data: body(linked({ ...original, version: accepted.version }, 'ship_name')),
  })
  expect(forged.status(), await forged.text()).toBe(400)
  expect((await forged.json()).error_class).toBe('invalid_request')
  expect(await read(orders.slug), 'the draft is not written').toEqual(accepted)
  // The draft goes back to the content of its published revision.
  await write(orders.slug, { ...original, version: accepted.version })
})
