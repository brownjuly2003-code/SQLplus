import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, role = 'viewer') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(`acc_${role}`)
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('S5b: catalog exposes only published ACL rows and opens reports with Enter', async ({
  page,
}) => {
  await login(page)
  const table = page.getByRole('table', { name: 'Доступные отчёты' })
  await expect(table.getByRole('row')).toHaveCount(21)
  await expect(table.getByText('Закрытый черновик')).toHaveCount(0)
  await expect(table.getByText('Снятый отчёт', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Новый отчёт' })).toHaveCount(0)
  const report = table.getByRole('link', {
    name: 'Продажи по месяцам и категориям',
    exact: true,
  })
  await report.focus()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/r/sales_by_month_category')
})

test('S5b: folder index includes later pages and filters survive cold reload', async ({
  page,
}) => {
  await login(page)
  await page.getByRole('button', { name: 'Январь', exact: true }).click()
  await expect(
    page.getByRole('table').getByRole('link', { name: 'План на январь' }),
  ).toBeVisible()
  expect(new URL(page.url()).searchParams.get('folder')).toBe('Январь')
  await page.reload()
  await expect(
    page.getByRole('table').getByRole('link', { name: 'План на январь' }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Без папки', exact: true }).click()
  await expect(
    page.getByRole('table').getByRole('link', { name: 'Обзор без папки' }),
  ).toBeVisible()
})

test('S5b: debounced search uses title, slug and description and resets pagination', async ({
  page,
}) => {
  await login(page)
  await page.getByRole('button', { name: 'Показать ещё' }).click()
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(41)
  expect(new URL(page.url()).searchParams.has('cursor')).toBe(true)
  const search = page.getByRole('textbox', { name: 'Поиск в каталоге' })
  for (const query of ['sales_by_month_category', 'Описание: Продажи']) {
    await search.fill(query)
    await expect(page.getByRole('table').getByRole('row')).toHaveCount(
      query === 'sales_by_month_category' ? 3 : 2,
    )
    await expect(
      page
        .getByRole('table')
        .getByRole('link', { name: 'Продажи по месяцам и категориям' }),
    ).toBeVisible()
    expect(new URL(page.url()).searchParams.get('search')).toBe(query)
    expect(new URL(page.url()).searchParams.has('cursor')).toBe(false)
  }
  await page.reload()
  await expect(search).toHaveValue('Описание: Продажи')
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2)
})

test('S5b: cursor reload keeps visible rows when loading later pages', async ({
  page,
}) => {
  await login(page)
  const table = page.getByRole('table', { name: 'Доступные отчёты' })
  await expect(table.getByRole('row')).toHaveCount(21)
  await page.getByRole('button', { name: 'Показать ещё' }).click()
  await expect(table.getByRole('row')).toHaveCount(41)
  await page.reload()
  await expect(table.getByRole('row')).toHaveCount(21)
  const visibleReports = await table.getByRole('link').allTextContents()
  await page.getByRole('button', { name: 'Показать ещё' }).click()
  await expect(table.getByRole('row')).toHaveCount(41)
  const reports = await table.getByRole('link').allTextContents()
  expect(reports).toEqual(expect.arrayContaining(visibleReports))
  expect(new Set(reports).size).toBe(40)
  await page.getByRole('button', { name: 'Показать ещё' }).click()
  await expect(table.getByRole('row')).toHaveCount(61)
  await page.goBack()
  await expect(table.getByRole('row')).toHaveCount(41)
})

test('S5b: author sees draft and retired status; filters and Back restore results', async ({
  page,
}) => {
  await login(page, 'author')
  await expect(page.getByRole('link', { name: 'Новый отчёт' })).toBeVisible()
  const status = page.getByLabel('Статус', { exact: true })
  await status.selectOption('draft')
  await page.getByRole('button', { name: 'Продажи', exact: true }).click()
  await expect(
    page.getByRole('table').getByRole('link', { name: 'Закрытый черновик' }),
  ).toBeVisible()
  expect(new URL(page.url()).searchParams.get('status')).toBe('draft')
  expect(new URL(page.url()).searchParams.get('folder')).toBe('Продажи')
  await expect(
    page
      .getByRole('table')
      .getByRole('row')
      .filter({
        has: page.getByRole('link', { name: 'Закрытый черновик', exact: true }),
      })
      .getByText('Черновик', { exact: true }),
  ).toBeVisible()
  await status.selectOption('retired')
  await expect(
    page.getByRole('table').getByRole('link', { name: 'Снятый отчёт' }),
  ).toBeVisible()
  await page.goBack()
  await expect(status).toHaveValue('draft')
  expect(new URL(page.url()).searchParams.get('folder')).toBe('Продажи')
  await expect(
    page.getByRole('table').getByRole('link', { name: 'Закрытый черновик' }),
  ).toBeVisible()
})

test('S5b: empty catalog and no matches have distinct messages', async ({
  page,
}) => {
  await login(page, 'reset_empty')
  await expect(page.locator('[data-message-key="catalog.empty"]')).toHaveText(
    'Доступных отчётов нет.',
  )
  await page
    .getByRole('textbox', { name: 'Поиск в каталоге' })
    .fill('нет такого отчёта')
  await expect(
    page.locator('[data-message-key="catalog.no_matches"]'),
  ).toHaveText('По вашему запросу ничего не найдено.')
  await page.getByRole('button', { name: 'Сбросить фильтры' }).click()
  await expect(page).toHaveURL('/')
  await expect(page.locator('[data-message-key="catalog.empty"]')).toBeVisible()
})

test('S5b: invalid cursor is an accessible error with retry and filter reset', async ({
  page,
}) => {
  await login(page)
  await page.goto('/?cursor=invalid')
  await expect(page.getByRole('alert')).toContainText(
    'Запрос содержит неверные данные.',
  )
  await expect(page.getByRole('alert')).toBeFocused()
  const response = page.waitForResponse(
    (response) =>
      new URL(response.url()).searchParams.get('cursor') === 'invalid',
  )
  await page.getByRole('button', { name: 'Повторить' }).click()
  expect((await response).status()).toBe(400)
  await page.getByRole('button', { name: 'Сбросить фильтры' }).click()
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(21)
})

test('S5b: mobile folders and schema drift remain readable without page overflow', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await page
    .getByLabel('Папка', { exact: true })
    .selectOption({ label: 'Операции' })
  await expect(
    page.getByRole('table').getByRole('link', { name: 'Заказы в работе' }),
  ).toBeVisible()
  await expect(
    page.locator('[data-message-key="catalog.schema_drift"]'),
  ).toHaveText('Схема источника изменилась.')
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  )
  expect(overflow).toBe(false)
})
