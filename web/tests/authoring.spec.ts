import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page, type TestInfo } from '@playwright/test'

const password = 'SQLplus-browser-fixture-2026'
async function login(page: Page, role = 'author') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(`acc_${role}`)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}
async function create(page: Page) {
  const slug = `editor_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
  await page.goto('/authoring/new')
  await page
    .getByLabel('Источник данных', { exact: true })
    .selectOption({ label: 'northwind' })
  await page.getByLabel('Slug', { exact: true }).fill(slug)
  await page.getByLabel('Название', { exact: true }).fill('Проверка редактора')
  const created = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/reports') &&
      response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  const response = await created
  expect(response.status()).toBe(201)
  const draft = await response.json()
  await expect(page).toHaveURL(`/authoring/${slug}`)
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText('')
  await expect(
    page.getByRole('status').filter({ hasText: `Версия ${draft.version}` }),
  ).toBeVisible()
  return { slug, draft }
}
async function sql(page: Page, text: string) {
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill(text)
}
async function save(page: Page, slug: string) {
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/draft`) &&
      r.request().method() === 'PUT',
  )
  await page.keyboard.press('Control+s')
  return response
}
async function accessible(
  page: Page,
  info: TestInfo,
  name: string,
  include?: string,
) {
  const builder = new AxeBuilder({ page }).withTags([
    'wcag2a',
    'wcag2aa',
    'wcag21a',
    'wcag21aa',
    'wcag22a',
    'wcag22aa',
  ])
  if (include) builder.include(include)
  const result = await builder.analyze()
  const path = info.outputPath(`axe-${name}.json`)
  await writeFile(path, JSON.stringify(result, null, 2), 'utf8')
  await info.attach(name, { path, contentType: 'application/json' })
  expect(result.violations).toEqual([])
  return result
}
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('create empty draft, Ctrl+S saves a new version and reload restores SQL', async ({
  page,
}) => {
  await login(page)
  const { slug, draft } = await create(page)
  await sql(page, 'SELECT 1::integer AS id')
  const response = await save(page, slug)
  expect(response.status()).toBe(200)
  expect((await response.json()).version).toBe(draft.version + 1)
  await expect(
    page.getByRole('status').filter({ hasText: `Версия ${draft.version + 1}` }),
  ).toContainText('сохранена')
  await page.reload()
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText('SELECT 1::integer AS id')
})
test('two author sessions: stale save cannot overwrite the winner, even after cancel', async ({
  page,
  browser,
}) => {
  await login(page)
  const { slug } = await create(page)
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const other = await context.newPage()
    await login(other)
    await other.goto(`/authoring/${slug}`)
    await expect(
      other.getByRole('textbox', { name: 'SQL запроса', exact: true }),
    ).toBeVisible()
    await sql(page, 'SELECT 11 AS winner')
    expect((await save(page, slug)).status()).toBe(200)
    await sql(other, 'SELECT 22 AS loser')
    expect((await save(other, slug)).status()).toBe(409)
    const dialog = other.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await expect(dialog.getByLabel('SQL другой сессии')).toHaveValue(
      'SELECT 11 AS winner',
    )
    await expect(dialog.getByLabel('Ваш SQL')).toHaveValue('SELECT 22 AS loser')
    await expect(dialog.locator(':focus')).toBeVisible()
    await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
    await expect(
      other.getByRole('button', { name: 'Сохранить', exact: true }),
    ).toBeFocused()
    await expect(
      other.getByRole('textbox', { name: 'SQL запроса', exact: true }),
    ).toHaveText('SELECT 22 AS loser')
    const writes: string[] = []
    other.on('request', (r) => {
      if (r.method() === 'PUT') writes.push(r.url())
    })
    await other.keyboard.press('Control+s')
    await other.getByRole('button', { name: 'Разрешить конфликт' }).click()
    await dialog
      .getByRole('button', { name: 'Загрузить актуальную версию' })
      .click()
    await expect(
      other.getByRole('textbox', { name: 'SQL запроса', exact: true }),
    ).toHaveText('SELECT 11 AS winner')
    expect(writes).toEqual([])
    const server = await other.request.get(`/api/v1/reports/${slug}/draft`)
    expect((await server.json()).sql_text).toBe('SELECT 11 AS winner')
  } finally {
    await context.close()
  }
})

test('reserved NEW slug stays on creation and server validation focuses the field', async ({
  page,
}) => {
  await login(page)
  await page.goto('/authoring/new')
  await page
    .getByLabel('Источник данных', { exact: true })
    .selectOption({ label: 'northwind' })
  const slug = page.getByLabel('Slug', { exact: true })
  await slug.fill('NEW')
  await page.getByLabel('Название', { exact: true }).fill('Проверка slug')
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  await expect(page).toHaveURL('/authoring/new')
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  await expect(
    page.getByText('Slug «new» зарезервирован', { exact: false }),
  ).toBeVisible()
  await expect(slug).toBeFocused()

  // Send the reserved value to the real API to exercise the server refusal too.
  await slug.fill(`reserved_control_${Date.now()}`)
  await page.route('**/api/v1/reports', async (route) => {
    const request = route.request()
    if (request.method() !== 'POST') return route.continue()
    await route.continue({
      postData: JSON.stringify({ ...request.postDataJSON(), slug: 'NEW' }),
    })
  })
  const refusal = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/reports') &&
      response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  const response = await refusal
  expect(response.status()).toBe(400)
  expect((await response.json()).error_class).toBe('invalid_request')
  await expect(page).toHaveURL('/authoring/new')
  await expect(slug).toBeFocused()
  await expect(slug).toHaveAttribute('aria-invalid', 'true')
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  const absent = await page.request.get('/api/v1/reports/NEW', {
    headers: { 'x-csrf-token': response.request().headers()['x-csrf-token']! },
  })
  expect(absent.status()).toBe(404)
})
test('viewer denied before draft request; author without can_edit sees no content', async ({
  page,
  browser,
}) => {
  await login(page, 'viewer')
  const drafts: string[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/draft')) drafts.push(r.url())
  })
  for (const path of ['/authoring/new', '/authoring/sales_by_month_category']) {
    await page.goto(path)
    await expect(
      page.locator('[data-message-key="route.forbidden"]'),
    ).toBeVisible()
  }
  expect(drafts).toEqual([])
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const author = await context.newPage()
    await login(author, 'author_noedit')
    await author.goto('/authoring/sales_by_month_category')
    await expect(
      author.locator('[data-message-key="route.forbidden"]'),
    ).toBeVisible()
    await expect(
      author.getByRole('textbox', { name: 'SQL запроса', exact: true }),
    ).toHaveCount(0)
  } finally {
    await context.close()
  }
})
test('valid search controls, selectable tabs, malformed search and unknown fields', async ({
  page,
}) => {
  await login(page)
  const { slug, draft } = await create(page)
  await page.goto(`/authoring/new?connection_id=${draft.connection_id}`)
  await expect(page.getByLabel('Источник данных', { exact: true })).toHaveValue(
    draft.connection_id,
  )
  for (const tab of ['columns', 'visualization', 'links', 'acl', 'design']) {
    await page.goto(
      `/authoring/${slug}?tab=${tab}&params=eyJjYXRlZ29yeV9pZCI6MX0`,
    )
    await expect(page.getByRole('tab', { selected: true })).toHaveAttribute(
      'data-tab',
      tab,
    )
  }
  for (const query of [
    'tab=invalid',
    'tab=%5B%22links%22%5D',
    'tab=%7B%22tab%22%3A%22links%22%7D',
    'tab=1',
    'sql=secret',
    'params=W10',
    'params=%7B%22category_id%22%3A1%7D',
    'params=1',
  ]) {
    await page.goto(`/authoring/${slug}?${query}`)
    await expect(
      page.locator('[data-message-key="route.invalid_search"]'),
    ).toBeVisible()
  }
})
test('dirty editor asks before leaving and tab changes preserve SQL', async ({
  page,
}) => {
  await login(page)
  await create(page)
  await sql(page, 'SELECT 33 AS local')
  await page.getByRole('tab', { name: 'Связи', exact: true }).click()
  await page.getByRole('tab', { name: 'Дизайн', exact: true }).click()
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText('SELECT 33 AS local')
  page.once('dialog', (dialog) => dialog.dismiss())
  await page.getByRole('link', { name: 'Каталог', exact: true }).first().click()
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText('SELECT 33 AS local')
  await sql(page, '')
})
for (const scene of ['light', 'dark', 'narrow']) {
  test(`editor ${scene}: WCAG 2.2 and production CSP`, async ({
    page,
  }, info) => {
    await page.addInitScript(() => {
      const violations: string[] = []
      Object.assign(window, { authorCsp: violations })
      document.addEventListener('securitypolicyviolation', (e) =>
        violations.push(`${e.violatedDirective}: ${e.blockedURI}`),
      )
    })
    await login(page)
    await create(page)
    await page
      .getByLabel('Тема', { exact: true })
      .selectOption(scene === 'light' ? 'light' : 'dark')
    if (scene === 'narrow')
      await page.setViewportSize({ width: 390, height: 844 })
    await sql(
      page,
      'SELECT category_id, category_name FROM categories WHERE category_id = 1',
    )
    const result = await accessible(page, info, scene)
    if (scene === 'narrow') {
      const tablist = page.getByRole('tablist', { name: 'Разделы редактора' })
      // SCREENS §6 requires horizontal tab scrolling; clipped tabs obscure
      // their background for axe. Only this reviewed reason is accepted.
      for (const entry of result.incomplete) {
        expect(entry.id).toBe('color-contrast')
        expect(entry.nodes.length).toBeGreaterThan(0)
        for (const node of entry.nodes) {
          expect(node.target).toEqual([expect.any(String)])
          const trigger = page.locator(String(node.target[0]))
          await expect(trigger).toHaveCount(1)
          await expect(tablist.getByRole('tab').and(trigger)).toHaveCount(1)
          const checks = [...node.any, ...node.all, ...node.none]
          expect(checks.length).toBeGreaterThan(0)
          for (const check of checks) {
            expect(check.id).toBe('color-contrast')
            expect(check.data).toMatchObject({
              messageKey: 'elmPartiallyObscured',
            })
          }
        }
      }
      for (const tab of [
        'design',
        'columns',
        'visualization',
        'links',
        'acl',
      ]) {
        const selector = `[data-tab="${tab}"]`
        const trigger = tablist.locator(selector)
        // With Linux fonts scrollIntoViewIfNeeded left the links tab 99.3 %
        // in view: a fraction of a pixel clipped by the strip did not count
        // as hidden. Centred, a tab has no edge of the strip to clip it.
        await trigger.evaluate((element) =>
          element.scrollIntoView({
            behavior: 'instant',
            block: 'nearest',
            inline: 'center',
          }),
        )
        await expect(trigger).toBeInViewport({ ratio: 1 })
        const tabResult = await accessible(
          page,
          info,
          `narrow-${tab}`,
          selector,
        )
        expect(tabResult.incomplete).toEqual([])
      }
    } else {
      expect(result.incomplete).toEqual([])
    }
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    expect(
      await page.evaluate(
        () => (window as unknown as { authorCsp: string[] }).authorCsp,
      ),
    ).toEqual([])
    await sql(page, '')
  })
}
