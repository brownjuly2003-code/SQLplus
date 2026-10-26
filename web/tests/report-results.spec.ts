import {
  expect,
  test,
  type Page,
  type Request,
  type Response,
} from '@playwright/test'
import { stringifySearch } from '../src/lib/report-state'
import { fixtureControl, observeSlot } from './report-controls'
import { scrollBottomUntil } from './grid-scroll'
import { keepStreamBodies, streamText } from './stream-body'

async function login(page: Page, role = 'viewer') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(`acc_${role}`)
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

async function outcome(response: Response) {
  const records = (await streamText(response))
    .trimEnd()
    .split('\n')
    .map((line) => JSON.parse(line))
  return {
    trace: records[0].trace_id as string,
    result: records.at(-1),
  }
}

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('S6b state: empty is complete_empty without an error', async ({
  page,
}) => {
  await login(page)
  const response = page.waitForResponse('**/order_lines/run')
  await page.goto(
    '/r/order_lines' + stringifySearch({ params: { order_id: 0 } }),
  )
  const run = await response
  expect(run.status()).toBe(200)
  const { trace, result } = await outcome(run)
  expect(result).toMatchObject({ completeness: 'complete_empty', error: null })
  await expect(page.locator('[data-message-key="run.empty"]')).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
  const status = await page.request.get('/api/v1/runs/' + trace)
  expect(status.status()).toBe(200)
  expect(await status.json()).toMatchObject({
    status: 'succeeded',
    completeness: 'complete_empty',
    error_class: null,
  })
})

test('S6b state: truncated marks the 500-row cap on the 100k target', async ({
  page,
}) => {
  await login(page)
  const records: Promise<Awaited<ReturnType<typeof outcome>>>[] = []
  page.on('response', (response) => {
    if (
      response.url().endsWith('/order_lines_100k/run') &&
      response.status() === 200
    )
      records.push(outcome(response))
  })
  await page.goto('/r/order_lines_100k')
  await expect(page.locator('[row-id="0"] [col-id="order_id"]')).not.toHaveText(
    '—',
  )
  for (const offset of [100, 200, 300, 400]) {
    const requested = page.waitForRequest(
      (request) =>
        request.url().endsWith('/order_lines_100k/run') &&
        request.postDataJSON().offset === offset,
    )
    await scrollBottomUntil(
      page,
      page.locator(`[row-id="${offset}"]`),
      requested,
    )
    await expect(
      page.locator(`[row-id="${offset}"] [col-id="order_id"]`),
    ).not.toHaveText('—')
  }
  await expect(
    page.locator('[data-message-key="run.truncated"]'),
  ).toContainText('достигнут лимит строк')
  const pages = await Promise.all(records)
  expect(pages).toHaveLength(5)
  expect(pages.at(-1)!.result).toMatchObject({
    completeness: 'truncated',
    truncation_reasons: ['row_cap'],
    error: null,
  })
  const status = await page.request.get('/api/v1/runs/' + pages.at(-1)!.trace)
  expect(status.status()).toBe(200)
  expect(await status.json()).toMatchObject({
    status: 'succeeded',
    completeness: 'truncated',
    row_count: 100,
  })
  await expect(page.getByRole('status')).toContainText('Загружено 500 строк')
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('S6b state: timeout is the execution timeout and clears data', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/slow_query')
  await expect(page.locator('[row-id="0"] [col-id="id"]')).toHaveText('1')
  await page.getByLabel('delay', { exact: true }).fill('0.5')
  const response = page.waitForResponse('**/slow_query/run')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  const run = await response
  expect([200, 504]).toContain(run.status())
  const { trace, result } = await outcome(run)
  expect(result.error ?? result).toMatchObject({ error_class: 'timeout' })
  await expect(page.getByRole('alert')).toHaveAttribute(
    'data-message-key',
    'run.timeout',
  )
  await expect(page.getByRole('grid')).toHaveCount(0)
  const status = await page.request.get('/api/v1/runs/' + trace)
  expect(await status.json()).toMatchObject({
    status: 'failed',
    error_class: 'timeout',
  })
})

test('S6b state: denied reflects revoked ACL after a successful control', async ({
  page,
  browser,
}) => {
  await login(page)
  const initial = page.waitForRequest('**/state_acl/run')
  await page.goto('/r/state_acl')
  await expect(page.locator('[row-id="0"] [col-id="id"]')).toHaveText('1')
  const csrf = (await initial).headers()['x-csrf-token']!
  const authorContext = await browser.newContext()
  const author = await authorContext.newPage()
  await login(author, 'author')
  const authorCsrf = (
    await (await author.request.get('/api/v1/auth/csrf')).json()
  ).csrf_token
  const acl = await (
    await author.request.get('/api/v1/reports/state_acl/acl')
  ).json()
  const viewer = await (await page.request.get('/api/v1/auth/me')).json()
  const entries = acl.entries.map((entry: { user_id: string }) =>
    entry.user_id === viewer.user_id ? { ...entry, can_view: false } : entry,
  )
  try {
    expect(
      (
        await author.request.put('/api/v1/reports/state_acl/acl', {
          headers: { 'X-CSRF-Token': authorCsrf },
          data: { entries },
        })
      ).status(),
    ).toBe(200)
    const denied = await page.request.post('/api/v1/reports/state_acl/run', {
      headers: { 'X-CSRF-Token': csrf },
      data: { parameters: {}, offset: 0, page_size: 100 },
    })
    expect(denied.status()).toBe(403)
    expect(await denied.json()).toMatchObject({ error_class: 'denied' })
    await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
    await expect(page.getByRole('alert')).toHaveAttribute(
      'data-message-key',
      'run.denied',
    )
    await expect(page.getByRole('grid')).toHaveCount(0)
  } finally {
    expect(
      (
        await author.request.put('/api/v1/reports/state_acl/acl', {
          headers: { 'X-CSRF-Token': authorCsrf },
          data: { entries: acl.entries },
        })
      ).status(),
    ).toBe(200)
    await authorContext.close()
  }
})

test('S6b state: invalid_parameter names the field and rejects its wire value', async ({
  page,
}) => {
  await login(page)
  const initial = page.waitForRequest('**/order_lines/run')
  await page.goto('/r/order_lines')
  await expect(page.locator('[row-id="0"] [col-id="order_id"]')).not.toHaveText(
    '—',
  )
  const csrf = (await initial).headers()['x-csrf-token']!
  const invalid = await page.request.post('/api/v1/reports/order_lines/run', {
    headers: { 'X-CSRF-Token': csrf },
    data: { parameters: { order_id: '1.5' }, offset: 0, page_size: 100 },
  })
  expect(invalid.status()).toBe(400)
  expect(await invalid.json()).toMatchObject({
    error_class: 'invalid_parameter',
    details: { name: 'order_id' },
  })
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/order_lines/run')) requests.push(request.url())
  })
  await page.getByLabel('order_id', { exact: true }).fill('1.5')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveAttribute(
    'data-message-key',
    'run.invalid_parameter',
  )
  await expect(page.getByRole('alert')).toContainText('order_id')
  expect(requests).toEqual([])
})

test('S6b state: schema drift fails the run and marks the catalog', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/state_drift')
  await expect(page.locator('[row-id="0"] [col-id="value"]')).toHaveText('1')
  await fixtureControl('drift')
  try {
    const response = page.waitForResponse('**/state_drift/run')
    await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
    const run = await response
    expect(run.status()).toBe(409)
    const { trace, result } = await outcome(run)
    expect(result).toMatchObject({ error_class: 'schema_drift' })
    await expect(page.getByRole('alert')).toHaveAttribute(
      'data-message-key',
      'run.schema_drift',
    )
    await expect(page.getByRole('grid')).toHaveCount(0)
    const status = await page.request.get('/api/v1/runs/' + trace)
    expect(await status.json()).toMatchObject({
      status: 'failed',
      error_class: 'schema_drift',
    })
    await page.goto('/?search=state_drift')
    const row = page.getByRole('row').filter({
      has: page.getByRole('link', { name: 'Изменение схемы', exact: true }),
    })
    await expect(
      row.locator('[data-message-key="catalog.schema_drift"]'),
    ).toHaveText('Схема источника изменилась.')
  } finally {
    await fixtureControl('restore')
  }
})

test('S6b state: queue_timeout differs from timeout while a target slot is occupied', async ({
  page,
}, testInfo) => {
  await login(page)
  let releaseRequest!: () => void
  const heldRequest = new Promise<void>((resolve) => {
    releaseRequest = resolve
  })
  let markRequestHeld!: (request: Request) => void
  const requestHeld = new Promise<Request>((resolve) => {
    markRequestHeld = resolve
  })
  const routePattern = '**/api/v1/reports/state_queue/run'
  await page.route(routePattern, async (route) => {
    markRequestHeld(route.request())
    await heldRequest
    await route.continue()
  })
  try {
    const response = page.waitForResponse('**/state_queue/run')
    await page.goto('/r/state_queue')
    const request = await requestHeld
    const csrf = request.headers()['x-csrf-token']!
    const observer = await observeSlot()
    const pending = page.request.post('/api/v1/reports/state_queue/run', {
      headers: { 'X-CSRF-Token': csrf },
      data: { parameters: { delay: '4' }, offset: 0, page_size: 100 },
    })
    try {
      const observed = await observer.occupied
      const age =
        Number(observed.sleep_elapsed_ms) +
        Date.now() -
        Number(observed.observed_at)
      expect(
        age,
        'Competing query must leave enough time for queue timeout',
      ).toBeLessThan(1500)
      releaseRequest()
      await testInfo.attach('queue-timing', {
        body: JSON.stringify({ ...observed, continued_age_ms: age }),
        contentType: 'application/json',
      })
      const run = await response
      expect(run.status()).toBe(503)
      const { trace, result } = await outcome(run)
      expect(result).toMatchObject({ error_class: 'queue_timeout' })
      await expect(page.getByRole('alert')).toHaveAttribute(
        'data-message-key',
        'run.queue_timeout',
      )
      await expect(page.getByRole('alert')).toContainText('Очередь занята')
      await expect(page.getByRole('grid')).toHaveCount(0)
      const status = await page.request.get('/api/v1/runs/' + trace)
      expect(await status.json()).toMatchObject({
        status: 'failed',
        error_class: 'queue_timeout',
      })
    } finally {
      releaseRequest()
      await observer.close()
      const first = await pending
      expect(first.status()).toBe(200)
      expect(await first.text()).toContain('"type":"row"')
      expect(await fixtureControl('idle')).toEqual({ active_runs: 0 })
    }
  } finally {
    releaseRequest()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})
