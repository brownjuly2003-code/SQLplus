import { expect, test } from '@playwright/test'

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
