import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import {
  expect,
  test,
  type APIRequestContext,
  type Page,
  type Response,
} from '@playwright/test'
import { parseSearch, reportSearch } from '../src/lib/report-state'
import { keepStreamBodies, streamText } from './stream-body'

// S12-DISC-01b (docs/SECURITY.md §6.1, SEC-S6-01, SEC-S6-02 and the
// S12-DISC-01 row of §10): what the browser shows a reader without
// can_view_pii of a pii and a secret column, and what a tab keeps of a reader
// once the session is over.
//
// The carriers are two reports of a dedicated author on a dedicated copy of the
// northwind connection: the categories, linked on category_id to the products
// of a category, the way the drill carriers of report_fixture.py are. Each has
// a column of every sensitivity whose values are SQL literals, fresh for every
// run of the spec: the target data stay as they are. The first reader may view
// both and export the categories; the next reader has no right on either. The
// fixture admin makes the users and the connection through the API, and the
// end of the spec retires and deactivates all of them. The shared seed, its
// accounts and its carriers are not touched.
//
// The tab is searched for everything a script or an assistive technology can
// read of it: the DOM with its attributes and the values of its fields, the
// accessibility tree, the addresses with their state decoded, the title, the
// history entry and the storage of the origin. A tab that kept a page of the
// first reader shows it to the next one without asking the server: the next
// reader must get the refusal of the server instead.

const fixturePassword = 'SQLplus-browser-fixture-2026'
const password = 'S12-disclosure-temporary-2026'
const run = randomUUID().replaceAll('-', '').slice(0, 8)
const fresh = (kind: string) => `s12${kind}${randomUUID().replaceAll('-', '')}`
const sentinel = {
  none: fresh('none'),
  pii: fresh('pii'),
  secret: fresh('secret'),
}
const raw = [sentinel.pii, sentinel.secret]
const marks = Object.entries(sentinel)
  .map(([kind, value]) => `'${value}'::text AS ${kind}_mark`)
  .join(', ')
const sensitivity: Record<string, string> = {
  pii_mark: 'pii',
  secret_mark: 'secret',
}
const labels: Record<string, string> = {
  category_id: 'Код категории',
  category_name: 'Категория',
  product_id: 'Товар',
  product_name: 'Название',
  none_mark: 'Открытая метка',
  pii_mark: 'Персональная метка',
  secret_mark: 'Секретная метка',
}
type Carrier = {
  slug: string
  title: string
  sql: string
  parameters: Record<string, unknown>[]
  values: Record<string, unknown>
  key: string
  exported: boolean
}
const target: Carrier = {
  slug: `s12_disc_products_${run}`,
  title: `Раскрытие ${run}: товары категории`,
  sql: `SELECT p.product_id AS product_id, p.product_name AS product_name, ${marks}
FROM products AS p WHERE p.category_id = :category_id`,
  parameters: [
    {
      name: 'category_id',
      pg_type: 'smallint',
      ui_type: 'number',
      required: true,
      default_value: 1,
      allowed_values: null,
      sensitivity: 'none',
      position: 0,
    },
  ],
  values: { category_id: 1 },
  key: 'product_id',
  exported: false,
}
const source: Carrier = {
  slug: `s12_disc_categories_${run}`,
  title: `Раскрытие ${run}: категории`,
  sql: `SELECT c.category_id AS category_id, c.category_name AS category_name, ${marks}
FROM categories AS c`,
  parameters: [],
  values: {},
  key: 'category_id',
  exported: true,
}
type Reader = { login: string; name: string; role: string; id?: string }
const author: Reader = {
  login: `s12_disc_author_${run}`,
  name: `Автор раскрытия ${run}`,
  role: 'author',
}
const first: Reader = {
  login: `s12_disc_first_${run}`,
  name: `Первый читатель ${run}`,
  role: 'viewer',
}
const next: Reader = {
  login: `s12_disc_next_${run}`,
  name: `Второй читатель ${run}`,
  role: 'viewer',
}
// What the first reader was shown: the values of its rows whatever their
// sensitivity, the reports it opened, and who it was.
const shown = [
  sentinel.none,
  sentinel.pii,
  sentinel.secret,
  source.title,
  target.title,
  first.name,
  first.login,
]

const path = (slug: string) => `/api/v1/reports/${slug}`
// The fixture admin and the author of the carriers: each has its own context
// and CSRF token, so that no page of a test loses its token to a write here.
let admin: APIRequestContext
let adminHeaders: Record<string, string>
let api: APIRequestContext
let headers: Record<string, string>
let connectionId: string | undefined
const created: string[] = []

type Link = { trigger_column: string } & Record<string, unknown>
// A carrier the way admin-acceptance.spec.ts publishes one: SQL and parameters,
// a preview that captures the columns, their settings, seal and publish, then
// the entry of the first reader in its ACL.
async function carry(carrier: Carrier, links: Link[]) {
  const made = await api.post('/api/v1/reports', {
    headers,
    data: {
      slug: carrier.slug,
      title: carrier.title,
      folder: 'S12',
      connection_id: connectionId,
    },
  })
  expect(made.status(), `carrier ${carrier.slug}: ${await made.text()}`).toBe(
    201,
  )
  created.push(carrier.slug)
  const draft = await (await api.get(`${path(carrier.slug)}/draft`)).json()
  const body: Record<string, unknown> = {
    version: draft.version,
    sql_text: carrier.sql,
    parameters: carrier.parameters,
    visualization: 'table',
    chart_config: null,
    budget: {},
    export_budget: {},
    export_allowed: carrier.exported,
    columns: [],
    links: [],
    sort_contract: null,
  }
  const saved = await api.put(`${path(carrier.slug)}/draft`, {
    headers,
    data: body,
  })
  expect(saved.status(), await saved.text()).toBe(200)
  const preview = await api.post(`${path(carrier.slug)}/preview`, {
    headers,
    data: { version: (await saved.json()).version, parameters: carrier.values },
  })
  expect(preview.status(), await preview.text()).toBe(200)
  expect(
    JSON.parse((await preview.text()).trim().split('\n').at(-1)!).error,
  ).toBeNull()
  const captured = await (await api.get(`${path(carrier.slug)}/draft`)).json()
  Object.assign(body, {
    version: captured.version,
    columns: captured.columns.map((column: { name: string }) => ({
      ...column,
      label: labels[column.name] ?? column.name,
      visible: true,
      sortable: !(column.name in sensitivity),
      is_key: column.name === carrier.key,
      is_link_trigger: links.some(
        (link) => link.trigger_column === column.name,
      ),
      sensitivity: sensitivity[column.name] ?? 'none',
    })),
    sort_contract: [
      {
        column: carrier.key,
        direction: 'asc',
        nulls: 'last',
        tie_breaker: true,
      },
    ],
    links,
  })
  const ready = await api.put(`${path(carrier.slug)}/draft`, {
    headers,
    data: body,
  })
  expect(ready.status(), await ready.text()).toBe(200)
  const sealed = await api.post(`${path(carrier.slug)}/seal`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { version: (await ready.json()).version },
  })
  expect(sealed.status(), await sealed.text()).toBe(201)
  const published = await api.post(`${path(carrier.slug)}/publish`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { revision_id: (await sealed.json()).revision_id },
  })
  expect(published.status(), await published.text()).toBe(200)
  const acl = await api.get(`${path(carrier.slug)}/acl`)
  expect(acl.status(), `ACL of ${carrier.slug}`).toBe(200)
  const entries = (await acl.json()).entries
  entries.push({
    role: null,
    user_id: first.id,
    can_view: true,
    can_view_pii: false,
    can_export: carrier.exported,
    can_edit: false,
    can_publish: false,
    can_manage_acl: false,
  })
  const granted = await api.put(`${path(carrier.slug)}/acl`, {
    headers,
    data: { entries },
  })
  expect(granted.status(), await granted.text()).toBe(200)
}

test.beforeAll(async ({ playwright, baseURL }) => {
  test.setTimeout(180_000)
  admin = await playwright.request.newContext({ baseURL })
  const signed = await admin.post('/api/v1/auth/login', {
    data: { login: 'acc_admin', password: fixturePassword },
  })
  expect(signed.status(), 'fixture admin login').toBe(200)
  adminHeaders = { 'X-CSRF-Token': (await signed.json()).csrf_token }
  for (const reader of [author, first, next]) {
    const made = await admin.post('/api/v1/admin/users', {
      headers: adminHeaders,
      data: {
        login: reader.login,
        display_name: reader.name,
        role: reader.role,
        temporary_password: password,
      },
    })
    expect(made.status(), `user ${reader.login}: ${await made.text()}`).toBe(
      201,
    )
    reader.id = (await made.json()).user_id
  }
  const northwind = (
    await (await admin.get('/api/v1/admin/connections?search=northwind')).json()
  ).items.find((item: { name: string }) => item.name === 'northwind')
  expect(northwind, 'northwind fixture connection').toBeDefined()
  const connection = await admin.post('/api/v1/admin/connections', {
    headers: adminHeaders,
    data: {
      name: `s12_disc_${run}`,
      host: northwind.host,
      port: northwind.port,
      dbname: northwind.dbname,
      username: northwind.username,
      secret_provider: 'env',
      secret: { env_var: 'SQLPLUS_TARGET_PASSWORD_E2E' },
    },
  })
  expect(connection.status(), await connection.text()).toBe(201)
  connectionId = (await connection.json()).connection_id
  const usable = await admin.put(
    `/api/v1/admin/connections/${connectionId}/acl`,
    {
      headers: adminHeaders,
      data: {
        entries: [
          { role: 'admin', user_id: null, can_use: true },
          { role: null, user_id: author.id, can_use: true },
        ],
      },
    },
  )
  expect(usable.status(), await usable.text()).toBe(200)

  api = await playwright.request.newContext({ baseURL })
  const auth = await api.post('/api/v1/auth/login', {
    data: { login: author.login, password },
  })
  expect(auth.status(), 'carrier author login').toBe(200)
  headers = { 'X-CSRF-Token': (await auth.json()).csrf_token }
  // The target first: a link is sealed only against a published target.
  await carry(target, [])
  const view = await (await api.get(path(target.slug))).json()
  await carry(source, [
    {
      trigger_column: 'category_id',
      target_report_id: view.report.report_id,
      target_param_contract_hash: view.revision.param_contract_hash,
      mapping: { category_id: 'category_id' },
      label: 'Товары категории',
      mode: 'navigate',
    },
  ])
})

// The catalog, the palette and the admin specs share this database: the
// carriers are retired, the users and the connection deactivated, also after
// a failed test.
test.afterAll(async () => {
  if (!admin) return
  test.setTimeout(120_000)
  const failures: unknown[] = []
  const attempt = async (step: () => Promise<void>) => {
    try {
      await step()
    } catch (error) {
      failures.push(error)
    }
  }
  // Sources before their targets.
  for (const slug of created.splice(0).reverse())
    await attempt(async () => {
      const view = await api.get(path(slug))
      expect(view.status(), `report ${slug}`).toBe(200)
      const revision = (await view.json()).report.published_revision_id
      if (!revision) return
      const retired = await api.post(`${path(slug)}/retire`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { revision_id: revision },
      })
      expect(retired.status(), `retire ${slug}: ${await retired.text()}`).toBe(
        200,
      )
    })
  if (connectionId)
    await attempt(async () => {
      const closed = await admin.patch(
        `/api/v1/admin/connections/${connectionId}`,
        { headers: adminHeaders, data: { is_active: false } },
      )
      expect(closed.status(), await closed.text()).toBe(200)
    })
  for (const reader of [author, first, next])
    if (reader.id)
      await attempt(async () => {
        const closed = await admin.patch(`/api/v1/admin/users/${reader.id}`, {
          headers: adminHeaders,
          data: { is_active: false },
        })
        expect(closed.status(), await closed.text()).toBe(200)
      })
  await api?.dispose()
  await admin.dispose()
  expect(failures, 'cleanup must leave no carrier and no user active').toEqual(
    [],
  )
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
const heading = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })

// An address as the app reads it: the state of a report is base64url JSON,
// and the login screen keeps the address it was sent from.
function address(href: string): string {
  const url = new URL(href)
  const parts = [decodeURIComponent(url.href)]
  for (const [key, value] of url.searchParams) {
    if (key === 'redirect') parts.push(address(new URL(value, url.origin).href))
    else if (/^[A-Za-z0-9_-]+$/.test(value))
      parts.push(Buffer.from(value, 'base64url').toString('utf8'))
  }
  return parts.join('\n')
}

// Everything of the tab a script or an assistive technology can read.
async function surface(page: Page) {
  const { hrefs, ...tab } = await page.evaluate(async () => ({
    dom: document.documentElement.outerHTML,
    fields: JSON.stringify(
      [...document.querySelectorAll('input, select, textarea')].map(
        (field) => (field as HTMLInputElement).value,
      ),
    ),
    hrefs: [...document.querySelectorAll('a[href]')].map(
      (anchor) => (anchor as HTMLAnchorElement).href,
    ),
    title: document.title,
    history: JSON.stringify(window.history.state),
    local: JSON.stringify({ ...window.localStorage }),
    session: JSON.stringify({ ...window.sessionStorage }),
    databases: JSON.stringify(
      (await window.indexedDB.databases()).map((item) => item.name),
    ),
    caches: JSON.stringify(
      'caches' in window ? await window.caches.keys() : [],
    ),
  }))
  const origin = new URL(page.url()).origin
  return {
    ...tab,
    links: hrefs
      .filter((href) => href.startsWith(`${origin}/`))
      .map((href) => address(href))
      .join('\n'),
    tree: await page.ariaSnapshot(),
    address: address(page.url()),
  }
}
type Surface = Awaited<ReturnType<typeof surface>>

// The app keeps nothing of a reader in the storage of the origin: the theme is
// all localStorage holds, sessionStorage, IndexedDB and Cache Storage stay
// empty.
function stored(seen: Surface, where: string) {
  expect(
    Object.keys(JSON.parse(seen.local)).filter(
      (key) => key !== 'sqlplus-theme',
    ),
    `${where}: localStorage`,
  ).toEqual([])
  expect(seen.session, `${where}: sessionStorage`).toBe('{}')
  expect(seen.databases, `${where}: IndexedDB`).toBe('[]')
  expect(seen.caches, `${where}: Cache Storage`).toBe('[]')
}
function absent(seen: Surface, values: string[], where: string) {
  for (const [part, text] of Object.entries(seen))
    for (const value of values)
      expect(text.includes(value), `${where}: ${part} has ${value}`).toBe(false)
}

// The first reader on a page of the carriers: the none column as it is, the
// pii and the secret ones as *** in the cells and in the accessibility tree,
// and their raw values nowhere in the tab.
async function masked(page: Page, where: string) {
  await expect(cell(page, 0, 'none_mark')).toHaveText(sentinel.none)
  await expect(cell(page, 0, 'pii_mark')).toHaveText('***')
  await expect(cell(page, 0, 'secret_mark')).toHaveText('***')
  const seen = await surface(page)
  expect(seen.tree, `${where}: accessibility tree`).toContain('***')
  expect(seen.tree.includes(sentinel.none), `${where}: none in the tree`).toBe(
    true,
  )
  stored(seen, where)
  absent(seen, raw, where)
}
// A screen after the first reader: nothing it was shown is left in the tab.
async function forgotten(page: Page, where: string) {
  const seen = await surface(page)
  stored(seen, where)
  absent(seen, shown, where)
}
// An answer of the API to the first reader carries no raw sensitive value.
async function quiet(response: Response, what: string) {
  expect(response.status(), what).toBe(200)
  const body = await streamText(response)
  for (const value of raw)
    expect(body.includes(value), `${what}: raw value`).toBe(false)
}

// The login form of the tab as it is: no reload, so that the next reader
// inherits whatever the page still holds.
async function signIn(page: Page, reader: Reader) {
  await page.getByLabel('Логин', { exact: true }).fill(reader.login)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
}
async function signOut(page: Page, reader: Reader, item: string) {
  await page.getByRole('button', { name: reader.name, exact: true }).click()
  await page.getByRole('menuitem', { name: item, exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: item, exact: true })
    .click()
  await expect(page).toHaveURL('/login')
  await expect(
    page.getByRole('button', { name: 'Войти', exact: true }),
  ).toBeVisible()
}
// The first reader signs in on its way to the categories: one page from here.
async function open(page: Page) {
  const ran = page.waitForResponse(`**${path(source.slug)}/run`)
  await page.goto(
    `/login?${new URLSearchParams({ redirect: `/r/${source.slug}` })}`,
  )
  await signIn(page, first)
  await expect(page).toHaveURL(`/r/${source.slug}`)
  await expect(heading(page, source.title)).toBeVisible()
  await quiet(await ran, 'run of the categories')
  await masked(page, 'view')
}
// The link of the first category, and the products it opens.
async function drill(page: Page) {
  const drilled = page.waitForResponse(`**${path(source.slug)}/drill`)
  await link(page, 0, 'category_id').click()
  await quiet(await drilled, 'drill to the products')
  await expect(page).toHaveURL(new RegExp(`/r/${target.slug}\\?`))
  await expect(heading(page, target.title)).toBeVisible()
  expect(state(page).path).toHaveLength(1)
  await masked(page, 'drill')
}
// The next reader reaches a page of the first one. The router has to ask the
// server under the new session: the refusal is the answer, and nothing of the
// carrier is run. A page kept by the tab would make no request for the report
// and would run it.
async function refused(page: Page, slug: string, go: () => Promise<unknown>) {
  const calls: string[] = []
  page.on('request', (request) => {
    if (/\/api\/v1\/reports\/[^/]+\/(run|drill|export)$/.test(request.url()))
      calls.push(request.url())
  })
  const asked = page.waitForResponse(
    (response) =>
      response.url().endsWith(path(slug)) &&
      response.request().method() === 'GET',
    { timeout: 15_000 },
  )
  await go()
  expect((await asked).status(), `${slug} for the next reader`).toBe(403)
  await expect(page).toHaveURL('/403')
  await expect(heading(page, 'Недостаточно прав')).toBeVisible()
  expect(calls, 'nothing of the carrier runs for the next reader').toEqual([])
  await forgotten(page, `${slug} for the next reader`)
}

test('SEC-S6-01, SEC-S6-02: view, export and drill show pii and secret as *** only, and after logout the next reader of the tab finds nothing of the first', async ({
  page,
}) => {
  test.setTimeout(150_000)
  await open(page)

  const exported = page.waitForResponse(`**${path(source.slug)}/export`)
  const downloaded = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Экспорт CSV', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Экспортировать', exact: true })
    .click()
  // The answer of the export is the file: its CSV is checked below.
  expect((await exported).status(), 'export of the categories').toBe(200)
  const download = await downloaded
  expect(await download.failure()).toBeNull()
  const csv = await readFile((await download.path())!, 'utf8')
  expect(csv).toContain(sentinel.none)
  expect(csv).toContain('***')
  for (const value of raw)
    expect(csv.includes(value), 'CSV: raw value').toBe(false)
  await expect(page.getByRole('status', { name: 'Экспорт CSV' })).toContainText(
    '8 строк',
  )
  // The link of the file leaves the page once it is clicked.
  await expect(page.locator('a[download]')).toHaveCount(0)
  await masked(page, 'export')

  await drill(page)

  await signOut(page, first, 'Выйти')
  await forgotten(page, 'login screen after logout')
  await signIn(page, next)
  await expect(page).toHaveURL('/')
  await expect(heading(page, 'Каталог отчётов')).toBeVisible()
  await forgotten(page, 'catalog of the next reader')
  // Back is the page of the categories the first reader opened.
  await refused(page, source.slug, () => page.goBack())
})

test('SEC-S6-02: a 401 on the drill target leaves the login screen and the next reader nothing of the first', async ({
  page,
}) => {
  test.setTimeout(120_000)
  await open(page)
  await drill(page)
  // The session ends on the server; the tab learns it from its next request.
  const csrf = (await (await page.request.get('/api/v1/auth/csrf')).json())
    .csrf_token as string
  expect(
    (
      await page.request.post('/api/v1/auth/logout', {
        headers: { 'X-CSRF-Token': csrf },
      })
    ).status(),
  ).toBe(204)
  await page.keyboard.press('Control+k')
  await expect(page).toHaveURL(/\/login\?redirect=/)
  await expect(
    page.getByRole('button', { name: 'Войти', exact: true }),
  ).toBeVisible()
  // The login screen keeps the address of the target (docs/SCREENS.md): its
  // state carries the none value of the link, and the server answers it for
  // whoever signs in next.
  expect(new URL(page.url()).searchParams.get('redirect')).toMatch(
    new RegExp(`^/r/${target.slug}\\?`),
  )
  await forgotten(page, 'login screen after a 401')
  await refused(page, target.slug, () => signIn(page, next))
})

test('SEC-S6-02: after logout-all, Forward to the drill target is answered by the server for the next reader', async ({
  page,
}) => {
  test.setTimeout(120_000)
  await open(page)
  await drill(page)
  await page.goBack()
  await expect(heading(page, source.title)).toBeVisible()
  await masked(page, 'Back to the categories')
  await signOut(page, first, 'Выйти на всех устройствах')
  await forgotten(page, 'login screen after logout-all')
  await signIn(page, next)
  await expect(page).toHaveURL('/')
  await expect(heading(page, 'Каталог отчётов')).toBeVisible()
  await forgotten(page, 'catalog of the next reader')
  await refused(page, target.slug, () => page.goForward())
})
