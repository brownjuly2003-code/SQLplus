import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

for (const theme of ['light', 'dark']) {
  test('Report row hover contrast: ' + theme, async ({ page }, info) => {
    await page.goto('/login')
    await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
    await page
      .getByLabel('Пароль', { exact: true })
      .fill('SQLplus-browser-fixture-2026')
    await page.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(page).toHaveURL('/')
    await page.getByLabel('Тема', { exact: true }).selectOption(theme)
    await page.goto('/r/sales_by_month_category')
    const cell = page.locator('[row-id="0"] [col-id="month"]')
    await expect(cell).not.toHaveText('—')
    await cell.hover()
    await expect(page.locator('[row-id="0"]')).toHaveClass(/ag-row-hover/)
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
    await info.attach('axe-hover-' + theme, {
      body: JSON.stringify(audit, null, 2),
      contentType: 'application/json',
    })
    expect(audit.violations).toEqual([])
    expect(audit.incomplete).toEqual([])
  })
}
