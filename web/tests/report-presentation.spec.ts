import { expect, test, type Page } from '@playwright/test'
import { screenshotPath } from './screenshots'
import { keepStreamBodies, streamText } from './stream-body'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})

test('S6b chart: keyboard toggle uses current rows and keeps the table accessible', async ({
  page,
}) => {
  await login(page)
  const response = page.waitForResponse('**/sales_by_month_category/run')
  await page.goto('/r/sales_by_month_category')
  const rows = (await streamText(await response))
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line))
    .filter((line) => line.type === 'row')
  await expect(page.locator('[row-id="0"] [col-id="month"]')).toHaveText(
    rows[0].values[0],
  )
  const formatted = new Intl.NumberFormat('ru-RU', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(rows[0].values[4])
  await expect(page.locator('[row-id="0"] [col-id="sales_amount"]')).toHaveText(
    formatted,
  )
  const runs: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/sales_by_month_category/run'))
      runs.push(request.url())
  })
  const toggle = page.getByRole('button', { name: 'График', exact: true })
  await toggle.focus()
  await page.keyboard.press('Enter')
  const chart = page.getByRole('region', { name: 'График отчёта' })
  await expect(chart).toBeVisible()
  await expect(chart.locator('canvas')).toBeVisible()
  await expect(chart).toContainText('100 загруженных строк')
  await expect(chart).toContainText('Показана часть выборки')
  await expect(page.getByRole('grid', { name: 'Данные отчёта' })).toBeVisible()
  await expect(toggle).toBeFocused()
  expect(runs).toEqual([])
  await page.getByRole('button', { name: 'Таблица', exact: true }).click()
  await expect(chart).toHaveCount(0)
  expect(await page.pageErrors()).toEqual([])
})

test('S6b presentation: six canonical fixtures expose sealed chart and format metadata', async ({
  page,
}) => {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
  for (const suffix of ['', '_100k']) {
    for (const slug of [
      'sales_by_month_category',
      'orders_by_month_category',
      'order_lines',
    ]) {
      const response = await page.request.get(
        `/api/v1/reports/${slug}${suffix}`,
      )
      expect(response.status()).toBe(200)
      const { revision } = await response.json()
      expect(revision.visualization).toBe('table')
      if (slug === 'sales_by_month_category') {
        expect(revision.chart_config).toEqual({
          type: 'bar',
          x: 'month',
          y: 'sales_amount',
          series: 'category_name',
          stacked: false,
        })
        expect(
          revision.columns.find(
            (column: { name: string }) => column.name === 'month',
          ).format,
        ).toEqual({ kind: 'date' })
        expect(
          revision.columns.find(
            (column: { name: string }) => column.name === 'sales_amount',
          ).format,
        ).toEqual({ kind: 'number', decimals: 2 })
      } else {
        expect(revision.chart_config).toBeNull()
      }
    }
  }
  expect(await page.pageErrors()).toEqual([])
})

test('S6b chart: default line chart handles gaps, duplicates and unsafe numeric values', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/chart_values')
  const chart = page.getByRole('region', { name: 'График отчёта' })
  await expect(chart.locator('canvas')).toBeVisible()
  await expect(chart).toContainText('2 загруженных строк')
  await expect(page.locator('[row-id="0"] [col-id="large"]')).toHaveText(
    '9\u00a0223\u00a0372\u00a0036\u00a0854\u00a0775\u00a0807',
  )
  await expect(page.locator('[row-id="0"] [col-id="ratio"]')).toHaveText(
    '12,35\u00a0%',
  )
  await page.getByLabel('gap', { exact: true }).selectOption('true')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(page.locator('[row-id="1"] [col-id="amount"]')).toHaveText('—')
  await expect(chart.locator('canvas')).toBeVisible()
  await page.getByLabel('duplicate', { exact: true }).selectOption('true')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(chart).toContainText('повторяются пары')
  await expect(chart.locator('canvas')).toHaveCount(0)
  await expect(page.getByRole('grid')).toBeVisible()
  await page.getByLabel('duplicate', { exact: true }).selectOption('false')
  await page.getByLabel('gap', { exact: true }).selectOption('false')
  await page.getByLabel('amount', { exact: true }).fill('9007199254740993')
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(chart).toContainText('точного диапазона')
  await expect(chart.locator('canvas')).toHaveCount(0)
  await expect(page.locator('[row-id="0"] [col-id="amount"]')).toHaveText(
    '9\u00a0007\u00a0199\u00a0254\u00a0740\u00a0993,00',
  )
  expect(await page.pageErrors()).toEqual([])
})

test('S6b chart: metadata and wire text never become HTML', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/chart_values')
  await expect(
    page.getByRole('region', { name: 'График отчёта' }).locator('canvas'),
  ).toBeVisible()
  const unexpected: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/chart-untrusted'))
      unexpected.push(request.url())
  })
  const text = '<img src="/chart-untrusted" onerror="alert(1)">'
  await page.getByLabel('series_name', { exact: true }).fill(text)
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  await expect(page.locator('[row-id="0"] [col-id="series"]')).toHaveText(text)
  await expect(
    page.getByRole('region', { name: 'График отчёта' }).locator('canvas'),
  ).toBeVisible()
  await expect(page.locator('img[src="/chart-untrusted"]')).toHaveCount(0)
  expect(unexpected).toEqual([])
  expect(await page.pageErrors()).toEqual([])
})

for (const scene of ['light', 'dark', 'mobile'] as const) {
  test('S6b chart accessibility: ' + scene, async ({ page }, info) => {
    const csp: string[] = []
    page.on('console', (message) => {
      if (message.text().includes('Content Security Policy'))
        csp.push(message.text().slice(-500))
    })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    if (scene === 'mobile')
      await page.setViewportSize({ width: 390, height: 844 })
    await login(page)
    await page
      .getByLabel('Тема', { exact: true })
      .selectOption(scene === 'mobile' ? 'dark' : scene)
    await page.goto('/r/sales_by_month_category')
    await expect(page.locator('[row-id="0"] [col-id="month"]')).not.toHaveText(
      '—',
    )
    const toggle = page.getByRole('button', { name: 'График', exact: true })
    await toggle.focus()
    await page.keyboard.press('Enter')
    await expect(
      page.getByRole('region', { name: 'График отчёта' }).locator('canvas'),
    ).toBeVisible()
    await expect(
      page.getByRole('grid', { name: 'Данные отчёта' }),
    ).toBeVisible()
    await expect(toggle).toBeFocused()
    await page.keyboard.press('Tab')
    expect(
      await page.evaluate(() =>
        document.activeElement?.closest('.report-chart'),
      ),
    ).toBeNull()
    await page.locator('[row-id="0"] [col-id="month"]').focus()
    await page.keyboard.press('ArrowRight')
    await expect(page.locator('.ag-cell-focus')).toHaveAttribute(
      'col-id',
      'category_id',
    )
    const audit = await new AxeBuilder({ page })
      .withTags([
        'wcag2a',
        'wcag2aa',
        'wcag21a',
        'wcag21aa',
        'wcag22a',
        'wcag22aa',
      ])
      .analyze()
    const auditPath = info.outputPath('axe-chart-' + scene + '.json')
    await writeFile(auditPath, JSON.stringify(audit, null, 2), 'utf8')
    await info.attach('axe-chart-' + scene, {
      path: auditPath,
      contentType: 'application/json',
    })
    expect(audit.violations).toEqual([])
    expect(audit.incomplete).toEqual([])
    expect(csp).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.evaluate(() => document.fonts.ready)
    await toggle.focus()
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({
      path: screenshotPath(`s6b-report-${scene}.png`),
      fullPage: true,
    })
    expect(await page.pageErrors()).toEqual([])
  })
}
import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
