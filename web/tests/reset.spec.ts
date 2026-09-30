import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'

const oldPassword = 'SQLplus-browser-fixture-2026'
const newPassword = 'SQLplus-reset-new-password-2026'

async function resetLink(name: string) {
  const links = JSON.parse(
    await readFile(
      new URL('../../.tmp/frontend-reset-links.json', import.meta.url),
      'utf8',
    ),
  ) as Record<string, string>
  return links[name]!
}

async function submitReset(page: Page) {
  await page.getByLabel('Новый пароль', { exact: true }).fill(newPassword)
  await page.getByLabel('Повторите пароль', { exact: true }).fill(newPassword)
  const response = page.waitForResponse('**/api/v1/auth/password/reset')
  await page.getByRole('button', { name: 'Сохранить пароль' }).click()
  return response
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

for (const name of ['success', 'active', 'other']) {
  test(`S5b: reset succeeds for ${name} and returns to an anonymous login`, async ({
    page,
  }) => {
    if (name !== 'success') {
      expect(
        (
          await page.request.post('/api/v1/auth/login', {
            data: {
              login: name === 'active' ? 'acc_reset_active' : 'acc_viewer',
              password: oldPassword,
            },
          })
        ).status(),
      ).toBe(200)
    }
    const link = await resetLink(name)
    const token = new URL(link, 'http://localhost').hash.slice(
      '#reset_token='.length,
    )
    const leaked: string[] = []
    page.on('request', (request) => {
      if (
        request.url().includes(token) ||
        (request.headers()['referer'] ?? '').includes(token)
      )
        leaked.push('request')
    })
    page.on('console', (message) => {
      if (message.text().includes(token)) leaked.push('console')
    })
    await page.goto(link)
    await expect(page).toHaveURL('/login')
    await expect(page.getByLabel('Новый пароль', { exact: true })).toBeFocused()
    const reset = await submitReset(page)
    expect(reset.status()).toBe(204)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(
      'Вход в SQLplus',
    )
    await expect(page.getByRole('status')).toHaveText(
      'Пароль изменён. Войдите с новым паролем.',
    )
    await expect(page.getByLabel('Логин', { exact: true })).toBeFocused()
    await expect(
      page.getByRole('button', { name: 'Найти отчёт — Ctrl+K' }),
    ).toHaveCount(0)
    expect(
      await page.evaluate(
        (value) =>
          JSON.stringify({ ...localStorage, ...sessionStorage }).includes(
            value,
          ),
        token,
      ),
    ).toBe(false)
    expect(leaked).toEqual([])
    if (name === 'active')
      expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401)
    await page.getByLabel('Логин', { exact: true }).fill(`acc_reset_${name}`)
    await page.getByLabel('Пароль', { exact: true }).fill(newPassword)
    await page.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(page).toHaveURL('/')
    await page.goto(link)
    expect((await submitReset(page)).status()).toBe(400)
    await expect(page.getByRole('alert')).toContainText(
      'Ссылка недействительна или срок её действия истёк.',
    )
    await expect(page.getByRole('alert')).toBeFocused()
    await page.reload()
    await expect(page).toHaveURL('/')
  })
}

test('S5b: expired reset has the same invalid message and preserves the password', async ({
  page,
}) => {
  await page.goto(await resetLink('expired'))
  expect((await submitReset(page)).status()).toBe(400)
  await expect(page.getByRole('alert')).toHaveAttribute(
    'data-message-key',
    'auth.reset_token_invalid',
  )
  await expect(page.getByRole('alert')).toBeFocused()
  await page.reload()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Вход в SQLplus',
  )
  expect(
    (
      await page.request.post('/api/v1/auth/login', {
        data: { login: 'acc_reset_expired', password: oldPassword },
      })
    ).status(),
  ).toBe(200)
})
