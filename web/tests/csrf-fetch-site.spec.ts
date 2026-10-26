import { expect, test } from '@playwright/test'
import { login } from './authoring-helpers'

// Review 2026-10-24, finding 9: the session cookie is SameSite=Lax, so a link
// on another site to GET /api/v1/auth/csrf carries it. The API no longer
// rotates the token for such a navigation, and the open tab keeps writing.
// 127.0.0.1 is another site than localhost; the preview listens on localhost
// only, so a route serves the page there.
test('a cross-site link to /auth/csrf leaves the token of the open tab', async ({
  page,
  context,
  baseURL,
}) => {
  const app = new URL(baseURL!)
  test.skip(app.hostname !== 'localhost', 'needs localhost as the app host')
  const signedIn = page.waitForResponse('**/api/v1/auth/login')
  await login(page, 'acc_author')
  const token = (await (await signedIn).json()).csrf_token as string
  const me = await (await page.request.get('/api/v1/auth/me')).json()

  const other = new URL('/login', app)
  other.hostname = '127.0.0.1'
  const target = new URL('/api/v1/auth/csrf', app).href
  const attacker = await context.newPage()
  await attacker.route(`${other.origin}/**`, (route) =>
    route.fulfill({
      contentType: 'text/html',
      body: `<a id="csrf-link" href="${target}">csrf</a>`,
    }),
  )
  await attacker.goto(other.href)
  // The navigation leaves the page unintercepted, as a real one does.
  await attacker.unrouteAll()
  const navigation = attacker.waitForResponse(target)
  await attacker.locator('#csrf-link').click()
  const response = await navigation
  // 403, not 401: the Lax cookie went along and the session stage passed.
  expect(response.status()).toBe(403)
  expect((await response.request().allHeaders())['sec-fetch-site']).toBe(
    'cross-site',
  )
  expect((await response.json()).error_class).toBe('csrf')
  await attacker.close()

  const logout = page.waitForResponse('**/api/v1/auth/logout')
  await page.getByRole('button', { name: me.display_name, exact: true }).click()
  await page.getByRole('menuitem', { name: 'Выйти', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Выйти', exact: true })
    .click()
  const loggedOut = await logout
  // The token from login, not a new one fetched after the attack.
  expect(loggedOut.request().headers()['x-csrf-token']).toBe(token)
  expect(loggedOut.status()).toBe(204)
  await expect(page).toHaveURL('/login')
})
