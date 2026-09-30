import { expect, test, type Page } from '@playwright/test'

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('S6a: canonical report renders metadata parameters and real rows', async ({
  page,
}) => {
  await login(page)
  await page.goto('/r/sales_by_month_category')
  await expect(page.getByLabel('from_date', { exact: true })).toHaveValue(
    '1996-07-01',
  )
  await expect(page.getByLabel('to_date', { exact: true })).toHaveValue(
    '1998-06-01',
  )
  await expect(page.getByRole('grid', { name: 'Данные отчёта' })).toBeVisible()
  await expect(
    page
      .getByRole('gridcell')
      .filter({ hasText: /^Beverages$/ })
      .first(),
  ).toBeVisible()
  await page.getByLabel('from_date', { exact: true }).fill('1997-07-01')
  await page.getByLabel('to_date', { exact: true }).fill('1997-08-01')
  const runs: Record<string, unknown>[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/sales_by_month_category/run'))
      runs.push(request.postDataJSON())
  })
  const response = page.waitForResponse(
    '**/api/v1/reports/sales_by_month_category/run',
  )
  await page.getByRole('button', { name: 'Выполнить', exact: true }).click()
  expect((await response).status()).toBe(200)
  await expect(
    page
      .getByRole('gridcell')
      .filter({ hasText: /^1997-07-01$/ })
      .first(),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Выполнить', exact: true }),
  ).toBeFocused()
  expect(runs.length).toBeGreaterThan(0)
  expect(
    runs.every(
      (run) =>
        JSON.stringify(run.parameters) ===
        JSON.stringify({ from_date: '1997-07-01', to_date: '1997-08-01' }),
    ),
  ).toBe(true)
})
