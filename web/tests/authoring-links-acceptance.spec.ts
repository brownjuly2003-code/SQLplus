import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import {
  expect,
  test,
  type APIRequestContext,
  type BrowserContext,
  type Page,
  type TestInfo,
} from '@playwright/test'
import { action, login, save, tab } from './authoring-helpers'
import { screenshotPath } from './screenshots'

// S7b acceptance (plan.md S7b DoD; docs/ACCEPTANCE.md §12, row UX-3): the
// canonical links REF-1 → REF-2 → REF-3 are made in the Links editor, and the
// three DoD controls run on the same reports.
//
// The carriers of this proof are three reports the spec creates through the
// API with the content of §4.1–§4.3 and publishes WITHOUT links: the slugs
// `…_s7b` in the folder S7b. The `_ui` reports of authoring-acceptance.spec.ts
// exist only inside that spec and are retired at its end, and the canonical
// API fixtures are shared by the report specs and must not get new revisions.
// Everything about links, ACL and history is then done through the UI.
// Drill itself (cells as links, navigation) is S8: nothing here asserts it.
//
// The tests share the carriers and run in order: a later one starts from what
// the earlier ones published.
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
  base_revision_id: string | null
} & Record<string, unknown>
type Sealed = { revision_id: string; revision_no: number }
type View = {
  report: { report_id: string; published_revision_id: string }
  revision: Sealed & { param_contract_hash: string }
}
type Detail = { sql_text: string; links: Link[]; columns: Column[] }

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
  slug: 'order_lines_s7b',
  title: 'Строки заказа',
  parameters: [parameter('order_id', 'integer', false, null, 0)],
  labels: {},
  keys: ['order_id', 'product_id'],
  sort: ['order_id', 'product_id'],
}
const orders: Carrier = {
  section: '4.2',
  slug: 'orders_by_month_category_s7b',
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
  slug: 'sales_by_month_category_s7b',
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

// The API session of the author: its own context and CSRF token, so that no
// page of a test loses its token to a write made here.
let session: BrowserContext | undefined
let api: APIRequestContext
let headers: Record<string, string>
const created: string[] = []
const original = new Map<string, unknown[]>()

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
    data: Object.fromEntries(
      fields.map((key) => [
        key,
        key === 'links' ? draft.links.map(plain) : draft[key],
      ]),
    ),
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
// Seal the draft as it is and publish the new revision.
async function publish(slug: string): Promise<Sealed> {
  const sealed = await api.post(`${path(slug)}/seal`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { version: (await read(slug)).version },
  })
  expect(sealed.status(), `seal ${slug}: ${await sealed.text()}`).toBe(201)
  const revision: Sealed = await sealed.json()
  const published = await api.post(`${path(slug)}/publish`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { revision_id: revision.revision_id },
  })
  expect(published.status(), `publish ${slug}: ${await published.text()}`).toBe(
    200,
  )
  return revision
}
async function view(slug: string): Promise<View> {
  const response = await api.get(path(slug))
  expect(response.status(), `report ${slug}`).toBe(200)
  return response.json()
}
async function detail(slug: string, revisionId: string): Promise<Detail> {
  const response = await api.get(`${path(slug)}/revisions/${revisionId}`)
  expect(response.status(), `revision ${revisionId} of ${slug}`).toBe(200)
  return response.json()
}
// Newest first.
async function revisions(slug: string): Promise<Sealed[]> {
  const response = await api.get(`${path(slug)}/history`)
  expect(response.status(), `history of ${slug}`).toBe(200)
  return (await response.json()).items.map(
    (item: { revision: Sealed }) => item.revision,
  )
}
// The content of a carrier: SQL and parameters, then the settings of the
// captured columns, the way web/tests/report_fixture.py makes the API fixtures.
async function content(
  carrier: Carrier,
  sqlText: string,
  parameters: Carrier['parameters'],
  values: Record<string, unknown>,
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
  })
  await capture(carrier.slug, draft.version, values)
}
async function carry(carrier: Carrier, connectionId: string) {
  const made = await api.post('/api/v1/reports', {
    headers,
    data: {
      slug: carrier.slug,
      title: carrier.title,
      folder: 'S7b',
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
  )
  const first = await publish(carrier.slug)
  expect(first.revision_no, `first revision of ${carrier.slug}`).toBe(1)
  expect((await detail(carrier.slug, first.revision_id)).links).toEqual([])
  const acl = await api.get(`${path(carrier.slug)}/acl`)
  expect(acl.status(), `ACL of ${carrier.slug}`).toBe(200)
  original.set(carrier.slug, (await acl.json()).entries)
}
// The parameter contract of REF-3: §4.3 itself, or §4.3 with one more required
// parameter (the incompatible target of control a). A new published revision.
async function contract(extra: boolean) {
  const base = await referenceSQL(lines.section)
  await content(
    lines,
    extra ? `${base}\n  AND od.product_id >= :min_product_id` : base,
    extra
      ? [
          ...lines.parameters,
          parameter('min_product_id', 'integer', true, null, 1),
        ]
      : lines.parameters,
    extra ? { order_id: null, min_product_id: 1 } : { order_id: null },
  )
  await publish(lines.slug)
  return (await view(lines.slug)).revision.param_contract_hash
}

test.beforeAll(async ({ browser }) => {
  test.setTimeout(180_000)
  session = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  api = session.request
  const auth = await api.post('/api/v1/auth/login', {
    data: { login: 'acc_author', password: 'SQLplus-browser-fixture-2026' },
  })
  expect(auth.status(), 'carrier author login').toBe(200)
  headers = { 'x-csrf-token': (await auth.json()).csrf_token }
  const choices = await api.get('/api/v1/connections')
  expect(choices.status(), 'connections').toBe(200)
  const connection = (await choices.json()).items.find(
    (c: { name: string }) => c.name === 'northwind',
  )
  expect(connection, 'northwind fixture connection').toBeDefined()
  // Targets first: a link is made only to a published report.
  for (const carrier of [lines, orders, sales])
    await carry(carrier, connection.connection_id)
})

// The catalog, the palette and the report specs share this database: the
// carriers are retired through the UI and their ACL is put back, also after a
// failed test. A fresh page keeps the cleanup apart from a broken editor.
test.afterAll(async ({ browser }) => {
  test.setTimeout(180_000)
  const failures: unknown[] = []
  const context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  try {
    const editor = await context.newPage()
    await login(editor)
    // Sources before their targets.
    for (const slug of created.splice(0).reverse()) {
      try {
        // This API write restores only ACL, never report content.
        if (original.has(slug)) {
          const restored = await api.put(`${path(slug)}/acl`, {
            headers,
            data: { entries: original.get(slug) },
          })
          expect(restored.status(), `cleanup ACL of ${slug}`).toBe(200)
        }
      } catch (error) {
        failures.push(error)
      }
      try {
        await editor.goto(`/authoring/${slug}`)
        const status = editor.getByText(/Статус: /)
        await expect(status).toBeVisible()
        if ((await status.textContent())?.includes('published')) {
          expect((await action(editor, slug, 'Retire')).status()).toBe(200)
          await expect(editor.getByText(/Статус: retired/)).toBeVisible()
        }
      } catch (error) {
        failures.push(error)
      }
    }
  } finally {
    await context.close()
    await session?.close()
  }
  expect(failures, 'cleanup must restore shared catalog data').toEqual([])
})
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

const errors = (page: Page) => page.locator('[data-link-error]')
const contractChanged =
  'Контракт параметров цели изменился. Обновите контракт связи.'
async function openLinks(page: Page, slug: string) {
  await page.goto(`/authoring/${slug}?tab=links`)
  await expect(
    page.getByRole('heading', { name: 'Связи', exact: true }),
  ).toBeVisible()
}
async function addLink(page: Page, link: Wanted) {
  await page
    .getByRole('button', { name: 'Добавить связь', exact: true })
    .click()
  await page
    .getByLabel('Колонка-триггер', { exact: true })
    .selectOption(link.trigger)
  await page.getByLabel('Поиск цели', { exact: true }).fill(link.target.slug)
  await page
    .getByRole('button', {
      name: `${link.target.title} · ${link.target.slug}`,
      exact: true,
    })
    .click()
  for (const [name, column] of Object.entries(link.mapping))
    await page
      .getByLabel(`Источник для ${name}`, { exact: true })
      .selectOption(column)
  await page.getByLabel('Подпись связи', { exact: true }).fill(link.label)
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const row = page.locator('#author-link-0')
  await expect(row).toContainText(link.target.slug)
  await expect(row).toContainText(link.label)
  for (const [name, column] of Object.entries(link.mapping))
    await expect(row).toContainText(`${name} ← ${column}`)
}
// The Links tab checks its targets when it is opened.
async function recheck(page: Page) {
  await tab(page, 'Дизайн')
  await page.getByRole('tab', { name: /^Связи/ }).click()
}
function writes(page: Page, slug: string) {
  const urls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (request.method() !== 'GET' && url.pathname.startsWith(`${path(slug)}/`))
      urls.push(`${request.method()} ${url.pathname}`)
  })
  return urls
}
async function saveAcl(page: Page, slug: string) {
  await page.getByRole('button', { name: 'Сохранить ACL', exact: true }).click()
  const response = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === `${path(slug)}/acl` &&
      r.request().method() === 'PUT',
  )
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .click()
  return response
}
// One user gets one right in the ACL editor of a report.
async function grant(page: Page, slug: string, user: string, right: string) {
  await page.goto(`/authoring/${slug}?tab=acl`)
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toBeVisible()
  await page
    .getByLabel('Найти пользователя', { exact: true })
    .fill(user.match(/\((.+)\)$/)![1]!)
  await page
    .getByRole('button', { name: `Добавить ${user}`, exact: true })
    .click()
  await page
    .getByRole('checkbox', { name: `${user}: ${right}`, exact: true })
    .check()
  expect((await saveAcl(page, slug)).status(), `ACL of ${slug}`).toBe(200)
  await expect(
    page.getByRole('status').filter({ hasText: 'ACL сохранён.' }),
  ).toHaveText('ACL сохранён.')
}
// Written to docs/img only by a run with SQLPLUS_UPDATE_SCREENSHOTS=1. The
// page is taken from its top and with finished transitions: the header is
// sticky, and a change of the theme or of the viewport animates the buttons.
async function shot(page: Page, info: TestInfo, name: string) {
  await page.evaluate(() => document.fonts.ready)
  await page.evaluate(() => window.scrollTo(0, 0))
  const file = screenshotPath(name)
  await page.screenshot({ path: file, fullPage: true, animations: 'disabled' })
  await info.attach(name, { path: file, contentType: 'image/png' })
}

test('DoD a: a target whose contract changed before Seal is an error and blocks Seal; the refreshed link seals, the §4.2 link is published', async ({
  page,
}) => {
  test.setTimeout(240_000)
  await login(page)
  await openLinks(page, orders.slug)
  await addLink(page, fromOrders)
  expect(
    (await save(page, orders.slug)).status(),
    'Save of the §4.2 link',
  ).toBe(200)
  const target = await view(lines.slug)
  const canonical = target.revision.param_contract_hash
  expect(
    (await read(orders.slug)).links.map(plain),
    'the link saved in the draft of REF-2',
  ).toEqual([wanted(fromOrders, target)])

  // Before the source is sealed its target gets another parameter contract.
  const other = await contract(true)
  expect(other, 'hash of the changed contract').not.toBe(canonical)
  await recheck(page)
  await expect(errors(page)).toHaveText([contractChanged])
  const urls = writes(page, orders.slug)
  await tab(page, 'Дизайн')
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
  await expect(page.locator('#author-link-0')).toBeFocused()
  await expect(
    page.getByRole('tab', { name: 'Связи — есть ошибки', exact: true }),
  ).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(urls, 'requests of a Seal with an incompatible target').toEqual([])
  expect(
    (await revisions(orders.slug)).map((r) => r.revision_no),
    'revisions of REF-2 after the refused Seal',
  ).toEqual([1])

  // The contract is refreshed; the new required parameter must be mapped.
  await page
    .getByRole('button', { name: 'Обновить контракт', exact: true })
    .click()
  const kept = page.getByLabel('Источник для order_id', { exact: true })
  const added = page.getByLabel('Источник для min_product_id', { exact: true })
  await expect(kept).toHaveValue('order_id')
  await expect(added).toHaveValue('')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.locator('#link-form-error')).toHaveText(
    'Обязательный параметр без значения по умолчанию нужно связать с колонкой.',
  )
  await expect(added).toBeFocused()
  await added.selectOption('order_id')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(errors(page)).toHaveCount(0)
  expect(
    (await save(page, orders.slug)).status(),
    'Save of the refreshed link',
  ).toBe(200)
  const refreshed = await action(page, orders.slug, 'Seal')
  expect(refreshed.status(), await refreshed.text()).toBe(201)
  expect(
    (await detail(orders.slug, (await refreshed.json()).revision_id)).links.map(
      plain,
    ),
    'the link of the revision sealed against the changed contract',
  ).toEqual([
    {
      ...wanted(fromOrders, target),
      target_param_contract_hash: other,
      mapping: { order_id: 'order_id', min_product_id: 'order_id' },
    },
  ])

  // §4.3 comes back, so that the published link is the canonical one.
  expect(await contract(false), 'hash of the §4.3 contract').toBe(canonical)
  await recheck(page)
  await expect(errors(page)).toHaveText([contractChanged])
  await page
    .getByRole('button', { name: 'Обновить контракт', exact: true })
    .click()
  await expect(kept).toHaveValue('order_id')
  await expect(added).toHaveCount(0)
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(errors(page)).toHaveCount(0)
  expect(
    (await save(page, orders.slug)).status(),
    'Save of the canonical link',
  ).toBe(200)
  const sealed = await action(page, orders.slug, 'Seal')
  expect(sealed.status(), await sealed.text()).toBe(201)
  const published = await action(page, orders.slug, 'Publish')
  expect(published.status(), await published.text()).toBe(200)
  await expect(page.getByText(/Опубликованная ревизия: 3 /)).toBeVisible()
  expect(
    (await revisions(orders.slug)).map((r) => r.revision_no),
    'revisions of REF-2',
  ).toEqual([3, 2, 1])
})

test('§4.1 and §4.2: the links made in the editor are the canonical links of the published revisions; the three reports open', async ({
  page,
}, info) => {
  test.setTimeout(180_000)
  await login(page)
  await page.getByLabel('Тема', { exact: true }).selectOption('light')
  await openLinks(page, sales.slug)
  await addLink(page, fromSales)
  expect((await save(page, sales.slug)).status(), 'Save of the §4.1 link').toBe(
    200,
  )
  await page
    .getByRole('button', { name: 'Изменить связь 1', exact: true })
    .click()
  await expect(page.getByLabel('Подпись связи', { exact: true })).toHaveValue(
    fromSales.label,
  )
  await expect(
    page.getByLabel('Источник для category_id', { exact: true }),
  ).toHaveValue('category_id')
  await shot(page, info, 's7b-links-light.png')
  await page.getByRole('button', { name: 'Отмена', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const sealed = await action(page, sales.slug, 'Seal')
  expect(sealed.status(), await sealed.text()).toBe(201)
  const published = await action(page, sales.slug, 'Publish')
  expect(published.status(), await published.text()).toBe(200)
  await expect(page.getByText(/Опубликованная ревизия: 2 /)).toBeVisible()

  for (const [source, link] of [
    [sales, fromSales],
    [orders, fromOrders],
  ] as const) {
    const revision = await detail(
      source.slug,
      (await view(source.slug)).report.published_revision_id,
    )
    expect(
      revision.links.map(plain),
      `links of the published revision of ${source.slug}`,
    ).toEqual([wanted(link, await view(link.target.slug))])
    expect(
      revision.columns.filter((c) => c.is_link_trigger).map((c) => c.name),
      `link triggers of ${source.slug}`,
    ).toEqual([link.trigger])
  }
  const last = await detail(
    lines.slug,
    (await view(lines.slug)).report.published_revision_id,
  )
  expect(last.links, 'links of REF-3').toEqual([])
  expect(
    last.columns.filter((c) => c.is_link_trigger).map((c) => c.name),
    'link triggers of REF-3',
  ).toEqual([])
  expect(last.sql_text, 'REF-3 is published with the §4.3 SQL').toBe(
    await referenceSQL(lines.section),
  )

  for (const [carrier, column] of [
    [sales, 'month'],
    [orders, 'order_id'],
    [lines, 'order_id'],
  ] as const) {
    await page.goto(`/r/${carrier.slug}`)
    await expect(
      page.getByRole('heading', {
        level: 1,
        name: carrier.title,
        exact: true,
      }),
    ).toBeVisible()
    await expect(
      page.locator(`[row-id="0"] [col-id="${column}"]`),
      `first row of ${carrier.slug}`,
    ).toBeVisible()
  }
})

test('the viewer is granted in the ACL editor, finds the three reports in the catalog and opens them', async ({
  page,
  browser,
  baseURL,
}, info) => {
  test.setTimeout(180_000)
  await login(page)
  for (const carrier of [sales, orders, lines])
    await grant(page, carrier.slug, 'Анна Смирнова (acc_viewer)', 'Просмотр')
  await page.getByLabel('Тема', { exact: true }).selectOption('dark')
  await expect(
    page.getByRole('checkbox', {
      name: 'Анна Смирнова (acc_viewer): Просмотр',
      exact: true,
    }),
  ).toBeChecked()
  await shot(page, info, 's7b-acl-dark.png')

  const viewer = await browser.newContext({ baseURL })
  try {
    const reader = await viewer.newPage()
    await login(reader, 'acc_viewer')
    await reader.goto('/?folder=S7b')
    for (const carrier of [sales, orders, lines])
      await expect(
        reader
          .locator(`a[href="/r/${carrier.slug}"]`)
          .and(reader.getByRole('link', { name: carrier.title, exact: true })),
      ).toBeVisible()
    for (const [carrier, number, column] of [
      [sales, 2, 'month'],
      [orders, 3, 'order_id'],
      [lines, 3, 'order_id'],
    ] as const) {
      await reader.goto(`/r/${carrier.slug}`)
      await expect(
        reader.getByText(`Ревизия ${number}`, { exact: true }),
        `published revision of ${carrier.slug}`,
      ).toBeVisible()
      await expect(
        reader.locator(`[row-id="0"] [col-id="${column}"]`),
        `first row of ${carrier.slug}`,
      ).toBeVisible()
      if (carrier === orders)
        await expect(
          reader.locator('[row-id="0"] [col-id="ship_name"]'),
        ).toHaveText('***')
    }
    expect(await reader.pageErrors()).toEqual([])
  } finally {
    await viewer.close()
  }
})

test('DoD b: an editor without can_manage_acl gets the denied ACL tab and the UI sends no ACL request', async ({
  page,
  browser,
  baseURL,
}) => {
  const slug = orders.slug
  await login(page)
  await grant(
    page,
    slug,
    'Автор без доступа (acc_author_noedit)',
    'Редактирование',
  )
  const directory = await api.get(
    `${path(slug)}/acl/principals?limit=100&search=acc_author_noedit`,
  )
  expect(directory.status(), 'directory').toBe(200)
  const user = (await directory.json()).items.find(
    (item: { login: string }) => item.login === 'acc_author_noedit',
  )
  const acl = await api.get(`${path(slug)}/acl`)
  expect(
    (await acl.json()).entries.find(
      (entry: { user_id: string | null }) => entry.user_id === user.user_id,
    ),
    'the rights of the editor',
  ).toMatchObject({
    can_view: false,
    can_view_pii: false,
    can_export: false,
    can_edit: true,
    can_publish: false,
    can_manage_acl: false,
  })

  const context = await browser.newContext({ baseURL })
  try {
    const editor = await context.newPage()
    await login(editor, 'acc_author_noedit')
    const urls: string[] = []
    editor.on('request', (request) => {
      const url = new URL(request.url())
      if (url.pathname.startsWith(`${path(slug)}/acl`))
        urls.push(`${request.method()} ${url.pathname}`)
    })
    await editor.goto(`/authoring/${slug}?tab=acl`)
    await expect(
      editor.locator(
        '[data-author-panel="acl"] [data-message-key="run.denied"]',
      ),
    ).toHaveText('Недостаточно прав для этого действия.')
    await expect(editor.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(
      0,
    )
    expect(urls, 'ACL requests of the UI without can_manage_acl').toEqual([])
    const forced = await editor.request.get(`${path(slug)}/acl`)
    expect(forced.status(), 'forced GET of the ACL').toBe(403)
    expect((await forced.json()).error_class).toBe('denied')
    expect(await editor.pageErrors()).toEqual([])
  } finally {
    await context.close()
  }
})

test('DoD c: rollback of REF-1 to r1 gives a draft with the SQL of r1 and without the link; r2 with the link stays published', async ({
  page,
}, info) => {
  test.setTimeout(180_000)
  const [r2, r1] = await revisions(sales.slug)
  expect([r2?.revision_no, r1?.revision_no], 'revisions of REF-1').toEqual([
    2, 1,
  ])
  await login(page)
  await page.getByLabel('Тема', { exact: true }).selectOption('light')
  await page.goto(
    `/authoring/${sales.slug}/history?revision_id=${r2!.revision_id}`,
  )
  await page.getByRole('tab', { name: 'Связи', exact: true }).click()
  const change = page
    .getByRole('table', { name: 'Связи: отличия r1 → r2', exact: true })
    .getByRole('row')
    .filter({ hasText: '/links/0' })
  await expect(change.getByRole('cell').first()).toHaveText('Добавлено')
  await expect(change).toContainText(fromSales.label)
  await shot(page, info, 's7b-history-light.png')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByLabel('Ревизия', { exact: true })).toHaveValue(
    r2!.revision_id,
  )
  // The header animates across the breakpoint, and the page is wider than
  // the viewport until it ends: the screenshot waits for the settled layout.
  await expect
    .poll(
      () =>
        page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      { message: 'the page does not scroll sideways' },
    )
    .toBe(true)
  await shot(page, info, 's7b-history-mobile.png')
  await page.setViewportSize({ width: 1440, height: 1000 })

  await page.goto(
    `/authoring/${sales.slug}/history?revision_id=${r1!.revision_id}`,
  )
  const before = await read(sales.slug)
  await page
    .getByRole('button', { name: 'Создать черновик из r1', exact: true })
    .click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toContainText(
    `Текущий черновик (версия ${before.version}) будет заменён`,
  )
  const pending = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === `${path(sales.slug)}/rollback` &&
      r.request().method() === 'POST',
  )
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  expect((await pending).status(), 'rollback').toBe(200)
  await expect(page).toHaveURL(new RegExp(`/authoring/${sales.slug}$`))
  await expect(
    page.getByRole('status').filter({ hasText: 'Черновик создан из r1' }),
  ).toBeFocused()

  const first = await detail(sales.slug, r1!.revision_id)
  expect(first.sql_text, 'r1 holds the §4.1 SQL').toBe(
    await referenceSQL(sales.section),
  )
  const shown = await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .evaluate((element) =>
      [...element.querySelectorAll('.cm-line')]
        .map((line) => line.textContent)
        .join('\n'),
    )
  expect(shown, 'SQL in the editor after the rollback').toBe(first.sql_text)
  const draft = await read(sales.slug)
  expect(draft.sql_text, 'SQL of the draft').toBe(first.sql_text)
  expect(draft.links, 'links of the draft made from r1').toEqual([])
  expect(
    draft.columns.filter((c) => c.is_link_trigger).map((c) => c.name),
    'link triggers of the draft made from r1',
  ).toEqual([])
  expect(String(draft.base_revision_id), 'base revision of the draft').toBe(
    r1!.revision_id,
  )
  const current = await view(sales.slug)
  expect(current.report.published_revision_id, 'published revision').toBe(
    r2!.revision_id,
  )
  expect(
    (await detail(sales.slug, r2!.revision_id)).links.map(plain),
    'the published revision keeps its link',
  ).toEqual([wanted(fromSales, await view(orders.slug))])
  await expect(page.getByText(/Опубликованная ревизия: 2 /)).toBeVisible()
  await page.getByRole('tab', { name: /^Связи/ }).click()
  await expect(
    page.getByRole('heading', { name: 'Связи', exact: true }),
  ).toBeVisible()
  await expect(page.locator('#author-link-0')).toHaveCount(0)
})
