import { expect, test } from '@playwright/test'
import { login } from './authoring-helpers'
import AxeBuilder from '@axe-core/playwright'
import { screenshotPath } from './screenshots'

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('enabled registry controls navigation and direct route after disabling', async ({
  page,
  browser,
}) => {
  await login(page, 'acc_admin')
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  const headers = { 'X-CSRF-Token': csrf.csrf_token }
  const created = await page.request.post('/api/v1/admin/extensions', {
    headers,
    data: {
      kind: 'nl',
      name: 'discovery-ui',
      base_url: 'http://127.0.0.1:1',
      enabled: true,
    },
  })
  expect(created.status()).toBe(201)
  const { extension_id: id } = await created.json()
  try {
    await page.reload()
    await expect(
      page.getByRole('link', { name: 'Спросить', exact: true }),
    ).toBeVisible()
    await page.getByRole('link', { name: 'Спросить', exact: true }).click()
    await expect(
      page.getByRole('heading', { name: 'Спросить', exact: true }),
    ).toBeVisible()
    await expect(page.getByRole('status')).toContainText(
      'Сервис вопросов пока недоступен',
    )
    const context = await browser.newContext({
      baseURL: new URL(page.url()).origin,
    })
    try {
      const author = await context.newPage()
      await login(author)
      await author.getByRole('link', { name: 'Спросить', exact: true }).click()
      await expect(
        author.getByRole('heading', { name: 'Спросить', exact: true }),
      ).toBeVisible()
      for (const width of [1440, 390]) {
        await author.setViewportSize({ width, height: 1000 })
        const audit = await new AxeBuilder({ page: author })
          .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
          .analyze()
        expect(audit.violations).toEqual([])
        expect(
          await author.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        ).toBe(true)
        await author.screenshot({
          path: screenshotPath(`s10-discovery-${width}.png`),
          fullPage: true,
        })
      }
      await author.getByRole('button', { name: 'Открыть навигацию' }).click()
      const navigation = author.getByRole('dialog')
      await expect(
        navigation.getByRole('link', { name: 'Спросить', exact: true }),
      ).toBeVisible()
      await author.keyboard.press('Escape')
      expect(await author.pageErrors()).toEqual([])
    } finally {
      await context.close()
    }
    expect(
      (
        await page.request.patch(`/api/v1/admin/extensions/${id}`, {
          headers,
          data: { enabled: false },
        })
      ).status(),
    ).toBe(200)
    await page.getByRole('link', { name: 'В каталог', exact: true }).click()
    await expect(
      page.getByRole('link', { name: 'Спросить', exact: true }),
    ).toHaveCount(0)
    await page.goBack()
    await expect(
      page.getByRole('heading', { name: 'Страница не найдена' }),
    ).toBeVisible()
    await expect(
      page.getByRole('link', { name: 'Спросить', exact: true }),
    ).toHaveCount(0)
    await page.getByRole('link', { name: 'В каталог', exact: true }).click()
    await expect(page).toHaveURL('/')
  } finally {
    await page.request.patch(`/api/v1/admin/extensions/${id}`, {
      headers,
      data: { enabled: false },
    })
    expect(
      (
        await page.request.delete(`/api/v1/admin/extensions/${id}`, { headers })
      ).status(),
    ).toBe(204)
  }
})

test('viewer does not request discovery and cannot open ask', async ({
  page,
}) => {
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/extensions'))
      requests.push(request.url())
  })
  await login(page, 'acc_viewer')
  await page.goto('/ask')
  await expect(
    page.getByRole('heading', { name: 'Недостаточно прав' }),
  ).toBeVisible()
  await expect(
    page.getByRole('link', { name: 'Спросить', exact: true }),
  ).toHaveCount(0)
  expect(requests).toEqual([])
})

test('empty discovery gives application 404 for author', async ({ page }) => {
  await login(page)
  const discovery = page.waitForResponse((response) =>
    response.url().endsWith('/api/v1/extensions?kind=nl&limit=100'),
  )
  await page.goto('/ask')
  expect((await discovery).status()).toBe(200)
  await expect(
    page.getByRole('heading', { name: 'Страница не найдена' }),
  ).toBeVisible()
  await expect(
    page.getByRole('link', { name: 'Спросить', exact: true }),
  ).toHaveCount(0)
})
