import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page, type Request } from '@playwright/test'
import { screenshotPath } from './screenshots'
import { scrollBottomUntil, scrollTopUntil } from './grid-scroll'
import { keepStreamBodies, streamText } from './stream-body'
import {
  reportSearch,
  parseSearch,
  stringifySearch,
} from '../src/lib/report-state'

async function login(page: Page, role = 'viewer') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(`acc_${role}`)
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

function captureRuns(page: Page, slug: string) {
  const records: Promise<{
    offset: number
    rows: { index: number; values: unknown[] }[]
    trailer: { completeness: string; truncation_reasons: string[] }
  }>[] = []
  page.on('response', (response) => {
    if (!response.url().endsWith(`/${slug}/run`) || response.status() !== 200)
      return
    records.push(
      (async () => {
        const lines = (await streamText(response))
          .trimEnd()
          .split('\n')
          .map((line) => JSON.parse(line))
        return {
          offset: response.request().postDataJSON().offset,
          rows: lines.filter((line) => line.type === 'row'),
          trailer: lines.at(-1),
        }
      })(),
    )
  })
  return records
}

async function scrollBottom(page: Page) {
  await page
    .locator('.ag-body-vertical-scroll-viewport')
    .evaluate((element) => {
      element.scrollTop = element.scrollHeight
    })
}

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('S6a URL: new tab, Back and reload preserve params, nulls, path and viewport', async ({
  page,
  context,
}) => {
  await login(page)
  const state = {
    params: { from_date: '1997-01-01', to_date: '1998-01-01' },
    sort: [
      {
        column: 'sales_amount',
        direction: 'desc' as const,
        nulls: 'first' as const,
      },
    ],
    path: [
      { slug: 'order_lines', params: { order_id: null }, sort: [], offset: 0 },
    ],
  }
  await page.goto(`/r/sales_by_month_category${stringifySearch(state)}`)
  await expect(page.locator('[row-id="0"] [col-id="month"]')).not.toHaveText(
    '—',
  )
  await expect(
    page.getByRole('columnheader', { name: 'Сумма продаж' }),
  ).toHaveAttribute('aria-sort', 'descending')
  await scrollTopUntil(page, 32 * 34, async () => {
    expect(Number(new URL(page.url()).searchParams.get('offset'))).toBe(32)
  })
  const saved = page.url()
  const firstKey = await page
    .locator('[row-id="32"] [col-id="month"]')
    .textContent()
  expect(reportSearch(parseSearch(new URL(saved).search))).toEqual({
    ...state,
    offset: 32,
  })
  const tab = await context.newPage()
  const response = tab.waitForResponse('**/sales_by_month_category/run')
  await tab.goto(saved)
  expect((await response).request().postDataJSON()).toMatchObject({
    parameters: state.params,
    sort: state.sort,
    offset: 32,
  })
  await expect(tab.locator('[row-id="32"] [col-id="month"]')).toHaveText(
    firstKey!,
  )
  await expect(tab.getByLabel('from_date', { exact: true })).toHaveValue(
    '1997-01-01',
  )
  await tab.evaluate(() => {
    document.documentElement.dataset.spaMarker = 'survived'
  })
  await tab.getByLabel('from_date', { exact: true }).fill('1997-07-01')
  await tab.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(tab).not.toHaveURL(saved)
  expect(
    await tab.evaluate(() => document.documentElement.dataset.spaMarker),
  ).toBe('survived')
  await tab.goBack()
  await expect(tab).toHaveURL(saved)
  await expect(tab.locator('[row-id="32"] [col-id="month"]')).toHaveText(
    firstKey!,
  )
  await tab.reload()
  await expect(tab.locator('[row-id="32"] [col-id="month"]')).toHaveText(
    firstKey!,
  )
  expect(tab.url()).toBe(saved)
  expect(await tab.pageErrors()).toEqual([])
  await tab.close()
})

test('S6a URL: malformed and metadata-invalid state never executes', async ({
  page,
}) => {
  await login(page)
  const runs: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/run')) runs.push(request.url())
  })
  const invalid = [
    '?params=!',
    '?unknown=1',
    '?offset=500',
    '?offset=01',
    '?params=e30&params=e30',
    stringifySearch({ params: { missing: 'raw-sensitive-sentinel' } }),
    stringifySearch({ params: { from_date: '2026-02-30' } }),
    stringifySearch({
      sort: [{ column: 'missing', direction: 'asc', nulls: 'last' }],
    }),
  ]
  for (const query of invalid) {
    await page.goto(`/r/sales_by_month_category${query}`)
    await expect(
      page.locator('[data-message-key="route.invalid_search"]'),
    ).toBeVisible()
    await expect(page.getByRole('grid')).toHaveCount(0)
  }
  expect(runs).toEqual([])
})

test('S6a grid: byte pages fill blocks without gaps and row cap is terminal', async ({
  page,
}) => {
  await login(page)
  const records = captureRuns(page, 'byte_lines')
  await page.goto('/r/byte_lines')
  await expect(
    page.locator('[row-id="0"] [col-id="product_name"]'),
  ).not.toHaveText('—')
  await expect(
    page.locator('[data-message-key="run.truncated"]'),
  ).toContainText('прокрутке')
  await scrollBottomUntil(page, page.locator('[row-id="100"]'))
  await expect(
    page.locator('[data-message-key="run.truncated"]'),
  ).toContainText('строк')
  await scrollBottomUntil(page, page.locator('[row-id="149"]'))
  await expect(page.locator('[row-id="149"] [col-id="order_id"]')).toBeVisible()
  const pages = await Promise.all(records)
  expect(pages.length).toBeGreaterThan(2)
  expect(pages.flatMap((page) => page.rows.map((row) => row.index))).toEqual(
    Array.from({ length: 150 }, (_, index) => index),
  )
  expect(
    pages.some((page) => page.trailer.truncation_reasons.includes('byte_cap')),
  ).toBe(true)
  expect(pages.at(-1)!.trailer.truncation_reasons).toContain('row_cap')
  expect(pages.every((page) => page.offset < 150)).toBe(true)
})

test('S6a grid: 101285-row target stops at 500 without exposing a total', async ({
  page,
}) => {
  await login(page)
  const records = captureRuns(page, 'order_lines_100k')
  await page.goto('/r/order_lines_100k')
  await expect(
    page.locator('[row-id="0"] [col-id="product_name"]'),
  ).not.toHaveText('—')
  await expect(page.getByRole('status')).toContainText('Итог ещё неизвестен')
  for (const offset of [100, 200, 300, 400]) {
    const block = (request: Request) =>
      request.url().endsWith('/order_lines_100k/run') &&
      request.postDataJSON().offset === offset
    const requested = page.waitForRequest(block)
    const response = page.waitForResponse((response) =>
      block(response.request()),
    )
    await scrollBottomUntil(
      page,
      page.locator(`[row-id="${offset}"]`),
      requested,
    )
    await response
    await expect(
      page.locator(`[row-id="${offset}"] [col-id="order_id"]`),
    ).not.toHaveText('—')
  }
  await expect(page.locator('[data-message-key="run.truncated"]')).toBeVisible()
  await scrollBottomUntil(page, page.locator('[row-id="499"]'))
  await expect(page.locator('[row-id="499"] [col-id="order_id"]')).toBeVisible()
  const pages = await Promise.all(records)
  expect(pages.map((page) => page.offset)).toEqual([0, 100, 200, 300, 400])
  expect(pages.flatMap((page) => page.rows).length).toBe(500)
  expect(pages.at(-1)!.trailer.truncation_reasons).toEqual(['row_cap'])
  await expect(page.getByRole('status')).toContainText('Загружено 500 строк')
  await expect(page.getByRole('main')).not.toContainText('101285')
})

test('S6a grid: cell-only truncation terminates and marks the cell', async ({
  page,
}) => {
  await login(page)
  const records = captureRuns(page, 'cell_only')
  await page.goto('/r/cell_only')
  await expect(
    page.locator('[data-message-key="run.truncated"]'),
  ).toContainText('ячейки')
  await expect(page.locator('.report-cell-truncated')).toHaveAttribute(
    'title',
    'Значение обрезано',
  )
  await scrollBottom(page)
  const pages = await Promise.all(records)
  expect(pages).toHaveLength(1)
  expect(pages[0]!.trailer.truncation_reasons).toEqual(['cell_cap'])
})

test('S6a sort: superseded fetch aborts and the new request starts at zero', async ({
  page,
}) => {
  await login(page)
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  let observed!: () => void
  const intercepted = new Promise<void>((resolve) => {
    observed = resolve
  })
  let first = true
  await page.route('**/order_lines_100k/run', async (route) => {
    if (first) {
      first = false
      observed()
      await held
    }
    try {
      await route.continue()
    } catch {
      /* The page cancelled the old fetch. */
    }
  })
  const aborted = page.waitForEvent(
    'requestfailed',
    (request) =>
      request.url().endsWith('/order_lines_100k/run') &&
      request.postDataJSON().sort === undefined,
  )
  await page.goto('/r/order_lines_100k')
  await intercepted
  const sorted = page.waitForResponse(
    (response) =>
      response.url().endsWith('/order_lines_100k/run') &&
      response
        .request()
        .postDataJSON()
        .sort?.some(
          (item: { column: string }) => item.column === 'line_amount',
        ),
  )
  await page.getByRole('columnheader', { name: 'Сумма', exact: true }).click()
  expect((await sorted).request().postDataJSON().offset).toBe(0)
  expect((await aborted).failure()?.errorText).toMatch(/abort|cancel/i)
  release()
  await expect(
    page.locator('[row-id="0"] [col-id="line_amount"]'),
  ).not.toHaveText('—')
  await expect(
    page.getByRole('columnheader', { name: 'Сумма', exact: true }),
  ).toHaveAttribute('aria-sort', 'ascending')
})

test('S6a metadata: three reports share one screen and viewer PII is masked', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/order_lines')
  await expect(page.getByLabel('order_id', { exact: true })).toBeVisible()
  await expect(
    page.locator('[row-id="0"] [col-id="product_name"]'),
  ).not.toHaveText('—')
  const response = page.waitForResponse('**/orders_by_month_category/run')
  await page.goto('/r/orders_by_month_category')
  await expect(page.getByLabel('category_id', { exact: true })).toHaveValue('1')
  await expect(page.locator('[row-id="0"] [col-id="ship_name"]')).toHaveText(
    '***',
  )
  const lines = (await streamText(await response))
    .trimEnd()
    .split('\n')
    .map((line) => JSON.parse(line))
  const index = lines[0].columns.findIndex(
    (column: { name: string }) => column.name === 'ship_name',
  )
  expect(lines[0].columns[index].masked).toBe(true)
  expect(
    lines
      .filter((line) => line.type === 'row')
      .every((line) => line.values[index] === '***'),
  ).toBe(true)
  await expect(
    page.getByRole('columnheader', { name: 'Грузополучатель' }),
  ).not.toHaveClass(/ag-header-cell-sortable/)
})

test('S6a states: empty, invalid parameter and real timeout remain distinct', async ({
  page,
}) => {
  await login(page)
  const initialRun = page.waitForRequest('**/order_lines/run')
  await page.goto('/r/order_lines')
  await expect(page.locator('[row-id="0"] [col-id="order_id"]')).not.toHaveText(
    '—',
  )
  await page.getByLabel('order_id', { exact: true }).fill('0')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(page.locator('[data-message-key="run.empty"]')).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/run')) requests.push(request.url())
  })
  await page.getByLabel('order_id', { exact: true }).fill('1.5')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveAttribute(
    'data-message-key',
    'run.invalid_parameter',
  )
  await expect(page.getByRole('alert')).toContainText('order_id')
  expect(requests).toEqual([])
  const invalid = await page.request.post('/api/v1/reports/order_lines/run', {
    data: { parameters: { order_id: '1.5' }, offset: 0, page_size: 100 },
    headers: { 'X-CSRF-Token': (await initialRun).headers()['x-csrf-token']! },
  })
  expect(invalid.status()).toBe(400)
  expect(await invalid.json()).toMatchObject({
    error_class: 'invalid_parameter',
    details: { name: 'order_id' },
  })
  await page.goto('/r/slow_query')
  await expect(page.locator('[row-id="0"] [col-id="id"]')).toHaveText('1')
  await page.getByLabel('delay', { exact: true }).fill('0.5')
  const response = page.waitForResponse('**/slow_query/run')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  const result = await response
  expect([200, 504]).toContain(result.status())
  expect(await streamText(result)).toContain('"error_class":"timeout"')
  await expect(page.getByRole('alert')).toHaveAttribute(
    'data-message-key',
    'run.timeout',
  )
  await expect(page.getByRole('grid')).toHaveCount(0)
})

test('S6a parameters: Unicode, enum, boolean and precise numbers survive submit and reload', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/parameter_types')
  await expect(page.locator('[row-id="0"] [col-id="id"]')).toHaveText('1')
  await page.getByLabel('text', { exact: true }).fill('Продажи 🍁')
  await page.getByLabel('enabled', { exact: true }).selectOption('false')
  await page.getByLabel('amount', { exact: true }).fill('')
  await page
    .getByLabel('choice', { exact: true })
    .selectOption(JSON.stringify('東京'))
  const response = page.waitForResponse('**/parameter_types/run')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  expect((await response).request().postDataJSON().parameters).toEqual({
    text: 'Продажи 🍁',
    enabled: false,
    amount: null,
    choice: '東京',
  })
  await expect(page.locator('[row-id="0"] [col-id="text_value"]')).toHaveText(
    'Продажи 🍁',
  )
  await page.reload()
  await expect(page.getByLabel('large', { exact: true })).toHaveValue(
    '9223372036854775807',
  )
  await expect(page.getByLabel('choice', { exact: true })).toHaveValue(
    JSON.stringify('東京'),
  )
  await expect(page.getByLabel('amount', { exact: true })).toHaveValue('')
  await expect(page.getByLabel('enabled', { exact: true })).toHaveValue('false')
})

test('S6a permissions: revocation clears rows; ACL and CSRF failures have separate controls', async ({
  page,
  browser,
}) => {
  await login(page)
  const initialRun = page.waitForRequest('**/order_lines/run')
  await page.goto('/r/order_lines')
  await expect(page.locator('[row-id="0"] [col-id="order_id"]')).not.toHaveText(
    '—',
  )
  const authorContext = await browser.newContext()
  const author = await authorContext.newPage()
  await login(author, 'author')
  const csrf = (await (await author.request.get('/api/v1/auth/csrf')).json())
    .csrf_token
  const acl = await (
    await author.request.get('/api/v1/reports/order_lines/acl')
  ).json()
  const viewer = await (await page.request.get('/api/v1/auth/me')).json()
  const entries = acl.entries.map(
    (entry: { user_id: string; can_view: boolean }) =>
      entry.user_id === viewer.user_id ? { ...entry, can_view: false } : entry,
  )
  const options = { headers: { 'X-CSRF-Token': csrf }, data: { entries } }
  expect(
    (
      await author.request.put('/api/v1/reports/order_lines/acl', options)
    ).status(),
  ).toBe(200)
  const viewerCsrf = (await initialRun).headers()['x-csrf-token']!
  const body = { parameters: { order_id: 10248 }, offset: 0, page_size: 100 }
  try {
    const denied = await page.request.post('/api/v1/reports/order_lines/run', {
      data: body,
      headers: { 'X-CSRF-Token': viewerCsrf },
    })
    expect(denied.status()).toBe(403)
    expect((await denied.json()).error_class).toBe('denied')
    const csrfFailure = await page.request.post(
      '/api/v1/reports/order_lines/run',
      { data: body },
    )
    expect(csrfFailure.status()).toBe(403)
    expect((await csrfFailure.json()).error_class).toBe('csrf')
    await page.getByRole('columnheader', { name: 'Заказ', exact: true }).click()
    await expect(page.getByRole('alert')).toHaveAttribute(
      'data-message-key',
      'run.denied',
    )
    await expect(page.getByRole('grid')).toHaveCount(0)
    await page.reload()
    await expect(page).toHaveURL('/403')
    await expect(page.getByRole('grid')).toHaveCount(0)
  } finally {
    expect(
      (
        await author.request.put('/api/v1/reports/order_lines/acl', {
          headers: { 'X-CSRF-Token': csrf },
          data: { entries: acl.entries },
        })
      ).status(),
    ).toBe(200)
    await authorContext.close()
  }
  const control = await page.request.post('/api/v1/reports/order_lines/run', {
    data: body,
    headers: { 'X-CSRF-Token': viewerCsrf },
  })
  expect(control.status()).toBe(200)
  expect(await control.text()).toContain('"type":"row"')
})

test('S6a permissions: direct draft run is denied and the same request succeeds after publication', async ({
  page,
  browser,
}) => {
  const session = page.waitForResponse('**/api/v1/auth/login')
  await login(page)
  const viewerCsrf = (await (await session).json()).csrf_token
  const body = { parameters: {}, offset: 0, page_size: 100 }
  const options = { data: body, headers: { 'X-CSRF-Token': viewerCsrf } }
  const denied = await page.request.post(
    '/api/v1/reports/draft_control/run',
    options,
  )
  expect(denied.status()).toBe(403)
  expect((await denied.json()).error_class).toBe('denied')
  await page.goto('/r/draft_control')
  await expect(page).toHaveURL('/403')
  const author = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  let published = false
  let revisionId = ''
  try {
    const loginResult = await author.request.post('/api/v1/auth/login', {
      data: { login: 'acc_author', password: 'SQLplus-browser-fixture-2026' },
    })
    expect(loginResult.status()).toBe(200)
    const csrf = (await loginResult.json()).csrf_token
    const history = await author.request.get(
      '/api/v1/reports/draft_control/history',
    )
    expect(history.status()).toBe(200)
    revisionId = (await history.json()).items[0].revision.revision_id
    const publishResult = await author.request.post(
      '/api/v1/reports/draft_control/publish',
      {
        data: { revision_id: revisionId },
        headers: {
          'X-CSRF-Token': csrf,
          'Idempotency-Key': 's6a-draft-control-publish',
        },
      },
    )
    expect(publishResult.status()).toBe(200)
    published = true
    const control = await page.request.post(
      '/api/v1/reports/draft_control/run',
      options,
    )
    expect(control.status()).toBe(200)
    const records = (await control.text())
      .trimEnd()
      .split('\n')
      .map((line) => JSON.parse(line))
    expect(records.filter((record) => record.type === 'row')).toHaveLength(1)
    expect(records.at(-1)).toMatchObject({
      completeness: 'complete',
      error: null,
    })
    await page.goto('/r/draft_control')
    await expect(page.locator('[row-id="0"] [col-id="id"]')).toHaveText('1')
  } finally {
    if (published) {
      const csrf = (
        await (await author.request.get('/api/v1/auth/csrf')).json()
      ).csrf_token
      const retired = await author.request.post(
        '/api/v1/reports/draft_control/retire',
        {
          data: { revision_id: revisionId },
          headers: {
            'X-CSRF-Token': csrf,
            'Idempotency-Key': 's6a-draft-control-retire',
          },
        },
      )
      expect(retired.status()).toBe(200)
    }
    await author.close()
  }
})

for (const theme of ['light', 'dark', 'mobile'] as const) {
  test(`S6a accessibility: keyboard, ${theme} layout and CSP`, async ({
    page,
  }, info) => {
    const violations: string[] = []
    page.on('console', (message) => {
      if (message.text().includes('Content Security Policy'))
        violations.push(message.text().slice(-500))
    })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    if (theme === 'mobile')
      await page.setViewportSize({ width: 390, height: 844 })
    await login(page)
    await page
      .getByLabel('Тема', { exact: true })
      .selectOption(theme === 'mobile' ? 'dark' : theme)
    await page.goto('/r/sales_by_month_category')
    await expect(page.locator('[row-id="0"] [col-id="month"]')).not.toHaveText(
      '—',
    )
    await page.getByLabel('from_date', { exact: true }).focus()
    const focused: string[] = []
    for (let index = 0; index < 12; index++) {
      focused.push(
        await page.evaluate(
          () =>
            document.activeElement?.getAttribute('name') ??
            document.activeElement?.textContent ??
            '',
        ),
      )
      await page.keyboard.press('Tab')
    }
    expect(focused).toContain('from_date')
    expect(focused).toContain('to_date')
    expect(focused.some((value) => value.includes('Выполнить'))).toBe(true)
    await page.locator('[row-id="0"] [col-id="month"]').focus()
    await page.keyboard.press('ArrowRight')
    await expect(page.locator('.ag-cell-focus')).toHaveAttribute(
      'col-id',
      'category_id',
    )
    await page.keyboard.press('ArrowDown')
    await expect(page.locator('[row-id="1"] .ag-cell-focus')).toBeVisible()
    const result = await new AxeBuilder({ page })
      .withTags([
        'wcag2a',
        'wcag2aa',
        'wcag21a',
        'wcag21aa',
        'wcag22a',
        'wcag22aa',
      ])
      .analyze()
    const audit = info.outputPath(`axe-report-${theme}.json`)
    await writeFile(audit, JSON.stringify(result, null, 2), 'utf8')
    await info.attach(`axe-report-${theme}`, {
      path: audit,
      contentType: 'application/json',
    })
    expect(result.violations).toEqual([])
    expect(result.incomplete).toEqual([])
    expect(violations).toEqual([])
    await page.evaluate(() => document.fonts.ready)
    const gridTheme = await page
      .locator('.ag-root-wrapper')
      .evaluate((root) => {
        const style = getComputedStyle(root)
        return {
          font: style.fontFamily,
          iconFont: getComputedStyle(root.querySelector('.ag-icon')!)
            .fontFamily,
          background: style.getPropertyValue('--ag-background-color'),
          card: style.getPropertyValue('--card'),
          fonts: Array.from(document.fonts).map((font) => ({
            family: font.family,
            status: font.status,
          })),
        }
      })
    const themeAudit = info.outputPath('grid-theme.json')
    await writeFile(themeAudit, JSON.stringify(gridTheme, null, 2), 'utf8')
    await info.attach('grid-theme', {
      path: themeAudit,
      contentType: 'application/json',
    })
    expect(gridTheme.iconFont).toBe('SQLplusGridIcons')
    expect(gridTheme.font).toContain('Golos Text Variable')
    expect(gridTheme.background).toBe(gridTheme.card)
    expect(gridTheme.fonts).toEqual(
      expect.arrayContaining([
        { family: 'SQLplusGridIcons', status: 'loaded' },
      ]),
    )
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({
      path: screenshotPath(`s6a-report-${theme}.png`),
      fullPage: true,
    })
  })
}
