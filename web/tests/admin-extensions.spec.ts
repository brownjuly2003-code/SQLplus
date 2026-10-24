import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { login } from './authoring-helpers'
import { screenshotPath } from './screenshots'

const lifecycleIds: string[] = []
test.afterEach(async ({ page }) => {
  if (lifecycleIds.length) {
    const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
    const headers = { 'X-CSRF-Token': csrf.csrf_token }
    for (const id of lifecycleIds.splice(0)) {
      await page.request.patch(`/api/v1/admin/extensions/${id}`, {
        headers,
        data: { enabled: false },
      })
      const removed = await page.request.delete(
        `/api/v1/admin/extensions/${id}`,
        { headers },
      )
      expect([204, 404]).toContain(removed.status())
    }
  }
  expect(await page.pageErrors()).toEqual([])
})

async function open(page: Page) {
  await login(page, 'acc_admin')
  await page.goto('/admin/extensions')
  await expect(
    page.getByRole('heading', { name: 'Расширения', exact: true }),
  ).toBeVisible()
}

test('registry lifecycle, write-only credential, confirmation and discovery', async ({
  page,
}) => {
  await open(page)
  await page.getByRole('button', { name: 'Добавить расширение' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Название', { exact: true }).fill('UI NL')
  await dialog.getByLabel('Адрес сервиса').fill('http://127.0.0.1:1')
  await dialog.getByLabel('Действие с токеном').selectOption('replace')
  await dialog.getByLabel('Bearer-токен').fill('s10-ui-secret')
  const created = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().endsWith('/admin/extensions'),
  )
  await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
  const creation = await created
  expect(creation.status()).toBe(201)
  const id: string = (await creation.json()).extension_id
  lifecycleIds.push(id)
  await expect(dialog).toHaveCount(0)
  const row = page
    .getByRole('row')
    .filter({ has: page.getByText('UI NL', { exact: true }) })
  await expect(row).toContainText('Выключено')
  await expect(row).toContainText('Настроен')
  await row.getByRole('button', { name: 'Открыть' }).click()
  await expect(dialog.getByLabel('Название', { exact: true })).toHaveValue(
    'UI NL',
  )
  await expect(dialog.getByLabel('Bearer-токен')).toHaveCount(0)
  await dialog.getByLabel('Включено', { exact: true }).check()
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(
    page.getByRole('link', { name: 'Спросить', exact: true }),
  ).toBeVisible()
  await row.getByRole('button', { name: 'Открыть' }).click()
  await expect(
    dialog.getByRole('button', { name: 'Удалить расширение' }),
  ).toBeDisabled()
  await dialog.getByLabel('Действие с токеном').selectOption('clear')
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  const confirmation = page.getByRole('alertdialog')
  await expect(confirmation).toContainText('Удалить токен')
  await confirmation
    .getByRole('button', { name: 'Отмена', exact: true })
    .click()
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await confirmation
    .getByRole('button', { name: 'Удалить токен', exact: true })
    .click()
  await expect(dialog).toHaveCount(0)
  await expect(row).toContainText('Не настроен')
  await row.getByRole('button', { name: 'Открыть' }).click()
  await dialog.getByLabel('Включено', { exact: true }).uncheck()
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(
    page.getByRole('link', { name: 'Спросить', exact: true }),
  ).toHaveCount(0)
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 })
    expect(
      (
        await new AxeBuilder({ page })
          .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
          .analyze()
      ).violations,
    ).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.screenshot({
      path: screenshotPath(`s10-extensions-list-${width}.png`),
      fullPage: true,
    })
  }
  await row.getByRole('button', { name: 'Открыть' }).click()
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 })
    expect(
      (
        await new AxeBuilder({ page })
          .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
          .analyze()
      ).violations,
    ).toEqual([])
    await page.screenshot({
      path: screenshotPath(`s10-extensions-detail-${width}.png`),
      fullPage: true,
    })
  }
  await dialog.getByRole('button', { name: 'Удалить расширение' }).click()
  await confirmation
    .getByRole('button', { name: 'Отмена', exact: true })
    .click()
  expect(
    (await page.request.get(`/api/v1/admin/extensions/${id}`)).status(),
  ).toBe(200)
  await dialog.getByRole('button', { name: 'Удалить расширение' }).click()
  await confirmation
    .getByRole('button', { name: 'Удалить', exact: true })
    .click()
  await expect(dialog).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Добавить расширение' }),
  ).toBeFocused()
  await expect(row).toHaveCount(0)
})

for (const role of ['author', 'viewer']) {
  test(`${role} cannot read registry`, async ({ page }) => {
    await login(page, `acc_${role}`)
    const requests: string[] = []
    page.on('request', (request) => {
      if (request.url().includes('/api/v1/admin/extensions'))
        requests.push(request.url())
    })
    await page.goto('/admin/extensions')
    await expect(
      page.getByRole('heading', { name: 'Недостаточно прав' }),
    ).toBeVisible()
    expect(requests).toEqual([])
  })
}

test('filters, cursor reload and Back use real registry pages', async ({
  page,
}) => {
  await open(page)
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  const headers = { 'X-CSRF-Token': csrf.csrf_token }
  const ids: string[] = []
  try {
    for (let index = 0; index < 21; index++) {
      const response = await page.request.post('/api/v1/admin/extensions', {
        headers,
        data: {
          kind: 'nl',
          name: `page-${String(index).padStart(2, '0')}`,
          base_url: 'https://example.invalid',
        },
      })
      expect(response.status()).toBe(201)
      ids.push((await response.json()).extension_id)
    }
    await page.reload()
    await expect(
      page.getByRole('table', { name: 'Расширения' }).getByRole('row'),
    ).toHaveCount(21)
    await page.getByRole('button', { name: 'Следующая страница' }).click()
    await expect(page).toHaveURL(/cursor=/)
    await expect(
      page.getByRole('table', { name: 'Расширения' }).getByRole('row'),
    ).toHaveCount(2)
    await page.reload()
    await expect(
      page.getByRole('table', { name: 'Расширения' }).getByRole('row'),
    ).toHaveCount(2)
    await page.getByLabel('Фильтр по состоянию').selectOption('true')
    await expect(page).toHaveURL(/enabled=true/)
    expect(new URL(page.url()).searchParams.has('cursor')).toBe(false)
    await expect(
      page.getByText('Расширения не найдены', { exact: true }),
    ).toBeVisible()
    await page.goBack()
    await expect(
      page.getByRole('table', { name: 'Расширения' }).getByRole('row'),
    ).toHaveCount(2)
    await page.goto('/admin/extensions?enabled=invalid')
    await expect(
      page.getByRole('heading', { name: 'Параметры ссылки неверны' }),
    ).toBeVisible()
  } finally {
    for (const id of ids)
      expect(
        (
          await page.request.delete(`/api/v1/admin/extensions/${id}`, {
            headers,
          })
        ).status(),
      ).toBe(204)
  }
})

test('conflict preserves form, replacing a token stays write-only, stale delete is refused', async ({
  page,
}) => {
  await open(page)
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  const headers = { 'X-CSRF-Token': csrf.csrf_token }
  const ids: string[] = []
  try {
    for (const name of ['conflict-a', 'conflict-b']) {
      const response = await page.request.post('/api/v1/admin/extensions', {
        headers,
        data: { kind: 'nl', name, base_url: 'https://example.invalid' },
      })
      expect(response.status()).toBe(201)
      ids.push((await response.json()).extension_id)
    }
    await page.reload()
    const row = page
      .getByRole('row')
      .filter({ has: page.getByText('conflict-a', { exact: true }) })
    await row.getByRole('button', { name: 'Открыть' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Название', { exact: true }).fill('conflict-b')
    const conflict = page.waitForResponse(
      (response) =>
        response.request().method() === 'PATCH' &&
        response.url().endsWith(`/admin/extensions/${ids[0]}`),
    )
    await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
    const conflictResponse = await conflict
    expect(conflictResponse.status()).toBe(409)
    headers['X-CSRF-Token'] = conflictResponse.request().headers()[
      'x-csrf-token'
    ]!
    await expect(dialog.getByRole('alert')).toBeVisible()
    await expect(dialog.getByLabel('Название', { exact: true })).toHaveValue(
      'conflict-b',
    )
    await dialog.getByLabel('Название', { exact: true }).fill('conflict-a')
    await dialog.getByLabel('Действие с токеном').selectOption('replace')
    await dialog.getByLabel('Bearer-токен').fill('replacement-secret')
    await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(dialog).toHaveCount(0)
    await row.getByRole('button', { name: 'Открыть' }).click()
    await expect(dialog.getByLabel('Bearer-токен')).toHaveCount(0)
    await expect(dialog).toContainText('Токен: настроен')
    expect(
      (
        await page.request.patch(`/api/v1/admin/extensions/${ids[0]}`, {
          headers,
          data: { enabled: true },
        })
      ).status(),
    ).toBe(200)
    await dialog.getByRole('button', { name: 'Удалить расширение' }).click()
    const refusal = page.waitForResponse(
      (response) =>
        response.request().method() === 'DELETE' &&
        response.url().endsWith(`/admin/extensions/${ids[0]}`),
    )
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Удалить', exact: true })
      .click()
    expect((await refusal).status()).toBe(409)
    await expect(dialog.getByRole('alert')).toBeVisible()
    await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
    await expect(row).toContainText('Включено')
  } finally {
    for (const id of ids) {
      headers['X-CSRF-Token'] = (
        await (await page.request.get('/api/v1/auth/csrf')).json()
      ).csrf_token
      await page.request.patch(`/api/v1/admin/extensions/${id}`, {
        headers,
        data: { enabled: false },
      })
      expect(
        (
          await page.request.delete(`/api/v1/admin/extensions/${id}`, {
            headers,
          })
        ).status(),
      ).toBe(204)
    }
  }
})
