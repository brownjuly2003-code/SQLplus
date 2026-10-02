import { expect, test } from '@playwright/test'

test('report component loads alongside metadata before the first render', async ({
  page,
}) => {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
  let release!: () => void
  const held = new Promise<void>((resolve) => (release = resolve))
  let componentRequested = false
  page.on('request', (request) => {
    if (
      /\/assets\/report-(?!data-|chart-)[^/]+\.js$/.test(
        new URL(request.url()).pathname,
      )
    )
      componentRequested = true
  })
  await page.route('**/api/v1/reports/order_lines', async (route) => {
    await held
    await route.continue()
  })
  try {
    await page.goto('/r/order_lines', { waitUntil: 'domcontentloaded' })
    await expect.poll(() => componentRequested).toBe(true)
  } finally {
    release()
  }
  await expect(page.locator('[row-id="0"] [col-id="order_id"]')).toHaveText(
    /^\d+$/,
  )
})
