import { randomUUID } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { expect, test, type APIRequestContext } from '@playwright/test'
import { login } from './authoring-helpers'
import { stringifySearch } from '../src/lib/report-state'
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { screenshotPath } from './screenshots'

const slug = `order_lines_s9_${randomUUID().replaceAll('-', '').slice(0, 8)}`
const path = `/api/v1/reports/${slug}`
let session: APIRequestContext
let headers: Record<string, string>
let originalAcl: Record<string, unknown>[]
const draftFields = [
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

test.beforeAll(async ({ playwright, baseURL }) => {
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
  const source = await (
    await session.get('/api/v1/reports/order_lines/draft')
  ).json()
  expect(
    (
      await session.post('/api/v1/reports', {
        headers,
        data: {
          slug,
          title: 'Строки заказа · CSV',
          folder: 'S9',
          connection_id: source.connection_id,
        },
      })
    ).status(),
  ).toBe(201)
  const draft = await (await session.get(`${path}/draft`)).json()
  const body = Object.fromEntries(draftFields.map((key) => [key, source[key]]))
  Object.assign(body, {
    version: draft.version,
    export_allowed: true,
    sort_contract: null,
    columns: [],
    links: [],
  })
  const saved = await session.put(`${path}/draft`, { headers, data: body })
  expect(saved.status(), await saved.text()).toBe(200)
  const preview = await session.post(`${path}/preview`, {
    headers,
    data: {
      version: (await saved.json()).version,
      parameters: { order_id: 10248 },
    },
  })
  expect(preview.status()).toBe(200)
  const captured = await (await session.get(`${path}/draft`)).json()
  Object.assign(body, {
    version: captured.version,
    columns: source.columns,
    sort_contract: source.sort_contract,
  })
  const ready = await session.put(`${path}/draft`, { headers, data: body })
  expect(ready.status()).toBe(200)
  const sealed = await session.post(`${path}/seal`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { version: (await ready.json()).version },
  })
  expect(sealed.status()).toBe(201)
  const published = await session.post(`${path}/publish`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { revision_id: (await sealed.json()).revision_id },
  })
  expect(published.status()).toBe(200)
  originalAcl = (await (await session.get(`${path}/acl`)).json()).entries
})

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
  if (originalAcl)
    expect(
      (
        await session.put(`${path}/acl`, {
          headers,
          data: { entries: originalAcl },
        })
      ).status(),
    ).toBe(200)
})

async function open(page: Page, params = { order_id: 10248 }) {
  await login(page)
  await page.goto(`/r/${slug}${stringifySearch({ params })}`)
  await expect(
    page.getByRole('button', { name: 'Экспорт CSV', exact: true }),
  ).toBeVisible()
}

async function confirm(page: Page) {
  await page.getByRole('button', { name: 'Экспорт CSV', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Экспортировать', exact: true })
    .click()
}

function gate() {
  let release!: () => void
  const promise = new Promise<void>((resolve) => {
    release = resolve
  })
  return { promise, release }
}

test.afterAll(async () => {
  if (!session) return
  const view = await session.get(path)
  if (view.ok()) {
    const revision = (await view.json()).report.published_revision_id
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
  await session.dispose()
})

test('S9b: confirm CSV export and download only after terminal success', async ({
  page,
}) => {
  await login(page)
  await page.goto(
    `/r/${slug}${stringifySearch({ params: { order_id: 10248 } })}`,
  )
  await expect(page.locator('[row-id="0"] [col-id="order_id"]')).toHaveText(
    '10248',
  )
  await expect(
    page.getByRole('button', { name: 'Экспорт CSV', exact: true }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Экспорт CSV', exact: true }).click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toContainText('применёнными параметрами')
  const exported = page.waitForResponse(`**/reports/${slug}/export`)
  const downloaded = page.waitForEvent('download')
  await dialog
    .getByRole('button', { name: 'Экспортировать', exact: true })
    .click()
  const response = await exported
  expect(response.status()).toBe(200)
  expect(response.request().postDataJSON()).toEqual({
    parameters: { order_id: 10248 },
    sort: [],
    bom: false,
  })
  const download = await downloaded
  expect(await download.failure()).toBeNull()
  const csv = await readFile((await download.path())!, 'utf8')
  expect(csv.split('\r\n').filter(Boolean)).toHaveLength(4)
  await expect(page.getByRole('status', { name: 'Экспорт CSV' })).toContainText(
    '3 строк',
  )
  const trace = response.headers()['x-sqlplus-trace-id']
  const status = await (await page.request.get(`/api/v1/runs/${trace}`)).json()
  expect(status).toMatchObject({
    kind: 'export',
    status: 'succeeded',
    completeness: 'complete',
    row_count: 3,
  })
  expect(await page.pageErrors()).toEqual([])
})

test('S9b: EOF is not success; running status waits and applied parameters stay unchanged', async ({
  page,
}) => {
  await open(page)
  const downloads: string[] = []
  page.on('download', (download) =>
    downloads.push(download.suggestedFilename()),
  )
  const waiting = gate()
  let reads = 0
  await page.route('**/api/v1/runs/*', async (route) => {
    const response = await route.fetch()
    const status = await response.json()
    reads++
    if (reads === 1)
      await route.fulfill({
        response,
        json: {
          ...status,
          status: 'running',
          completeness: null,
          finished_at: null,
        },
      })
    else {
      await waiting.promise
      await route.fulfill({ response })
    }
  })
  try {
    await page.getByLabel('order_id', { exact: true }).fill('10249')
    const exported = page.waitForResponse(`**/reports/${slug}/export`)
    await confirm(page)
    expect((await exported).request().postDataJSON().parameters).toEqual({
      order_id: 10248,
    })
    await expect.poll(() => reads).toBe(2)
    expect(downloads).toEqual([])
    await expect(
      page.getByRole('status', { name: 'Экспорт CSV' }),
    ).toContainText('Проверка результата')
    await expect(
      page.getByRole('button', { name: 'Экспорт CSV', exact: true }),
    ).toBeDisabled()
    const downloaded = page.waitForEvent('download')
    waiting.release()
    await downloaded
    expect(downloads).toHaveLength(1)
  } finally {
    waiting.release()
    await page.unrouteAll({ behavior: 'wait' })
  }
})

for (const outcome of ['failed', 'cancelled', 'aborted'] as const) {
  test(`S9b: ${outcome} terminal status discards CSV`, async ({ page }) => {
    await open(page)
    const downloads: string[] = []
    page.on('download', (download) =>
      downloads.push(download.suggestedFilename()),
    )
    await page.route('**/api/v1/runs/*', async (route) => {
      const response = await route.fetch()
      await route.fulfill({
        response,
        json: {
          ...(await response.json()),
          status: outcome,
          completeness: null,
          error_class: outcome === 'failed' ? 'driver' : outcome,
        },
      })
    })
    await confirm(page)
    await expect(page.locator('.report-export')).toContainText(
      'Файл не сохранён',
    )
    await expect(
      page.locator('.report-export').getByRole('alert'),
    ).toBeVisible()
    expect(downloads).toEqual([])
    await expect(
      page.getByRole('button', { name: 'Экспорт CSV', exact: true }),
    ).toBeEnabled()
  })
}

for (const invalid of [
  'revision',
  'bytes',
  'trace',
  'stream',
  'status',
] as const) {
  test(`S9b: invalid ${invalid} refuses the file`, async ({ page }) => {
    await open(page)
    const downloads: string[] = []
    page.on('download', (download) =>
      downloads.push(download.suggestedFilename()),
    )
    if (invalid === 'trace' || invalid === 'stream') {
      await page.route(`**/reports/${slug}/export`, async (route) => {
        if (invalid === 'stream') return route.abort('connectionreset')
        const response = await route.fetch()
        const headers = response.headers()
        delete headers['x-sqlplus-trace-id']
        await route.fulfill({ response, headers })
      })
    } else {
      await page.route('**/api/v1/runs/*', async (route) => {
        if (invalid === 'status') return route.abort('connectionreset')
        const response = await route.fetch()
        const status = await response.json()
        await route.fulfill({
          response,
          json: {
            ...status,
            ...(invalid === 'revision'
              ? { revision_id: '9999999' }
              : { byte_count: status.byte_count + 1 }),
          },
        })
      })
    }
    await confirm(page)
    await expect(page.locator('.report-export')).toContainText(
      'Файл не сохранён',
    )
    expect(downloads).toEqual([])
  })
}

test('S9b: explicit cancellation and leaving the report discard a pending export', async ({
  page,
}) => {
  await open(page)
  const downloads: string[] = []
  page.on('download', (download) =>
    downloads.push(download.suggestedFilename()),
  )
  let reads = 0
  await page.route('**/api/v1/runs/*', async (route) => {
    const response = await route.fetch()
    reads++
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        status: 'running',
        completeness: null,
        finished_at: null,
      },
    })
  })
  for (const leave of [false, true]) {
    const before = reads
    await confirm(page)
    await expect.poll(() => reads).toBeGreaterThan(before)
    if (leave)
      await page
        .getByRole('link', { name: 'Каталог', exact: true })
        .last()
        .click()
    else {
      await page
        .getByRole('button', { name: 'Отменить экспорт', exact: true })
        .click()
      await expect(
        page.getByRole('status', { name: 'Экспорт CSV' }),
      ).toContainText('Экспорт отменён')
    }
    expect(downloads).toEqual([])
  }
  await page.unrouteAll({ behavior: 'wait' })
  await expect(page).toHaveURL('/')
})

test('S9b: viewer has no export button and the server refuses the same body', async ({
  page,
}) => {
  const principals = await (
    await session.get(`${path}/acl/principals?search=acc_viewer&limit=100`)
  ).json()
  const viewer = principals.items.find(
    (item: { login: string }) => item.login === 'acc_viewer',
  )
  expect(viewer).toBeTruthy()
  expect(
    (
      await session.put(`${path}/acl`, {
        headers,
        data: {
          entries: [
            ...originalAcl,
            {
              role: null,
              user_id: viewer.user_id,
              can_view: true,
              can_view_pii: false,
              can_export: false,
              can_edit: false,
              can_publish: false,
              can_manage_acl: false,
            },
          ],
        },
      })
    ).status(),
  ).toBe(200)
  await login(page, 'acc_viewer')
  const viewed = page.waitForResponse(`**/reports/${slug}/run`)
  await page.goto(
    `/r/${slug}${stringifySearch({ params: { order_id: 10248 } })}`,
  )
  await expect(
    page.getByRole('heading', { name: 'Строки заказа · CSV', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Экспорт CSV', exact: true }),
  ).toHaveCount(0)
  const token = (await viewed).request().headers()['x-csrf-token']!
  expect(token).toBeTruthy()
  const refused = await page.request.post(`${path}/export`, {
    headers: { 'X-CSRF-Token': token },
    data: { parameters: { order_id: 10248 }, sort: [], bom: false },
  })
  expect(refused.status()).toBe(403)
  expect((await refused.json()).error_class).toBe('denied')
  // The author's right alone is insufficient when the published revision disallows export.
  expect(
    (
      await page.request.post('/api/v1/auth/logout', {
        headers: { 'X-CSRF-Token': token },
      })
    ).status(),
  ).toBe(204)
  await login(page)
  await page.goto('/r/order_lines')
  await expect(
    page.getByRole('heading', { name: 'Строки заказа', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Экспорт CSV', exact: true }),
  ).toHaveCount(0)
})

test('S9b: empty CSV, BOM, keyboard confirmation, both themes and narrow screen', async ({
  page,
}, info) => {
  await open(page, { order_id: -1 })
  const button = page.getByRole('button', { name: 'Экспорт CSV', exact: true })
  await button.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('alertdialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(button).toBeFocused()
  await page.keyboard.press('Enter')
  await page.getByLabel('Добавить BOM для Excel').check()
  const downloaded = page.waitForEvent('download')
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Экспортировать', exact: true })
    .click()
  const bytes = await readFile((await (await downloaded).path())!)
  expect([...bytes.subarray(0, 3)]).toEqual([239, 187, 191])
  await expect(page.getByRole('status', { name: 'Экспорт CSV' })).toContainText(
    'Нет данных',
  )
  for (const [theme, width, mode] of [
    ['Светлая', 1440, 'light'],
    ['Тёмная', 390, 'dark'],
  ] as const) {
    await page.setViewportSize({ width, height: 900 })
    await page
      .getByRole('combobox', { name: 'Тема' })
      .selectOption({ label: theme })
    // The theme lands in an effect and starts colour transitions
    // (`transition-all` on buttons); axe must read the settled colours.
    await expect(page.locator('html')).toHaveClass(mode)
    await page.evaluate(async () => {
      await Promise.all(
        document
          .getAnimations()
          .filter(
            (animation) =>
              animation.effect?.getTiming().iterations !== Infinity,
          )
          .map((animation) => animation.finished.catch(() => {})),
      )
    })
    await page.locator('.ag-header-cell').first().scrollIntoViewIfNeeded()
    await expect(page.locator('.ag-overlay-no-rows-center')).toBeVisible()
    const audit = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    const auditPath = info.outputPath(`axe-export-${width}.json`)
    await writeFile(auditPath, JSON.stringify(audit, null, 2), 'utf8')
    await info.attach(`axe-export-${width}`, {
      path: auditPath,
      contentType: 'application/json',
    })
    expect(audit.violations).toEqual([])
    expect(audit.incomplete).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.locator('.ag-header-cell').first().scrollIntoViewIfNeeded()
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({
      path: screenshotPath(`s9b-export-${width}.png`),
      fullPage: true,
    })
  }
})
