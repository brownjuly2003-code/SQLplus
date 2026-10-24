import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { login } from './authoring-helpers'
import { fixtureControl } from './report-controls'
import { screenshotPath } from './screenshots'

const endpoint = '/api/v1/admin/retention/purge'
test.setTimeout(60_000)
async function open(page: Page) {
  await login(page, 'acc_admin')
  await page.goto('/admin/runs')
  await expect(
    page.getByRole('button', { name: 'Очистить старые записи' }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Очистить старые записи' }).click()
  return page.getByRole('dialog', { name: 'Очистка старых записей' })
}

test('real dry-run, cancel, one batch per confirmation, sessions', async ({
  page,
}) => {
  const fixture = await fixtureControl('retention')
  const calls: Record<string, unknown>[] = []
  page.on('request', (request) => {
    if (request.url().endsWith(endpoint)) calls.push(request.postDataJSON())
  })
  const dialog = await open(page)
  expect(calls).toHaveLength(0)
  await dialog.getByLabel('Размер пакета').fill('1')
  await dialog.getByRole('button', { name: 'Рассчитать' }).click()
  await expect(dialog.getByRole('status')).toContainText('В пакете: 1')
  expect(calls).toEqual([{ entity: 'run', batch_size: 1, dry_run: true }])
  for (const trace of fixture.traces as string[]) {
    expect((await page.request.get(`/api/v1/runs/${trace}`)).status()).toBe(200)
  }
  await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
  const confirmation = page.getByRole('alertdialog')
  await expect(confirmation).toContainText(
    'Фильтры журнала не ограничивают очистку',
  )
  await confirmation.getByRole('button', { name: 'Отмена' }).click()
  expect(calls).toHaveLength(1)
  await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
  await confirmation
    .getByRole('button', { name: 'Подтвердить удаление' })
    .click()
  await expect(dialog.getByRole('status')).toContainText('Удалено: 1')
  await expect(
    dialog.getByRole('button', { name: 'Удалить пакет' }),
  ).toHaveCount(0)
  expect(calls).toHaveLength(2)
  await dialog
    .getByRole('button', { name: 'Рассчитать следующий пакет' })
    .click()
  await expect(dialog.getByRole('status')).toContainText('В пакете: 1')
  await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
  await confirmation
    .getByRole('button', { name: 'Подтвердить удаление' })
    .click()
  await expect(dialog.getByRole('status')).toContainText('Удалено: 1')
  for (const trace of fixture.traces as string[]) {
    expect((await page.request.get(`/api/v1/runs/${trace}`)).status()).toBe(404)
  }
  await dialog.getByLabel('Что очистить').selectOption('session')
  await dialog.getByRole('button', { name: 'Рассчитать', exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('В пакете: 1')
  await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
  await confirmation
    .getByRole('button', { name: 'Подтвердить удаление' })
    .click()
  await expect(dialog.getByRole('status')).toContainText('Удалено: 1')
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(200)
})

test('pending deletion stays open and cannot be submitted twice', async ({
  page,
}) => {
  await fixtureControl('retention')
  const dialog = await open(page)
  await dialog.getByRole('button', { name: 'Рассчитать', exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('В пакете:')
  let release!: () => void
  const hold = new Promise<void>((resolve) => {
    release = resolve
  })
  let deletes = 0
  await page.route(`**${endpoint}`, async (route) => {
    if (route.request().postDataJSON().dry_run) return route.continue()
    deletes++
    await hold
    await route.continue()
  })
  try {
    await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
    const confirmation = page.getByRole('alertdialog')
    await confirmation
      .getByRole('button', { name: 'Подтвердить удаление' })
      .click()
    await expect(
      confirmation.getByRole('button', { name: 'Удаление…' }),
    ).toBeDisabled()
    await expect(
      confirmation.getByRole('button', { name: 'Отмена' }),
    ).toBeDisabled()
    await page.keyboard.press('Escape')
    await expect(confirmation).toBeVisible()
  } finally {
    release()
  }
  await expect(dialog.getByRole('status')).toContainText('Удалено:')
  expect(deletes).toBe(1)
})

test('changed settings invalidate preview; empty batch cannot be deleted', async ({
  page,
}) => {
  const dialog = await open(page)
  await dialog.getByRole('button', { name: 'Рассчитать', exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('В пакете: 0')
  await expect(
    dialog.getByRole('button', { name: 'Удалить пакет' }),
  ).toHaveCount(0)
  await dialog.getByLabel('Размер пакета').fill('2')
  await expect(dialog.getByRole('status')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Закрыть', exact: true }).click()
  await expect(
    page.getByRole('button', { name: 'Очистить старые записи' }),
  ).toBeFocused()
})

for (const width of [1440, 390]) {
  test(`preview and confirmation accessible at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1000 })
    await fixtureControl('retention')
    const dialog = await open(page)
    await dialog
      .getByRole('button', { name: 'Рассчитать', exact: true })
      .click()
    await expect(dialog.getByRole('status')).toContainText('В пакете:')
    await dialog.getByLabel('Размер пакета').fill('1')
    await expect(
      dialog.getByRole('button', { name: 'Удалить пакет' }),
    ).toHaveCount(0)
    await dialog
      .getByRole('button', { name: 'Рассчитать', exact: true })
      .click()
    await expect(dialog.getByRole('status')).toContainText('В пакете: 1')
    await page.screenshot({
      path: screenshotPath(`s10-retention-${width}.png`),
    })
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
    await expect(page.getByRole('alertdialog')).toBeVisible()
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Отмена' })
      .click()
    await page.keyboard.press('Escape')
    await expect(
      page.getByRole('button', { name: 'Очистить старые записи' }),
    ).toBeFocused()
  })
}

test('failed deletion requires a fresh calculation and does not retry', async ({
  page,
}) => {
  await fixtureControl('retention')
  const dialog = await open(page)
  await dialog.getByRole('button', { name: 'Рассчитать', exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('В пакете:')
  let deletes = 0
  await page.route(`**${endpoint}`, async (route) => {
    if (route.request().postDataJSON().dry_run) return route.continue()
    deletes++
    await route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({
        error_class: 'service_unavailable',
        message: 'unavailable',
        details: {},
        trace_id: '',
      }),
    })
  })
  await dialog.getByRole('button', { name: 'Удалить пакет' }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Подтвердить удаление' })
    .click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  await expect(
    dialog.getByRole('button', { name: 'Удалить пакет' }),
  ).toHaveCount(0)
  await expect(dialog).toContainText(
    'Перед повторным удалением выполните новый расчёт',
  )
  await dialog.getByRole('button', { name: 'Рассчитать', exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('В пакете:')
  expect(deletes).toBe(1)
})
