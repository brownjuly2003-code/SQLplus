import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { login } from './authoring-helpers'
import { screenshotPath } from './screenshots'

async function open(page: Page) {
  await login(page, 'acc_admin')
  await page.goto('/admin/connections')
  await expect(page.getByRole('table', { name: 'Подключения' })).toBeVisible()
}

async function source(page: Page) {
  const response = await page.request.get(
    '/api/v1/admin/connections?search=northwind',
  )
  expect(response.ok()).toBeTruthy()
  return (await response.json()).items.find(
    (item: { name: string }) => item.name === 'northwind',
  )
}

async function create(page: Page, name: string) {
  const target = await source(page)
  await page
    .getByRole('button', { name: 'Создать подключение', exact: true })
    .click()
  const dialog = page.getByRole('dialog')
  for (const [label, value] of Object.entries({
    Название: name,
    Хост: target.host,
    Порт: String(target.port),
    'База данных': target.dbname,
    'Пользователь БД': target.username,
  }))
    await dialog.getByLabel(label, { exact: true }).fill(value)
  await dialog.getByLabel('Хранение секрета').selectOption('env')
  await dialog
    .getByLabel('Переменная окружения', { exact: true })
    .fill('SQLPLUS_TARGET_PASSWORD_E2E')
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith('/admin/connections') && r.request().method() === 'POST',
  )
  await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
  const response = await pending
  expect(response.status()).toBe(201)
  const item = await response.json()
  expect(JSON.stringify(item)).not.toContain('SQLPLUS_TARGET_PASSWORD_E2E')
  await expect(
    page.getByRole('dialog', { name: name, exact: true }),
  ).toBeVisible()
  return item
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('connections list and detail survive reload', async ({ page }) => {
  await open(page)
  await page.getByLabel('Поиск подключений').fill('northwind')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await page.getByRole('button', { name: 'northwind', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: 'northwind', exact: true })
  await expect(dialog.getByLabel('Название', { exact: true })).toHaveValue(
    'northwind',
  )
  await expect(page).toHaveURL(/connection_id=/)
  await page.reload()
  await expect(dialog).toBeVisible()
  await expect(dialog.getByLabel('Пароль БД', { exact: true })).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Закрыть', exact: true }).click()
  await expect(page).not.toHaveURL(/connection_id=/)
  await expect(page.getByLabel('Поиск подключений')).toHaveValue('northwind')
})

test('create, test, audit, credential rotation and disable with confirmation', async ({
  page,
}) => {
  await open(page)
  const item = await create(page, 's10_connection_created')
  const dialog = page.getByRole('dialog', { name: item.name, exact: true })
  await dialog.getByRole('button', { name: 'Проверить соединение' }).click()
  await expect(dialog.getByRole('status')).toContainText(
    'Соединение установлено',
  )
  await dialog.getByRole('button', { name: 'Обновить аудит прав' }).click()
  await expect(dialog.getByText('northwind_ro', { exact: true })).toBeVisible()
  await dialog.getByLabel('Заменить секрет').check()
  await dialog.getByLabel('Хранение секрета').selectOption('env')
  await dialog
    .getByLabel('Переменная окружения', { exact: true })
    .fill('SQLPLUS_TARGET_PASSWORD_E2E')
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Подтвердить' })
    .click()
  await expect(
    dialog.getByLabel('Переменная окружения', { exact: true }),
  ).toHaveCount(0)
  await expect(dialog.getByText('Аудит ещё не выполнен')).toBeVisible()
  await dialog.getByLabel('Подключение активно').uncheck()
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Отмена', exact: true })
    .click()
  expect(
    (
      await (
        await page.request.get(
          `/api/v1/admin/connections/${item.connection_id}`,
        )
      ).json()
    ).is_active,
  ).toBe(true)
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Подтвердить' })
    .click()
  await expect(dialog.getByLabel('Подключение активно')).not.toBeChecked()
  expect(
    (
      await (
        await page.request.get(
          `/api/v1/admin/connections/${item.connection_id}`,
        )
      ).json()
    ).is_active,
  ).toBe(false)
})

test('connection ACL replacement controls author choices', async ({
  page,
  browser,
}) => {
  await open(page)
  const item = await create(page, 's10_acl_connection')
  const dialog = page.getByRole('dialog', { name: item.name, exact: true })
  await dialog
    .getByRole('button', { name: 'Права доступа', exact: true })
    .click()
  await dialog.getByRole('button', { name: 'Добавить правило' }).click()
  await dialog.getByLabel('Субъект правила 1').selectOption('author')
  await dialog.getByRole('button', { name: 'Сохранить права' }).click()
  const confirm = page.getByRole('alertdialog')
  await expect(confirm).toContainText('полностью')
  await confirm.getByRole('button', { name: 'Подтвердить' }).click()
  await expect(dialog.getByRole('status')).toContainText('Права сохранены')
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const other = await context.newPage()
    await login(other)
    let choices = await (await other.request.get('/api/v1/connections')).json()
    expect(
      choices.items.map((c: { connection_id: string }) => c.connection_id),
    ).toContain(item.connection_id)
    await dialog.getByRole('button', { name: 'Удалить правило 1' }).click()
    await dialog.getByRole('button', { name: 'Сохранить права' }).click()
    await confirm.getByRole('button', { name: 'Подтвердить' }).click()
    await expect(dialog.getByRole('status')).toContainText('Права сохранены')
    choices = await (await other.request.get('/api/v1/connections')).json()
    expect(
      choices.items.map((c: { connection_id: string }) => c.connection_id),
    ).not.toContain(item.connection_id)
  } finally {
    await context.close()
  }
})

test('create conflict clears secret; connection failures remain errors', async ({
  page,
}) => {
  await open(page)
  const target = await source(page)
  await page
    .getByRole('button', { name: 'Создать подключение', exact: true })
    .click()
  const dialog = page.getByRole('dialog')
  for (const [label, value] of Object.entries({
    Название: 'NORTHWIND',
    Хост: target.host,
    'База данных': target.dbname,
    'Пользователь БД': target.username,
    'Пароль БД': 's10-secret-sentinel',
  }))
    await dialog.getByLabel(label, { exact: true }).fill(value)
  await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  await expect(dialog.getByLabel('Пароль БД', { exact: true })).toHaveValue('')
  await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
  expect(await page.content()).not.toContain('s10-secret-sentinel')
  expect(page.url()).not.toContain('s10-secret-sentinel')
  await page.getByRole('button', { name: 'fixture', exact: true }).click()
  await dialog.getByRole('button', { name: 'Проверить соединение' }).click()
  await expect(dialog.getByRole('alert')).toBeVisible()
  await expect(
    dialog.getByText('Соединение установлено', { exact: false }),
  ).toHaveCount(0)
})

test('a remote host needs verify-full; a stored one is refused before connect', async ({
  page,
}) => {
  await open(page)
  await page
    .getByRole('button', { name: 'Создать подключение', exact: true })
    .click()
  const dialog = page.getByRole('dialog')
  for (const [label, value] of Object.entries({
    Название: 's12_remote_tls',
    Хост: 'db.example.test',
    'База данных': 'northwind',
    'Пользователь БД': 'reader',
    'Пароль БД': 's12-tls-sentinel',
  }))
    await dialog.getByLabel(label, { exact: true }).fill(value)
  const created = page.waitForResponse(
    (r) =>
      r.url().endsWith('/admin/connections') && r.request().method() === 'POST',
  )
  await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
  expect((await created).status()).toBe(400)
  const tlsRequired = dialog.locator(
    '[data-message-key="connection.tls_required"]',
  )
  await expect(tlsRequired).toContainText('verify-full')
  await expect(dialog.getByLabel('Пароль БД', { exact: true })).toHaveValue('')
  await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
  // The fixture row is stored directly with a remote host and `prefer`.
  await page.getByRole('button', { name: 'fixture', exact: true }).click()
  const tested = page.waitForResponse((r) => r.url().endsWith('/test'))
  await dialog.getByRole('button', { name: 'Проверить соединение' }).click()
  expect((await tested).status()).toBe(503)
  await expect(tlsRequired).toContainText('verify-full')
})

for (const user of ['acc_author', 'acc_viewer']) {
  test(`${user} cannot open connections`, async ({ page }) => {
    await login(page, user)
    let requests = 0
    page.on('request', (r) => {
      if (r.url().includes('/api/v1/admin/connections')) requests++
    })
    await page.goto('/admin/connections')
    await expect(page).toHaveURL('/403')
    expect(requests).toBe(0)
  })
}

test('empty and invalid filters are explicit', async ({ page }) => {
  await open(page)
  await page.getByLabel('Поиск подключений').fill('no_such_connection_s10')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page.getByRole('status')).toContainText('Подключения не найдены')
  await page.getByRole('button', { name: 'Сбросить фильтры' }).click()
  await expect(page.getByRole('table')).toBeVisible()
  await page.goto('/admin/connections?connection_id=0')
  await expect(page.getByRole('alert')).toBeVisible()
})

test('connection pagination persists and a filter change clears its cursor', async ({
  page,
}) => {
  await open(page)
  const target = await source(page)
  const csrf = await (await page.request.get('/api/v1/auth/csrf')).json()
  for (let index = 0; index < 21; index++) {
    const response = await page.request.post('/api/v1/admin/connections', {
      headers: { 'X-CSRF-Token': csrf.csrf_token },
      data: {
        name: `s10_page_${String(index).padStart(2, '0')}`,
        host: target.host,
        port: target.port,
        dbname: target.dbname,
        username: target.username,
        secret_provider: 'env',
        secret: { env_var: 'SQLPLUS_TARGET_PASSWORD_E2E' },
      },
    })
    expect(response.status()).toBe(201)
  }
  await page.getByLabel('Поиск подключений').fill('s10_page_')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(21)
  await page.getByRole('button', { name: 'Следующая страница' }).click()
  await expect(page).toHaveURL(/cursor=/)
  await expect(page.getByRole('table')).toContainText('s10_page_20')
  await page.reload()
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2)
  await page.getByRole('button', { name: 'Первая страница' }).click()
  await expect(page).not.toHaveURL(/cursor=/)
  await page.getByRole('button', { name: 'Следующая страница' }).click()
  await page.getByLabel('Поиск подключений').fill('s10_page_00')
  await page.getByLabel('Фильтр по активности').selectOption('true')
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
  await expect(page).not.toHaveURL(/cursor=/)
  await expect(page.getByRole('table').getByRole('row')).toHaveCount(2)
})

test('metadata budgets and a named user ACL persist', async ({ page }) => {
  await open(page)
  const item = await create(page, 's10_individual_connection')
  const dialog = page.getByRole('dialog', { name: item.name, exact: true })
  await dialog.getByText('Лимиты запросов', { exact: true }).click()
  await dialog.getByLabel('Строк в результате', { exact: true }).fill('123')
  await dialog.getByLabel('Одновременные запросы').fill('2')
  await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(dialog.getByRole('status')).toContainText('Изменения сохранены')
  await page.reload()
  await dialog.getByText('Лимиты запросов', { exact: true }).click()
  await expect(
    dialog.getByLabel('Строк в результате', { exact: true }),
  ).toHaveValue('123')
  await expect(dialog.getByLabel('Одновременные запросы')).toHaveValue('2')
  await dialog
    .getByRole('button', { name: 'Права доступа', exact: true })
    .click()
  await dialog.getByRole('button', { name: 'Добавить правило' }).click()
  await dialog.getByLabel('Субъект правила 1').selectOption('user')
  await dialog.getByLabel('Поиск пользователя для правила 1').fill('acc_viewer')
  await dialog
    .getByLabel('Пользователь для правила 1', { exact: true })
    .selectOption({ label: 'Анна Смирнова (acc_viewer)' })
  await dialog.getByRole('button', { name: 'Сохранить права' }).click()
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Подтвердить' })
    .click()
  await expect(dialog.getByRole('status')).toContainText('Права сохранены')
  const acl = await (
    await page.request.get(
      `/api/v1/admin/connections/${item.connection_id}/acl`,
    )
  ).json()
  expect(acl.entries).toHaveLength(1)
  expect(acl.entries[0]).toMatchObject({ role: null, can_use: true })
  expect(acl.entries[0].user_id).toMatch(/^[1-9][0-9]*$/)
})

for (const width of [1440, 390]) {
  test(`connections accessibility at ${width}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 1000 })
    if (width === 390)
      await page.addInitScript(() =>
        localStorage.setItem('sqlplus-theme', 'dark'),
      )
    await open(page)
    const listAudit = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
      .analyze()
    expect(listAudit.violations).toEqual([])
    expect(listAudit.incomplete).toEqual([])
    await page.screenshot({
      path: screenshotPath(`s10-connections-list-${width}.png`),
      fullPage: true,
    })
    await page.getByRole('button', { name: 'northwind', exact: true }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog.getByLabel('Название', { exact: true })).toHaveValue(
      'northwind',
    )
    // Audit the settled sheet, after its entrance transition and data load.
    await dialog.evaluate(async (element) => {
      await Promise.all(
        element
          .getAnimations({ subtree: true })
          .map((animation) => animation.finished.catch(() => {})),
      )
    })
    const audit = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa'])
      .analyze()
    await info.attach('axe-connections', {
      body: JSON.stringify(audit),
      contentType: 'application/json',
    })
    expect(audit.violations).toEqual([])
    // Radix focus traps require the same direct keyboard review as foundation.spec.ts.
    // Every incomplete node is checked; no rule or target is excluded from axe.
    const targets = new Set<string>()
    for (const rule of audit.incomplete) {
      if (rule.id === 'color-contrast') {
        // Axe can report different stacks behind the opaque sheet for the
        // separate React text nodes. Review only this exact incomplete case.
        expect(rule.nodes).toHaveLength(1)
        const node = rule.nodes[0]!
        expect(node.target).toEqual(['.connection-full:nth-child(9) > .muted'])
        expect([...node.all, ...node.none]).toEqual([])
        expect(node.any).toHaveLength(1)
        expect(node.any[0]!.id).toBe('color-contrast')
        expect(node.any[0]!.data.messageKey).toBe('elmPartiallyObscuring')
        const text = dialog.locator(String(node.target[0]))
        await expect(text).toHaveText(
          'Секрет настроен. Значение недоступно для чтения.',
        )
        const contrast = await text.evaluate((element) => {
          const canvas = document.createElement('canvas')
          canvas.width = canvas.height = 1
          const context = canvas.getContext('2d')!
          const rgba = (color: string) => {
            context.clearRect(0, 0, 1, 1)
            context.fillStyle = color
            context.fillRect(0, 0, 1, 1)
            return Array.from(context.getImageData(0, 0, 1, 1).data)
          }
          const foreground = rgba(getComputedStyle(element).color)
          let background: number[] | undefined
          let backgroundElement: Element | undefined
          for (
            let parent: Element | null = element;
            parent;
            parent = parent.parentElement
          ) {
            const style = getComputedStyle(parent)
            if (
              style.backgroundImage !== 'none' ||
              style.filter !== 'none' ||
              Number(style.opacity) !== 1
            )
              throw new Error(
                'Contrast needs a new review for a composited background',
              )
            const color = rgba(style.backgroundColor)
            if (color[3] === 255) {
              background = color
              backgroundElement = parent
              break
            }
            if (color[3] !== 0)
              throw new Error('Unexpected translucent background')
          }
          if (
            !background ||
            foreground[3] !== 255 ||
            !backgroundElement?.matches('.connection-sheet')
          )
            throw new Error('Expected opaque text on the connection sheet')
          const luminance = (color: number[]) => {
            const [r, g, b] = color.slice(0, 3).map((value) => {
              const channel = value / 255
              return channel <= 0.04045
                ? channel / 12.92
                : ((channel + 0.055) / 1.055) ** 2.4
            })
            return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
          }
          const fg = luminance(foreground)
          const bg = luminance(background)
          let points = 0
          for (const child of element.childNodes) {
            if (child.nodeType !== Node.TEXT_NODE || !child.textContent?.trim())
              continue
            const range = document.createRange()
            range.selectNodeContents(child)
            for (const rect of range.getClientRects()) {
              for (const fraction of [0.05, 0.5, 0.95]) {
                const hit = document.elementFromPoint(
                  rect.left + rect.width * fraction,
                  rect.top + rect.height / 2,
                )
                if (hit !== element)
                  throw new Error('The secret status text is obscured')
                points++
              }
            }
          }
          return {
            foreground,
            background,
            points,
            ratio: (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05),
          }
        })
        expect(contrast.points).toBeGreaterThanOrEqual(9)
        expect(contrast.ratio).toBeGreaterThanOrEqual(4.5)
        await info.attach('secret-status-contrast-review', {
          body: JSON.stringify(contrast),
          contentType: 'application/json',
        })
        continue
      }
      expect(rule.id).toBe('aria-hidden-focus')
      for (const node of rule.nodes) {
        expect([...node.any, ...node.none]).toEqual([])
        expect(node.all.map((check) => check.id)).toEqual([
          'focusable-modal-open',
        ])
        expect(node.target).toHaveLength(1)
        const selector = String(node.target[0])
        const hidden = page.locator(selector)
        await expect(hidden).toHaveAttribute('aria-hidden', 'true')
        expect(
          await hidden.evaluate(
            (element) =>
              element.id === 'root' ||
              element.hasAttribute('data-radix-focus-guard'),
          ),
        ).toBe(true)
        for (const reported of [
          node,
          ...node.all.flatMap((check) => check.relatedNodes ?? []),
        ]) {
          expect(reported.target).toHaveLength(1)
          targets.add(String(reported.target[0]))
        }
      }
    }
    const stops = await dialog
      .locator(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), summary, [tabindex="0"]',
      )
      .count()
    for (const key of ['Tab', 'Shift+Tab']) {
      for (let index = 0; index <= stops; index++) {
        await page.keyboard.press(key)
        await expect(dialog.locator(':focus')).toBeVisible()
      }
    }
    for (const target of targets) {
      await page
        .locator(target)
        .evaluate((element) => (element as HTMLElement).focus())
      await expect(dialog.locator(':focus')).toBeVisible()
    }
    await info.attach('axe-and-modal-focus-review', {
      body: JSON.stringify({
        audit,
        reviewed: [...targets],
        tabPressesPerDirection: stops + 1,
      }),
      contentType: 'application/json',
    })
    await dialog.getByLabel('Название', { exact: true }).focus()
    await dialog.evaluate((element) => {
      element.scrollTop = 0
    })
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.screenshot({
      path: screenshotPath(`s10-connections-${width}.png`),
      fullPage: true,
    })
    await page.keyboard.press('Escape')
    await expect(
      page.getByRole('button', { name: 'northwind', exact: true }),
    ).toBeFocused()
  })
}
