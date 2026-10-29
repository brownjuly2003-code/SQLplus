import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { screenshotPath } from './screenshots'

const password = 'SQLplus-browser-fixture-2026'

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors(), 'uncaught browser errors').toEqual([])
})

async function login(page: Page, role = 'viewer', url = '/login') {
  await page.goto(url)
  await page.getByLabel('Логин', { exact: true }).fill(`acc_${role}`)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(
    page.getByRole('button', { name: 'Найти отчёт — Ctrl+K', exact: true }),
  ).toBeVisible()
  if (new URL(page.url()).pathname === '/')
    await expect(
      page.getByRole('table', { name: 'Доступные отчёты' }),
    ).toBeVisible()
}

async function accessible(page: Page, info: TestInfo, name: string) {
  const result = await new AxeBuilder({ page })
    .withTags([
      'wcag2a',
      'wcag2aa',
      'wcag21a',
      'wcag21aa',
      'wcag22a',
      'wcag22aa',
    ])
    .analyze()
  const auditPath = info.outputPath(`axe-${name}.json`)
  await writeFile(auditPath, JSON.stringify(result, null, 2), 'utf8')
  await info.attach(`axe-${name}`, {
    path: auditPath,
    contentType: 'application/json',
  })
  expect(result.violations, `${name}: WCAG A/AA violations`).toEqual([])
  if (result.incomplete.length === 0) return
  expect(result.incomplete.map((rule) => rule.id)).toEqual([
    'aria-hidden-focus',
  ])
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.locator(':focus')).toBeVisible()
  const targets = new Set<string>()
  for (const rule of result.incomplete) {
    for (const node of rule.nodes) {
      expect([...node.any, ...node.none]).toEqual([])
      expect(node.all.map((check) => check.id)).toEqual([
        'focusable-modal-open',
      ])
      const selector = node.target[0]
      expect(node.target).toHaveLength(1)
      if (typeof selector !== 'string')
        throw new Error('Modal review requires a single document selector')
      const hidden = page.locator(selector)
      await expect(hidden).toHaveAttribute('aria-hidden', 'true')
      expect(
        await hidden.evaluate(
          (element) =>
            element.id === 'root' ||
            element.hasAttribute('data-radix-focus-guard'),
        ),
      ).toBe(true)
      const related = node.all.flatMap((check) => check.relatedNodes ?? [])
      expect(related.length).toBeGreaterThan(0)
      for (const reported of [node, ...related]) {
        expect(reported.target).toHaveLength(1)
        const target = reported.target[0]
        if (typeof target !== 'string')
          throw new Error('Modal review requires a single document selector')
        targets.add(target)
      }
    }
  }
  const tabStops = await dialog
    .locator(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]',
    )
    .count()
  for (const key of ['Tab', 'Shift+Tab']) {
    for (let index = 0; index <= tabStops; index++) {
      await page.keyboard.press(key)
      await expect(dialog.locator(':focus')).toBeVisible()
    }
  }
  for (const target of targets) {
    await page.locator(target).evaluate((element) => {
      if (!(element instanceof HTMLElement))
        throw new Error('Modal review requires an HTML element')
      element.focus()
    })
    await expect(dialog.locator(':focus')).toBeVisible()
  }
  const reviewPath = info.outputPath(`modal-focus-review-${name}.json`)
  await writeFile(
    reviewPath,
    JSON.stringify({
      rule: 'aria-hidden-focus',
      check: 'focusable-modal-open',
      targets: [...targets],
      tabPressesPerDirection: tabStops + 1,
      result: 'focus remained inside the visible modal',
    }),
    'utf8',
  )
  await info.attach(`modal-focus-review-${name}`, {
    path: reviewPath,
    contentType: 'application/json',
  })
}

test('login creates a real server session and opens the shell', async ({
  page,
}) => {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Каталог отчётов',
  )
  await expect(
    page.getByRole('button', { name: /Анна Смирнова/ }),
  ).toBeVisible()
  const cookies = await page.context().cookies()
  const session = cookies.find(
    (cookie) => cookie.name === '__Host-sqlplus_session',
  )
  expect(session).toMatchObject({
    httpOnly: true,
    secure: true,
    sameSite: 'Lax',
    path: '/',
  })
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(200)
})

test('unknown login and wrong password have the same accessible error', async ({
  page,
}) => {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page.getByLabel('Пароль', { exact: true }).fill('incorrect-password')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  const alert = page.getByRole('alert')
  await expect(alert).toContainText('Неверный логин или пароль.')
  await expect(alert).toBeFocused()
  const message = await alert.textContent()
  await page.getByLabel('Логин', { exact: true }).fill('unknown_account')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(alert).toHaveText(message!)
  await expect(page).toHaveURL('/login')
})

test('a login refused by the ingress rate limit says to wait', async ({
  page,
}) => {
  // deploy/nginx/sqlplus.conf answers HTTP 429 with its own HTML body,
  // before the API: no envelope, no trace id.
  await page.route('**/api/v1/auth/login', (route) =>
    route.fulfill({
      status: 429,
      contentType: 'text/html',
      body: '<html><body>429 Too Many Requests</body></html>',
    }),
  )
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page.getByLabel('Пароль', { exact: true }).fill('incorrect-password')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  const alert = page.getByRole('alert')
  await expect(alert).toHaveText(
    'Слишком много попыток входа с этого адреса. Подождите минуту и повторите.',
  )
  await expect(alert).toHaveAttribute('data-message-key', 'auth.rate_limited')
  await expect(alert).toBeFocused()
  await expect(page).toHaveURL('/login')
})

for (const destination of [
  'https://outside.invalid/',
  '//outside.invalid/',
  '/\\outside.invalid/',
  '/%5coutside.invalid/',
  '/login',
  '/x/../login',
]) {
  test(`unsafe or recursive redirect is rejected: ${destination}`, async ({
    page,
  }) => {
    await login(
      page,
      'viewer',
      `/login?${new URLSearchParams({ redirect: destination })}`,
    )
    await expect(page).toHaveURL('/')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(
      'Каталог отчётов',
    )
  })
}

test('a safe deep link survives login and cold reload', async ({ page }) => {
  await login(page, 'viewer', '/login?redirect=%2Fr%2Fsales_by_month_category')
  await expect(page).toHaveURL('/r/sales_by_month_category')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Продажи по месяцам и категориям',
  )
  await page.reload()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Продажи по месяцам и категориям',
  )
  await expect(page.getByRole('grid', { name: 'Данные отчёта' })).toBeVisible()
  await expect(page.locator('[row-id="0"] [col-id="month"]')).not.toHaveText(
    '—',
  )
})

test('Ctrl+K searches the real ACL-filtered catalog and restores focus', async ({
  page,
}) => {
  await login(page)
  const trigger = page.getByRole('button', { name: /Найти отчёт/ })
  await trigger.focus()
  await page.keyboard.press('Control+k')
  const search = page.getByRole('combobox', { name: 'Поиск отчётов' })
  await expect(search).toBeFocused()
  await search.fill('Закрытый')
  await expect(
    page.getByText('По вашему запросу ничего не найдено.'),
  ).toBeVisible()
  await expect(
    page.getByRole('option', { name: /Закрытый черновик/ }),
  ).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  await page.keyboard.press('Control+k')
  await search.fill('Продажи по месяцам')
  await expect(
    page.getByRole('option', { name: /Продажи по месяцам и категориям/ }),
  ).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/r/sales_by_month_category')
})

test('author palette includes editable drafts', async ({ page }) => {
  await login(page, 'author')
  await page.keyboard.press('Control+k')
  await page.getByRole('combobox', { name: 'Поиск отчётов' }).fill('Закрытый')
  await expect(
    page.getByRole('option', { name: /Закрытый черновик/ }),
  ).toBeVisible()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL('/r/private_draft')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Закрытый черновик',
  )
})

test('reload obtains an in-memory CSRF token before confirmed logout', async ({
  page,
}) => {
  await login(page)
  await expect(page).toHaveURL('/')
  await page.reload()
  await page.getByRole('button', { name: /Анна Смирнова/ }).click()
  await page.getByRole('menuitem', { name: 'Выйти', exact: true }).click()
  await expect(page.getByRole('alertdialog')).toBeVisible()
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(200)
  const csrfResponse = page.waitForResponse('**/api/v1/auth/csrf')
  const logoutRequest = page.waitForRequest('**/api/v1/auth/logout')
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Выйти', exact: true })
    .click()
  const csrf = (await (await csrfResponse).json()).csrf_token as string
  expect((await logoutRequest).headers()['x-csrf-token']).toBe(csrf)
  await expect(page).toHaveURL('/login')
  expect((await page.request.get('/api/v1/auth/me')).status()).toBe(401)
  const storage = await page.evaluate(() =>
    JSON.stringify({
      local: { ...localStorage },
      session: { ...sessionStorage },
    }),
  )
  expect(storage).not.toContain(csrf)
  expect(await page.context().cookies()).not.toEqual(
    expect.arrayContaining([
      expect.objectContaining({ name: '__Host-sqlplus_session' }),
    ]),
  )
})

test('logout-all invalidates a second real browser session', async ({
  page,
  browser,
}) => {
  const other = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  try {
    await login(page)
    expect(
      (
        await other.request.post('/api/v1/auth/login', {
          data: { login: 'acc_viewer', password },
        })
      ).status(),
    ).toBe(200)
    await page.getByRole('button', { name: /Анна Смирнова/ }).click()
    await page
      .getByRole('menuitem', { name: 'Выйти на всех устройствах' })
      .click()
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Выйти на всех устройствах' })
      .click()
    await expect(page).toHaveURL('/login')
    expect((await other.request.get('/api/v1/auth/me')).status()).toBe(401)
  } finally {
    await other.close()
  }
})

test('a protected 401 clears the previous principal and cached palette', async ({
  page,
}) => {
  await login(page, 'author')
  await page.keyboard.press('Control+k')
  await page.getByRole('combobox', { name: 'Поиск отчётов' }).fill('Закрытый')
  await expect(
    page.getByRole('option', { name: /Закрытый черновик/ }),
  ).toBeVisible()
  await page.keyboard.press('Escape')
  const csrf = (await (await page.request.get('/api/v1/auth/csrf')).json())
    .csrf_token as string
  expect(
    (
      await page.request.post('/api/v1/auth/logout', {
        headers: { 'X-CSRF-Token': csrf },
      })
    ).status(),
  ).toBe(204)
  await page.keyboard.press('Control+k')
  await expect(page).toHaveURL(/\/login\?redirect=/)
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
  await page.keyboard.press('Control+k')
  await page.getByRole('combobox', { name: 'Поиск отчётов' }).fill('Закрытый')
  await expect(
    page.getByText('По вашему запросу ничего не найдено.'),
  ).toBeVisible()
})

test('light, dark and live system theme persist across reloads', async ({
  page,
}) => {
  await login(page)
  const theme = page.getByLabel('Тема', { exact: true })
  await theme.selectOption('dark')
  await expect(page.locator('html')).toHaveClass('dark')
  await page.reload()
  await expect(theme).toHaveValue('dark')
  await expect(page.locator('html')).toHaveClass('dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await theme.selectOption('system')
  await expect(page.locator('html')).toHaveClass('light')
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect(page.locator('html')).toHaveClass('dark')
  await theme.selectOption('light')
  await expect(page.locator('html')).toHaveClass('light')
  expect(await page.evaluate(() => localStorage.getItem('sqlplus-theme'))).toBe(
    'light',
  )
})

test('narrow shell uses a keyboard-accessible navigation sheet', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await expect(
    page.getByRole('button', { name: /Анна Смирнова/ }),
  ).toBeVisible()
  const trigger = page.getByRole('button', { name: 'Открыть навигацию' })
  await trigger.click()
  const sheet = page.getByRole('dialog', { name: 'Навигация' })
  await expect(sheet).toBeVisible()
  await expect(
    sheet.getByRole('link', { name: 'Каталог', exact: true }),
  ).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  )
  expect(overflow).toBe(false)
  await expect(page.getByRole('main')).toHaveCount(1)
  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({
    path: screenshotPath('s5b-catalog-mobile.png'),
    fullPage: true,
  })
})

test('403, API denied, malformed slug and 404 have a focused result page', async ({
  page,
}) => {
  await login(page)
  await page.goto('/admin/users')
  await expect(page).toHaveURL('/403')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Недостаточно прав',
  )
  await expect(page.getByRole('heading', { level: 1 })).toBeFocused()
  await page.goto('/r/private_draft')
  await expect(page).toHaveURL('/403')
  await page.goto('/r/not.exists')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Страница не найдена',
  )
  // A viewer cannot tell an unknown slug from a draft it may not open.
  await page.goto('/r/s12_missing_report')
  await expect(page).toHaveURL('/403')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Недостаточно прав',
  )
  await page.goto('/unknown-page')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Страница не найдена',
  )
  await expect(page.getByRole('heading', { level: 1 })).toBeFocused()
  await expect(
    page.getByRole('link', { name: 'Перейти к содержимому' }),
  ).toHaveAttribute('href', '#main')
})

test('invalid URL search is explicit and can be removed', async ({ page }) => {
  await login(page)
  await page.goto('/?status=unknown')
  await expect(page.getByRole('alert')).toContainText(
    'Параметры ссылки неверны.',
  )
  await page.getByRole('link', { name: 'Открыть без параметров' }).click()
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Каталог отчётов',
  )
})

test('reset fragment is removed immediately even with an active session', async ({
  page,
}) => {
  await login(page)
  await page.goto('/login#reset_token=browser-reset-sentinel')
  await expect(page).toHaveURL('/login')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Новый пароль',
  )
  expect(
    await page.evaluate(() =>
      JSON.stringify({
        local: { ...localStorage },
        session: { ...sessionStorage },
      }),
    ),
  ).not.toContain('browser-reset-sentinel')
  await page.reload()
  await expect(page).toHaveURL('/')
})

for (const example of [
  {
    name: 'mismatch',
    password: 'valid-reset-password-2026',
    repeated: 'different-reset-password-2026',
    key: 'auth.password_mismatch',
    message: 'Пароли не совпадают.',
  },
  {
    name: 'Unicode code point length',
    password: '😊'.repeat(8),
    repeated: '😊'.repeat(8),
    key: 'auth.password_policy',
    message: 'Используйте пароль длиной от 15 до 1024 символов.',
  },
]) {
  test(`reset form validates ${example.name} before sending a request`, async ({
    page,
  }) => {
    const resetRequests: string[] = []
    page.on('request', (request) => {
      if (request.url().endsWith('/api/v1/auth/password/reset'))
        resetRequests.push(request.method())
    })
    await page.goto('/login#reset_token=browser-validation-sentinel')
    await page
      .getByLabel('Новый пароль', { exact: true })
      .fill(example.password)
    await page
      .getByLabel('Повторите пароль', { exact: true })
      .fill(example.repeated)
    await page.getByRole('button', { name: 'Сохранить пароль' }).click()
    const alert = page.getByRole('alert')
    await expect(alert).toHaveAttribute('data-message-key', example.key)
    await expect(alert).toContainText(example.message)
    await expect(alert).toBeFocused()
    expect(resetRequests).toEqual([])
  })
}

for (const theme of ['light', 'dark']) {
  for (const scene of ['login', 'shell', 'palette']) {
    test(`${scene}-${theme} has zero WCAG A/AA violations and reviewed incomplete checks`, async ({
      page,
    }, info) => {
      await page.emulateMedia({ reducedMotion: 'reduce' })
      if (scene === 'login') await page.goto('/login')
      else await login(page)
      await page.getByLabel('Тема', { exact: true }).selectOption(theme)
      await page.evaluate(() => document.fonts.ready)
      if (scene === 'palette') {
        await page.keyboard.press('Control+k')
        await expect(
          page.getByRole('option', { name: /Продажи/ }),
        ).toBeVisible()
      }
      await accessible(page, info, `${scene}-${theme}`)
      if (scene === 'shell') {
        await page.screenshot({
          path: screenshotPath(`s5b-catalog-${theme}.png`),
          fullPage: true,
        })
      }
    })
  }
}

test('mobile shell and sheet have zero WCAG A/AA violations and reviewed incomplete checks', async ({
  page,
}, info) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await page.getByLabel('Тема', { exact: true }).selectOption('dark')
  await accessible(page, info, 'mobile-shell-dark')
  await page.getByRole('button', { name: 'Открыть навигацию' }).click()
  await expect(page.getByRole('dialog', { name: 'Навигация' })).toBeVisible()
  await accessible(page, info, 'mobile-sheet-dark')
})

test('built pages enforce CSP without inline execution and send HSTS', async ({
  page,
}) => {
  const response = await page.goto('/login')
  const headers = response!.headers()
  expect(headers['content-security-policy']).toContain("script-src 'self'")
  expect(headers['content-security-policy']).toContain("style-src 'self'")
  expect(headers['content-security-policy']).not.toContain('unsafe-inline')
  if (process.env.SQLPLUS_WEB_ROOT) {
    // `sqlplus serve` sends HSTS only for an https SQLPLUS_PUBLIC_ORIGIN, as
    // the API does; the fixture's origin is http.
    expect(headers['strict-transport-security']).toBeUndefined()
  } else {
    expect(headers['strict-transport-security']).toBe('max-age=31536000')
  }
  for (const path of [
    '/',
    '/r/sales_by_month_category',
    '/authoring/new',
    '/admin/users',
  ]) {
    const response = await page.request.get(path)
    expect(response.status()).toBe(200)
    expect(response.headers()['content-security-policy']).toBe(
      headers['content-security-policy'],
    )
    expect(response.headers()['strict-transport-security']).toBe(
      headers['strict-transport-security'],
    )
  }
  await page.evaluate(() => {
    const script = document.createElement('script')
    script.textContent = 'window.sqlplusInlineProbe = true'
    document.head.append(script)
  })
  expect(await page.evaluate(() => 'sqlplusInlineProbe' in window)).toBe(false)
  const inlineStyleApplied = await page.evaluate(() => {
    const probe = document.createElement('span')
    probe.textContent = 'CSP probe'
    probe.setAttribute('style', 'color: rgb(255, 0, 1)')
    document.body.append(probe)
    const applied = getComputedStyle(probe).color === 'rgb(255, 0, 1)'
    probe.remove()
    return applied
  })
  expect(inlineStyleApplied).toBe(false)
})

// A modal Radix overlay locks the page scroll with a constructed stylesheet.
// The <style> element of react-remove-scroll was blocked by style-src: each
// open was a CSP violation and the page behind it kept scrolling (S12-WEB-01).
test('modal overlays lock the page scroll without a CSP violation', async ({
  page,
}) => {
  await page.addInitScript(() => {
    const violations: string[] = []
    Object.assign(window, { overlayCsp: violations })
    document.addEventListener('securitypolicyviolation', (event) =>
      violations.push(event.violatedDirective),
    )
  })
  await login(page)
  const locked = () =>
    page.evaluate(() => getComputedStyle(document.body).overflow === 'hidden')
  const search = page.getByRole('combobox', { name: 'Поиск отчётов' })
  expect(await locked()).toBe(false)
  await page.keyboard.press('Control+k')
  await expect(search).toBeFocused()
  expect(await locked()).toBe(true)
  await page.keyboard.press('Escape')
  await expect(search).toHaveCount(0)
  expect(await locked()).toBe(false)
  await page.getByRole('button', { name: /Анна Смирнова/ }).click()
  await page.getByRole('menuitem', { name: 'Выйти', exact: true }).click()
  await expect(page.getByRole('alertdialog')).toBeVisible()
  expect(await locked()).toBe(true)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('alertdialog')).toHaveCount(0)
  expect(await locked()).toBe(false)
  expect(
    await page.evaluate(
      () => (window as unknown as { overlayCsp: string[] }).overlayCsp,
    ),
  ).toEqual([])
})
