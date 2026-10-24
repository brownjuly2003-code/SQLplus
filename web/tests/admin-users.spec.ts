import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { login } from './authoring-helpers'
import { screenshotPath } from './screenshots'

const password = 'S10-temporary-password-2026'

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

async function open(page: Page) {
  await login(page, 'acc_admin')
  await page
    .getByRole('link', { name: 'Администрирование', exact: true })
    .click()
  await expect(page.getByRole('table', { name: 'Пользователи' })).toBeVisible()
}

async function create(page: Page, name: string) {
  await page
    .getByRole('button', { name: 'Создать пользователя', exact: true })
    .click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Логин', { exact: true }).fill(name)
  await dialog.getByLabel('Имя', { exact: true }).fill('Пользователь ' + name)
  await dialog.getByLabel('Временный пароль', { exact: true }).fill(password)
  const response = page.waitForResponse(
    (r) => r.url().endsWith('/admin/users') && r.request().method() === 'POST',
  )
  await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
  expect((await response).status()).toBe(201)
  await expect(dialog).toHaveCount(0)
  await page.getByLabel('Поиск пользователей').fill(name)
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  return page
    .getByRole('row')
    .filter({ has: page.getByText(name, { exact: true }) })
}

test('admin creates a viewer and updates access with explicit confirmation', async ({
  page,
  browser,
}) => {
  await open(page)
  const row = await create(page, 's10_created')
  await expect(row).toContainText('Читатель')
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const other = await context.newPage()
    await other.goto('/login')
    await other.getByLabel('Логин', { exact: true }).fill('s10_created')
    await other.getByLabel('Пароль', { exact: true }).fill(password)
    await other.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(other).toHaveURL('/')
    await row.getByRole('button', { name: 'Изменить' }).click()
    await page
      .getByRole('dialog')
      .getByLabel('Роль', { exact: true })
      .selectOption('author')
    await page
      .getByRole('dialog')
      .getByRole('button', { name: 'Сохранить', exact: true })
      .click()
    const confirmation = page.getByRole('alertdialog')
    await expect(confirmation).toContainText('s10_created')
    expect((await other.request.get('/api/v1/auth/me')).status()).toBe(200)
    await confirmation
      .getByRole('button', { name: 'Отмена', exact: true })
      .click()
    await expect(confirmation).toHaveCount(0)
    expect((await other.request.get('/api/v1/auth/me')).status()).toBe(200)
    await page
      .getByRole('dialog')
      .getByRole('button', { name: 'Сохранить', exact: true })
      .click()
    await confirmation
      .getByRole('button', { name: 'Подтвердить', exact: true })
      .click()
    await expect(confirmation).toHaveCount(0)
    await expect(row).toContainText('Автор')
    expect((await other.request.get('/api/v1/auth/me')).status()).toBe(401)
    await row.getByRole('button', { name: 'Изменить' }).click()
    await page
      .getByRole('dialog')
      .getByLabel('Учётная запись активна')
      .uncheck()
    await page
      .getByRole('dialog')
      .getByRole('button', { name: 'Сохранить', exact: true })
      .click()
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Подтвердить', exact: true })
      .click()
    await expect(row).toContainText('Отключена')
  } finally {
    await context.close()
  }
})

test('filters survive reload and empty results are explicit', async ({
  page,
}) => {
  await open(page)
  await page.getByLabel('Поиск пользователей').fill('acc_admin')
  await page.getByLabel('Фильтр по роли').selectOption('admin')
  await page.getByLabel('Фильтр по активности').selectOption('true')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page.getByRole('table')).toContainText('acc_admin')
  await expect(page).toHaveURL(/role=admin/)
  await page.reload()
  await expect(page.getByLabel('Поиск пользователей')).toHaveValue('acc_admin')
  await expect(page.getByLabel('Фильтр по активности')).toHaveValue('true')
  await page.getByLabel('Поиск пользователей').fill('no_such_user_s10')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page.getByRole('status')).toContainText(
    'Пользователи не найдены',
  )
  await page.getByRole('button', { name: 'Сбросить фильтры' }).click()
  await expect(page.getByRole('table')).toContainText('acc_admin')
})

test('create conflict clears the password and preserves editable fields', async ({
  page,
}) => {
  await open(page)
  await page
    .getByRole('button', { name: 'Создать пользователя', exact: true })
    .click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Логин', { exact: true }).fill('ACC_ADMIN')
  await dialog.getByLabel('Имя', { exact: true }).fill('Дубликат')
  await dialog.getByLabel('Временный пароль', { exact: true }).fill(password)
  await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  await expect(
    dialog.getByLabel('Временный пароль', { exact: true }),
  ).toHaveValue('')
  await expect(dialog.getByLabel('Логин', { exact: true })).toHaveValue(
    'ACC_ADMIN',
  )
  await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
  expect(page.url()).not.toContain(password)
})

test('reset link is transient and works through the real reset screen', async ({
  page,
  browser,
}) => {
  await open(page)
  const row = await create(page, 's10_reset')
  await row.getByRole('button', { name: 'Сбросить пароль' }).click()
  let dialog = page.getByRole('dialog')
  await dialog
    .getByRole('button', { name: 'Создать ссылку', exact: true })
    .click()
  const control = dialog.getByLabel('Одноразовая ссылка')
  await expect(control).toBeFocused()
  const reset = await control.inputValue()
  expect(reset).toContain('/login#reset_token=')
  expect(page.url()).not.toContain('reset_token')
  expect(
    await page.evaluate(() =>
      JSON.stringify({ ...localStorage, ...sessionStorage }),
    ),
  ).not.toContain('reset_token')
  await dialog.getByRole('button', { name: 'Готово', exact: true }).click()
  await row.getByRole('button', { name: 'Сбросить пароль' }).click()
  dialog = page.getByRole('dialog')
  await expect(dialog.getByLabel('Одноразовая ссылка')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
  const context = await browser.newContext()
  try {
    const other = await context.newPage()
    await other.goto(reset)
    await expect(other).not.toHaveURL(/reset_token/)
    await other
      .getByLabel('Новый пароль', { exact: true })
      .fill(password + '-new')
    await other
      .getByLabel('Повторите пароль', { exact: true })
      .fill(password + '-new')
    await other
      .getByRole('button', { name: 'Сохранить пароль', exact: true })
      .click()
    await expect(other.getByRole('status')).toContainText('Пароль')
  } finally {
    await context.close()
  }
})

for (const role of ['viewer', 'author']) {
  test(`${role} cannot read the users screen or API`, async ({ page }) => {
    await login(page, `acc_${role}`)
    await expect(
      page.getByRole('link', { name: 'Администрирование' }),
    ).toHaveCount(0)
    await page.goto('/admin/users')
    await expect(page).toHaveURL('/403')
    expect((await page.request.get('/api/v1/admin/users')).status()).toBe(403)
  })
}

test('invalid search prevents a list request', async ({ page }) => {
  await open(page)
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/admin/users'))
      requests.push(request.url())
  })
  await page.goto('/admin/users?is_active=wrong')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Параметры ссылки неверны',
  )
  expect(requests).toEqual([])
})

test('users screen supports keyboard, themes and a narrow viewport', async ({
  page,
}) => {
  await open(page)
  for (const [theme, width] of [
    ['Светлая', 1440],
    ['Тёмная', 390],
  ] as const) {
    await page.getByLabel('Тема').selectOption({ label: theme })
    await page.setViewportSize({ width, height: 1000 })
    if (width === 390) {
      await page.getByRole('button', { name: 'Фильтры', exact: true }).click()
      await expect(
        page.getByRole('dialog', { name: 'Фильтры пользователей' }),
      ).toBeVisible()
      await page.keyboard.press('Escape')
    }
    const audit = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(audit.violations).toEqual([])
    expect(audit.incomplete).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.screenshot({
      path: screenshotPath(`s10-users-${width}.png`),
      fullPage: true,
    })
  }
  await page
    .getByRole('button', { name: 'Создать пользователя', exact: true })
    .focus()
  await page.keyboard.press('Enter')
  await expect(
    page.getByRole('dialog').getByLabel('Логин', { exact: true }),
  ).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(
    page.getByRole('button', { name: 'Создать пользователя', exact: true }),
  ).toBeFocused()
})

test('pagination survives reload and changing filters returns to the first page', async ({
  page,
}) => {
  await open(page)
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  for (let i = 0; i < 21; i++) {
    const response = await page.request.post('/api/v1/admin/users', {
      headers: { 'X-CSRF-Token': csrf.csrf_token },
      data: {
        login: `s10_page_${String(i).padStart(2, '0')}`,
        display_name: `Страница ${i}`,
        role: 'viewer',
        temporary_password: password,
      },
    })
    expect(response.status()).toBe(201)
  }
  await page.getByLabel('Поиск пользователей').fill('s10_page_')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(21)
  await expect(page.getByRole('table')).toContainText('s10_page_00')
  await page.getByRole('button', { name: 'Следующая страница' }).click()
  await expect(page).toHaveURL(/cursor=/)
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2)
  await expect(page.getByRole('table')).toContainText('s10_page_20')
  await page.reload()
  await expect(page.getByRole('table')).toContainText('s10_page_20')
  await page.getByRole('button', { name: 'В начало списка' }).click()
  await expect(page).not.toHaveURL(/cursor=/)
  await expect(page.getByRole('table')).toContainText('s10_page_00')
  await page.getByRole('button', { name: 'Следующая страница' }).click()
  await expect(page).toHaveURL(/cursor=/)
  await page.getByLabel('Поиск пользователей').fill('s10_page_00')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page).not.toHaveURL(/cursor=/)
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2)
  await expect(page.getByRole('table')).toContainText('s10_page_00')
})

test('changing your own role clears the session and removes admin access', async ({
  page,
  browser,
}) => {
  await open(page)
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  const response = await page.request.post('/api/v1/admin/users', {
    headers: { 'X-CSRF-Token': csrf.csrf_token },
    data: {
      login: 's10_self',
      display_name: 'Администратор для проверки',
      role: 'admin',
      temporary_password: password,
    },
  })
  expect(response.status()).toBe(201)
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const other = await context.newPage()
    await other.goto('/login')
    await other.getByLabel('Логин', { exact: true }).fill('s10_self')
    await other.getByLabel('Пароль', { exact: true }).fill(password)
    await other.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(other).toHaveURL('/')
    await other.goto('/admin/users?search=s10_self')
    await other
      .getByRole('row')
      .filter({ hasText: 's10_self' })
      .getByRole('button', { name: 'Изменить' })
      .click()
    await other
      .getByRole('dialog')
      .getByLabel('Роль', { exact: true })
      .selectOption('viewer')
    await other
      .getByRole('dialog')
      .getByRole('button', { name: 'Сохранить', exact: true })
      .click()
    const confirmation = other.getByRole('alertdialog')
    await expect(confirmation).toContainText('Вам потребуется войти снова')
    await confirmation
      .getByRole('button', { name: 'Подтвердить', exact: true })
      .click()
    await expect(other).toHaveURL('/login')
    expect((await other.request.get('/api/v1/auth/me')).status()).toBe(401)
    await other.getByLabel('Логин', { exact: true }).fill('s10_self')
    await other.getByLabel('Пароль', { exact: true }).fill(password)
    await other.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(other).toHaveURL('/')
    await expect(
      other.getByRole('link', { name: 'Администрирование' }),
    ).toHaveCount(0)
    await other.goto('/admin/users')
    await expect(other).toHaveURL('/403')
    expect(await other.pageErrors()).toEqual([])
  } finally {
    await context.close()
  }
})
