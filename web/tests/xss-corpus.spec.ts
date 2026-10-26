import { randomUUID } from 'node:crypto'
import {
  expect,
  test,
  type APIRequestContext,
  type Page,
} from '@playwright/test'
import { login } from './authoring-helpers'

// S12-WEB-01 part 3 — a hostile-string corpus driven through every SPA surface
// that prints author-, admin-, target- or API-controlled text. Nothing here
// touches the shared seed, api/, or the other specs: all data is created over
// the HTTP API from dedicated users and removed again in afterAll. The spec
// asserts the strings render as inert text under the production CSP and never
// become live DOM.
// beforeAll tests a real target and publishes two reports: like the other
// acceptance fixtures it needs more than the default 90 s on a busy runner.
test.describe.configure({ mode: 'serial', timeout: 180_000 })

const suffix = randomUUID().replaceAll('-', '').slice(0, 8)
const PASSWORD = 'SQLplus-browser-fixture-2026'

// Each payload carries a plain ASCII tail so getByText can find it, and each
// tries a different break-out: element + onerror handler, a script element, an
// SVG onload, an attribute break, a bare javascript: URL, a premature </script>
// and an RTL override. The handlers all call window.__xss(); if the markup ever
// executed, the counter would move off zero.
const tag = (name: string) => `XSS_${name}_${suffix}`
const corpus = {
  title: `"><img src=x onerror="window.__xss()">${tag('TITLE')}`,
  description: `<script>window.__xss()</script>${tag('DESC')}`,
  folder: `<svg onload="window.__xss()"></svg>${tag('FOLDER')}`,
  label: `<img src=x onerror="window.__xss()">${tag('LABEL')}`,
  axis: `<img src=x onerror="window.__xss()">${tag('AXIS')}`,
  cell: `<img src=x onerror="window.__xss()">${tag('CELL')}`,
  category: `<img src=x onerror="window.__xss()">${tag('CAT')}`,
  series: `<img src=x onerror="window.__xss()">${tag('SER')}`,
  choice: `</script><img src=x onerror="window.__xss()">${tag('CHOICE')}`,
  linkLabel: `<img src=x onerror="window.__xss()">${tag('LINK')}`,
  display: `<img src=x onerror="window.__xss()">${tag('NAME')}`,
  loginName: `<img src=x onerror="window.__xss()"> ${tag('LOGIN')}`,
  connection: `<img src=x onerror="window.__xss()">${tag('CONN')}`,
  extension: `<img src=x onerror="window.__xss()">${tag('EXT')}`,
  paramName: `‮${tag('PARAM')}`,
  detail: `<img src=x onerror="window.__xss()">${tag('DETAIL')}`,
}

const authorLogin = `xss_author_${suffix}`
const viewerLogin = corpus.loginName.slice(0, 120)
const dataSlug = `xss_data_${suffix}`
const targetSlug = `xss_target_${suffix}`
const sourceSlug = `xss_source_${suffix}`
const connectionName = corpus.connection.slice(0, 200)

let author: APIRequestContext
let admin: APIRequestContext
let authorHeaders: Record<string, string>
let adminHeaders: Record<string, string>
const created: string[] = []
let extensionId: string | null = null
let connectionId: string

async function csrf(context: APIRequestContext) {
  return {
    'X-CSRF-Token': (await (await context.get('/api/v1/auth/csrf')).json())
      .csrf_token as string,
  }
}

async function loginApi(context: APIRequestContext, loginName: string) {
  const response = await context.post('/api/v1/auth/login', {
    data: { login: loginName, password: PASSWORD },
  })
  expect(response.status(), await response.text()).toBe(200)
}

async function createUser(loginName: string, role: string, name: string) {
  const response = await admin.post('/api/v1/admin/users', {
    headers: adminHeaders,
    data: {
      login: loginName,
      display_name: name,
      role,
      temporary_password: PASSWORD,
    },
  })
  expect(response.status(), await response.text()).toBe(201)
  return (await response.json()).user_id as string
}

// A minimal create → draft → preview → draft → seal → publish → ACL run that
// gives the dedicated author a published revision with the chosen SQL, columns
// and parameters. The author owns the report, so no extra grant is needed.
async function publish(
  slug: string,
  title: string,
  sql: string,
  parameters: unknown[],
  columns: (captured: Record<string, unknown>) => Record<string, unknown>,
) {
  const path = `/api/v1/reports/${slug}`
  const made = await author.post('/api/v1/reports', {
    headers: authorHeaders,
    data: {
      slug,
      title,
      description: corpus.description,
      folder: corpus.folder,
      connection_id: connectionId,
    },
  })
  expect(made.status(), await made.text()).toBe(201)
  created.push(slug)
  const base = {
    sql_text: sql,
    visualization: 'table',
    chart_config: null,
    sort_contract: null,
    budget: {},
    export_budget: {},
    export_allowed: false,
    parameters,
    columns: [] as unknown[],
    links: [] as unknown[],
  }
  const draft = await (await author.get(`${path}/draft`)).json()
  const first = await author.put(`${path}/draft`, {
    headers: authorHeaders,
    data: { ...base, version: draft.version },
  })
  expect(first.status(), await first.text()).toBe(200)
  const preview = await author.post(`${path}/preview`, {
    headers: authorHeaders,
    data: {
      version: (await first.json()).version,
      parameters: Object.fromEntries(
        (parameters as { name: string; default_value: unknown }[]).map((p) => [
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
  const captured = await (await author.get(`${path}/draft`)).json()
  const ready = await author.put(`${path}/draft`, {
    headers: authorHeaders,
    data: { ...base, version: captured.version, ...columns(captured) },
  })
  expect(ready.status(), await ready.text()).toBe(200)
  const sealed = await author.post(`${path}/seal`, {
    headers: { ...authorHeaders, 'Idempotency-Key': randomUUID() },
    data: { version: (await ready.json()).version },
  })
  expect(sealed.status(), await sealed.text()).toBe(201)
  const revisionId = (await sealed.json()).revision_id
  const published = await author.post(`${path}/publish`, {
    headers: { ...authorHeaders, 'Idempotency-Key': randomUUID() },
    data: { revision_id: revisionId },
  })
  expect(published.status(), await published.text()).toBe(200)
  return revisionId as string
}

test.beforeAll(async ({ playwright, baseURL }) => {
  admin = await playwright.request.newContext({ baseURL })
  await loginApi(admin, 'acc_admin')
  adminHeaders = await csrf(admin)
  const authorId = await createUser(authorLogin, 'author', corpus.display)
  await createUser(viewerLogin, 'viewer', corpus.display)

  // The reports run on a connection of this spec with a hostile name, copied
  // from the reachable fixture target: the shared ACL of northwind stays as
  // the seed wrote it. The create runs a real target test.
  const source = await (
    await admin.get('/api/v1/admin/connections?search=northwind')
  ).json()
  const fixtureConnection = source.items.find(
    (item: { name: string }) => item.name === 'northwind',
  )
  const connectionCreate = await admin.post('/api/v1/admin/connections', {
    headers: adminHeaders,
    data: {
      name: connectionName,
      host: fixtureConnection.host,
      port: fixtureConnection.port,
      dbname: fixtureConnection.dbname,
      username: fixtureConnection.username,
      secret_provider: 'env',
      secret: { env_var: 'SQLPLUS_TARGET_PASSWORD_E2E' },
    },
  })
  expect(connectionCreate.status(), await connectionCreate.text()).toBe(201)
  connectionId = (await connectionCreate.json()).connection_id
  const granted = await admin.put(
    `/api/v1/admin/connections/${connectionId}/acl`,
    {
      headers: adminHeaders,
      data: { entries: [{ role: null, user_id: authorId, can_use: true }] },
    },
  )
  expect(granted.status(), await granted.text()).toBe(200)

  author = await playwright.request.newContext({ baseURL })
  await loginApi(author, authorLogin)
  authorHeaders = await csrf(author)

  // A published data report: a hostile column label, a hostile text cell and a
  // chart whose category, series and axis labels are hostile target values.
  await publish(
    dataSlug,
    corpus.title,
    'SELECT 1::integer AS id, ' +
      `'${corpus.cell.replaceAll("'", "''")}'::text AS payload, ` +
      `'${corpus.category.replaceAll("'", "''")}'::text AS bucket, ` +
      '10::numeric AS amount, ' +
      `'${corpus.series.replaceAll("'", "''")}'::text AS series`,
    [],
    (captured) => ({
      visualization: 'chart',
      chart_config: {
        type: 'bar',
        x: 'bucket',
        y: 'amount',
        series: 'series',
        stacked: false,
      },
      sort_contract: [
        { column: 'id', direction: 'asc', nulls: 'last', tie_breaker: true },
      ],
      columns: (captured.columns as Record<string, unknown>[]).map(
        (column) => ({
          ...column,
          label:
            column.name === 'payload'
              ? corpus.label
              : column.name === 'amount'
                ? corpus.axis
                : column.label,
          // A preview captures new columns unsortable; the sort contract
          // needs its column sortable.
          sortable: column.name === 'id',
          is_key: column.name === 'id',
        }),
      ),
    }),
  )

  // A published target for the self-contained link.
  await publish(
    targetSlug,
    `target ${suffix}`,
    'SELECT 1::integer AS id',
    [],
    (captured) => ({
      sort_contract: [
        { column: 'id', direction: 'asc', nulls: 'last', tie_breaker: true },
      ],
      columns: (captured.columns as Record<string, unknown>[]).map(
        (column) => ({
          ...column,
          sortable: true,
          is_key: true,
        }),
      ),
    }),
  )
  const target = await (
    await author.get(`/api/v1/reports/${targetSlug}`)
  ).json()

  // A source draft (never published) whose single link carries a hostile label.
  // The author reads it on the links tab, where the label prints as text.
  const sourcePath = `/api/v1/reports/${sourceSlug}`
  const madeSource = await author.post('/api/v1/reports', {
    headers: authorHeaders,
    data: {
      slug: sourceSlug,
      title: `source ${suffix}`,
      connection_id: connectionId,
    },
  })
  expect(madeSource.status(), await madeSource.text()).toBe(201)
  created.push(sourceSlug)
  const sourceDraft = await (await author.get(`${sourcePath}/draft`)).json()
  const sourceSaved = await author.put(`${sourcePath}/draft`, {
    headers: authorHeaders,
    data: {
      version: sourceDraft.version,
      sql_text: "SELECT 1::integer AS id, 'x'::text AS code",
      visualization: 'table',
      chart_config: null,
      sort_contract: null,
      budget: {},
      export_budget: {},
      export_allowed: false,
      parameters: [],
      columns: [],
      links: [],
    },
  })
  expect(sourceSaved.status(), await sourceSaved.text()).toBe(200)
  const sourcePreview = await author.post(`${sourcePath}/preview`, {
    headers: authorHeaders,
    data: { version: (await sourceSaved.json()).version, parameters: {} },
  })
  expect(sourcePreview.status(), await sourcePreview.text()).toBe(200)
  const sourceCaptured = await (await author.get(`${sourcePath}/draft`)).json()
  const linked = await author.put(`${sourcePath}/draft`, {
    headers: authorHeaders,
    data: {
      version: sourceCaptured.version,
      sql_text: "SELECT 1::integer AS id, 'x'::text AS code",
      visualization: 'table',
      chart_config: null,
      sort_contract: null,
      budget: {},
      export_budget: {},
      export_allowed: false,
      parameters: [],
      columns: (sourceCaptured.columns as Record<string, unknown>[]).map(
        (column) => ({
          ...column,
          is_link_trigger: column.name === 'code',
        }),
      ),
      links: [
        {
          trigger_column: 'code',
          target_report_id: target.report.report_id,
          target_param_contract_hash: target.revision.param_contract_hash,
          mapping: { id: 'id' },
          label: corpus.linkLabel,
          mode: 'navigate',
        },
      ],
    },
  })
  expect(linked.status(), await linked.text()).toBe(200)

  // An admin-owned extension with a hostile name.
  const extension = await admin.post('/api/v1/admin/extensions', {
    headers: adminHeaders,
    data: {
      kind: 'nl',
      name: corpus.extension,
      base_url: 'http://127.0.0.1:1',
      enabled: true,
    },
  })
  expect(extension.status(), await extension.text()).toBe(201)
  extensionId = (await extension.json()).extension_id
})

test.afterAll(async () => {
  if (admin && extensionId) {
    await admin.patch(`/api/v1/admin/extensions/${extensionId}`, {
      headers: adminHeaders,
      data: { enabled: false },
    })
    await admin.delete(`/api/v1/admin/extensions/${extensionId}`, {
      headers: adminHeaders,
    })
  }
  if (author)
    for (const slug of [...created].reverse()) {
      const report = (
        await (await author.get(`/api/v1/reports/${slug}`)).json()
      ).report
      if (report.published_revision_id)
        await author.post(`/api/v1/reports/${slug}/retire`, {
          headers: { ...authorHeaders, 'Idempotency-Key': randomUUID() },
          data: { revision_id: report.published_revision_id },
        })
    }
  // The row stays for the run, as in the other specs, but not active.
  if (admin && connectionId)
    await admin.patch(`/api/v1/admin/connections/${connectionId}`, {
      headers: adminHeaders,
      data: { is_active: false },
    })
  await author?.dispose()
  await admin?.dispose()
})

// Arms the counter and the CSP listener before the app boots. window.__xss is
// never called by trusted code, so it must stay at zero; any violatedDirective
// recorded here is a real block of inline script/handler under the production
// profile.
async function arm(page: Page) {
  await page.addInitScript(() => {
    const store = window as unknown as { __xssCount: number; __csp: string[] }
    store.__xssCount = 0
    store.__csp = []
    ;(window as unknown as { __xss: () => void }).__xss = () => {
      store.__xssCount += 1
    }
    document.addEventListener('securitypolicyviolation', (event) =>
      store.__csp.push(event.violatedDirective),
    )
  })
}

// After a surface has rendered, confirm the markup never ran, the CSP never
// fired, no element the payloads tried to inject exists anywhere in the
// document (app root and Radix portals alike), the document title is the static
// one, and the visible sentinel is present as plain text.
async function inert(page: Page, sentinel: string) {
  expect(
    await page.evaluate(
      () => (window as unknown as { __xssCount: number }).__xssCount,
    ),
  ).toBe(0)
  expect(
    await page.evaluate(() => (window as unknown as { __csp: string[] }).__csp),
  ).toEqual([])
  const injected = await page.evaluate(() => {
    const bad: string[] = []
    if (document.querySelector('img[src="x"]')) bad.push('img')
    if (document.querySelector('svg[onload]')) bad.push('svg')
    if (document.querySelector('a[href^="javascript:" i]')) bad.push('href')
    for (const element of Array.from(document.querySelectorAll('*')))
      for (const attribute of Array.from(element.attributes))
        if (/^on/i.test(attribute.name)) bad.push(`on:${attribute.name}`)
    return bad
  })
  expect(injected).toEqual([])
  // The document title is the static one from index.html; no screen writes it.
  const title = await page.title()
  expect(title).toContain('SQLplus')
  expect(title).not.toContain('XSS_')
  await expect(page.getByText(sentinel, { exact: false }).first()).toBeVisible()
  expect(await page.pageErrors()).toEqual([])
}

test('report metadata, grid header and data cell stay inert', async ({
  page,
}) => {
  await arm(page)
  await login(page, authorLogin)
  await page.goto(`/r/${dataSlug}`)
  await expect(
    page.getByRole('heading', { name: tag('TITLE'), exact: false }),
  ).toBeVisible()
  await expect(page.getByRole('grid', { name: 'Данные отчёта' })).toBeVisible()
  await expect(
    page.getByRole('columnheader', { name: tag('LABEL'), exact: false }),
  ).toBeVisible()
  await inert(page, tag('CELL'))
})

// ECharts paints category and series values onto a canvas, so the hostile
// target data in corpus.category/corpus.series never reaches the DOM; the inert
// scan still proves the chart render injected nothing. The DOM-rendered chart
// strings are the axis heading and the image aria-label, both taken from the
// column label, so a hostile y-column label exercises that surface.
test('report chart axis label and heading stay inert', async ({ page }) => {
  await arm(page)
  await login(page, authorLogin)
  await page.goto(`/r/${dataSlug}`)
  await page.getByRole('button', { name: 'График', exact: true }).click()
  await expect(
    page.getByRole('img', { name: tag('AXIS'), exact: false }),
  ).toBeVisible()
  await inert(page, tag('AXIS'))
})

test('authoring header and link label stay inert', async ({ page }) => {
  await arm(page)
  await login(page, authorLogin)
  await page.goto(`/authoring/${sourceSlug}`)
  await page.getByRole('tab', { name: 'Связи', exact: false }).click()
  await expect(
    page.getByText(tag('LINK'), { exact: false }).first(),
  ).toBeVisible()
  await inert(page, tag('LINK'))
})

test('command palette entries stay inert', async ({ page }) => {
  await arm(page)
  await login(page, authorLogin)
  await page.keyboard.press('Control+k')
  await page.getByRole('combobox', { name: 'Поиск отчётов' }).fill(tag('TITLE'))
  await expect(
    page.getByRole('option', { name: tag('TITLE'), exact: false }),
  ).toBeVisible()
  await inert(page, tag('TITLE'))
})

test('the signed-in display name stays inert in the user menu', async ({
  page,
}) => {
  await arm(page)
  await login(page, authorLogin)
  await page.getByRole('button', { name: corpus.display, exact: false }).click()
  await inert(page, tag('NAME'))
})

test('admin user list display name and login stay inert', async ({ page }) => {
  await arm(page)
  await login(page, 'acc_admin')
  await page.goto('/admin/users')
  await page.getByLabel('Поиск пользователей').fill(tag('LOGIN'))
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(
    page.getByText(tag('LOGIN'), { exact: false }).first(),
  ).toBeVisible()
  await inert(page, tag('LOGIN'))
})

test('admin extension name stays inert', async ({ page }) => {
  await arm(page)
  await login(page, 'acc_admin')
  await page.goto('/admin/extensions')
  await expect(
    page.getByText(tag('EXT'), { exact: false }).first(),
  ).toBeVisible()
  await inert(page, tag('EXT'))
})

test('admin connection name stays inert', async ({ page }) => {
  await arm(page)
  await login(page, 'acc_admin')
  await page.goto('/admin/connections')
  await page.getByLabel('Поиск подключений').fill(tag('CONN'))
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(
    page.getByText(tag('CONN'), { exact: false }).first(),
  ).toBeVisible()
  await inert(page, tag('CONN'))
})

// A hostile details.name echoed by the API reaches the error banner through
// messages.ts; the message field, which the SPA must ignore, also carries a
// payload. A synthetic envelope keeps the surface deterministic without a run.
test('an invalid_parameter error banner keeps details.name inert', async ({
  page,
}) => {
  await arm(page)
  await login(page, 'acc_author')
  await page.route('**/reports/state_acl/run', (route) =>
    route.fulfill({
      status: 400,
      contentType: 'application/json',
      headers: { 'X-SQLplus-Trace-Id': randomUUID() },
      body: JSON.stringify({
        error_class: 'invalid_parameter',
        message: corpus.detail,
        details: { message_key: 'run.invalid_parameter', name: corpus.detail },
        trace_id: randomUUID(),
      }),
    }),
  )
  await page.goto('/r/state_acl')
  await expect(
    page.getByText(tag('DETAIL'), { exact: false }).first(),
  ).toBeVisible()
  await inert(page, tag('DETAIL'))
})

// details.message_key picks a message only by an own key of the table: a key of
// Object.prototype printed its function source or "[object Object]".
test('a prototype key in details.message_key is no message', async ({
  page,
}) => {
  await arm(page)
  await login(page, 'acc_author')
  let key = ''
  await page.route('**/reports/state_acl/run', (route) =>
    route.fulfill({
      status: 400,
      contentType: 'application/json',
      headers: { 'X-SQLplus-Trace-Id': randomUUID() },
      body: JSON.stringify({
        error_class: 'invalid_request',
        message: corpus.detail,
        details: { message_key: key },
        trace_id: randomUUID(),
      }),
    }),
  )
  for (key of ['constructor', '__proto__', 'toString']) {
    await page.goto('/r/state_acl')
    await inert(page, 'Не удалось выполнить действие')
    await expect(page.getByText('native code')).toHaveCount(0)
    await expect(page.getByText('[object Object]')).toHaveCount(0)
  }
})
