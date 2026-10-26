import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

const password = 'SQLplus-browser-fixture-2026'
async function login(page: Page, user = 'acc_author') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(user)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}
async function create(page: Page) {
  await login(page)
  const slug = `s7a4_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
  await page.goto('/authoring/new')
  await page
    .getByLabel('Источник данных', { exact: true })
    .selectOption({ label: 'northwind' })
  await page.getByLabel('Slug', { exact: true }).fill(slug)
  await page.getByLabel('Название', { exact: true }).fill(`Яя S7a4 ${slug}`)
  await page.getByLabel('Папка (необязательно)', { exact: true }).fill('S7a4')
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  await expect(page).toHaveURL(`/authoring/${slug}`)
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill('SELECT order_id AS id FROM orders')
  await page.getByRole('button', { name: 'Предпросмотр', exact: true }).click()
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
  ).toBeVisible()
  return slug
}
async function confirm(page: Page, name: string) {
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name, exact: true }).click()
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .click()
}
async function sorted(page: Page) {
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  const row = page.getByRole('row', { name: /^id / })
  await row.getByLabel('Ключ', { exact: true }).check()
  await row.getByLabel('Сортировка', { exact: true }).check()
  await page
    .getByRole('button', { name: 'Добавить сортировку', exact: true })
    .click()
  await page
    .getByRole('group', { name: 'Сортировка 1', exact: true })
    .getByLabel('Tie-breaker', { exact: true })
    .check()
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(
    page.getByRole('status').filter({ hasText: /сохранена/ }),
  ).toBeVisible()
}
async function history(page: Page, slug: string) {
  const response = await page.request.get(`/api/v1/reports/${slug}/history`)
  expect(response.status()).toBe(200)
  return response.json()
}

test('seal without total sort is refused and focuses sort; no revision', async ({
  page,
}) => {
  const slug = await create(page)
  await confirm(page, 'Seal')
  await expect(
    page.locator('[data-message-key="seal.sort_contract_required"]'),
  ).toBeVisible()
  await expect(
    page
      .getByRole('row', { name: /^id / })
      .getByLabel('Сортировка', { exact: true }),
  ).toBeFocused()
  await expect(
    page.getByRole('button', { name: 'Добавить сортировку', exact: true }),
  ).toBeDisabled()
  expect((await history(page, slug)).items).toEqual([])
})

test('seal with a sortable column but empty contract focuses add sort; no revision', async ({
  page,
}) => {
  const slug = await create(page)
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await page
    .getByRole('row', { name: /^id / })
    .getByLabel('Сортировка', { exact: true })
    .check()
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(
    page.getByRole('status').filter({ hasText: /сохранена/ }),
  ).toBeVisible()
  await confirm(page, 'Seal')
  await expect(
    page.locator('[data-message-key="seal.sort_contract_required"]'),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Добавить сортировку', exact: true }),
  ).toBeFocused()
  expect((await history(page, slug)).items).toEqual([])
})

test('preview, sort, seal replay, publish, viewer grid, retire', async ({
  page,
  browser,
}) => {
  const slug = await create(page)
  await sorted(page)
  const responses: import('@playwright/test').Response[] = []
  page.on('response', (r) => {
    if (r.url().endsWith(`/${slug}/seal`)) responses.push(r)
  })
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .dblclick()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Seal ▾', exact: true }),
  ).toBeFocused()
  expect(responses).toHaveLength(1)
  const first = responses[0]!
  expect(first.status()).toBe(201)
  const revision = await first.json()
  const headers = first.request().headers()
  const replay = await page.request.post(`/api/v1/reports/${slug}/seal`, {
    headers,
    data: first.request().postDataJSON(),
  })
  expect(replay.status()).toBe(201)
  expect((await replay.json()).revision_id).toBe(revision.revision_id)
  expect((await history(page, slug)).items).toHaveLength(1)
  const publication = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/${slug}/publish`) && r.request().method() === 'POST',
  )
  await confirm(page, 'Publish')
  await expect(page.getByText(/Статус: published/)).toBeVisible()
  const published = await publication
  expect(published.status()).toBe(200)
  const publicationReplay = await page.request.post(
    `/api/v1/reports/${slug}/publish`,
    {
      headers: published.request().headers(),
      data: published.request().postDataJSON(),
    },
  )
  expect(publicationReplay.status()).toBe(200)
  expect((await publicationReplay.json()).event_id).toBe(
    (await published.json()).event_id,
  )
  expect((await history(page, slug)).items[0].publication_events).toHaveLength(
    1,
  )
  await expect(
    page.getByRole('link', { name: 'Открыть отчёт', exact: true }),
  ).toHaveAttribute('href', `/r/${slug}`)
  const principals = await (
    await page.request.get(
      `/api/v1/reports/${slug}/acl/principals?search=acc_viewer`,
    )
  ).json()
  const viewer = principals.items.find(
    (p: { login: string }) => p.login === 'acc_viewer',
  )
  const acl = await (
    await page.request.get(`/api/v1/reports/${slug}/acl`)
  ).json()
  const grant = await page.request.put(`/api/v1/reports/${slug}/acl`, {
    headers: { 'x-csrf-token': headers['x-csrf-token']! },
    data: {
      entries: [
        ...acl.entries,
        {
          role: null,
          user_id: viewer.user_id,
          can_view: true,
          can_view_pii: false,
          can_export: false,
          can_edit: false,
          can_publish: false,
          can_manage_acl: false,
        },
      ],
    },
  })
  expect(grant.status()).toBe(200)
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    const view = await context.newPage()
    await login(view, 'acc_viewer')
    await view.goto(`/?folder=S7a4&search=${slug}`)
    await expect(
      view.getByRole('link', { name: `Яя S7a4 ${slug}`, exact: true }),
    ).toBeVisible()
    const catalog = await view.request.get(
      `/api/v1/reports?folder=S7a4&search=${slug}`,
    )
    expect(
      (await catalog.json()).items.map((r: { slug: string }) => r.slug),
    ).toContain(slug)
    await view.goto(`/r/${slug}`)
    await expect(view.locator('.ag-row[row-id="0"]')).toBeVisible()
    await confirm(page, 'Retire')
    await expect(page.getByText(/Статус: retired/)).toBeVisible()
    expect(
      (
        await (
          await view.request.get(`/api/v1/reports?folder=S7a4&search=${slug}`)
        ).json()
      ).items,
    ).toEqual([])
  } finally {
    await context.close()
  }
})

test('concurrent retire refreshes status without opening confirmation or sending retire', async ({
  page,
}) => {
  const slug = await create(page)
  await sorted(page)
  await confirm(page, 'Seal')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const publication = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/${slug}/publish`) && r.request().method() === 'POST',
  )
  await confirm(page, 'Publish')
  await expect(page.getByText(/Статус: published/)).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Seal ▾', exact: true }),
  ).toBeEnabled()
  const published = await publication
  expect(published.status()).toBe(200)
  const result = await published.json()
  const retired = await page.request.post(`/api/v1/reports/${slug}/retire`, {
    headers: {
      'x-csrf-token': published.request().headers()['x-csrf-token']!,
      'Idempotency-Key': `concurrent-retire-${slug}`,
    },
    data: { revision_id: result.revision_id },
  })
  expect(retired.status()).toBe(200)
  let retireRequests = 0
  page.on('request', (request) => {
    if (
      request.url().endsWith(`/${slug}/retire`) &&
      request.method() === 'POST'
    ) {
      retireRequests++
    }
  })
  await expect(page.getByText(/Статус: published/)).toBeVisible()
  const trigger = page.getByRole('button', { name: 'Seal ▾', exact: true })
  await trigger.click()
  const retire = page.getByRole('menuitem', { name: 'Retire', exact: true })
  await expect(retire).toBeEnabled()
  await retire.click()
  await expect(
    page.getByRole('status').filter({
      hasText: 'Опубликованной ревизии нет: отчёт уже снят с публикации.',
    }),
  ).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(
    page.getByText(/Статус: retired · Опубликованная ревизия: —/),
  ).toBeVisible()
  await expect(trigger).toBeFocused()
  expect(retireRequests).toBe(0)
  const items = (await history(page, slug)).items
  expect(items).toHaveLength(1)
  expect(items[0].publication_events).toHaveLength(2)
})

test('can_edit alone disables publish and forced API refuses without event', async ({
  page,
}) => {
  const slug = await create(page)
  await sorted(page)
  const sealed = page.waitForResponse(
    (r) => r.url().endsWith(`/${slug}/seal`) && r.request().method() === 'POST',
  )
  await confirm(page, 'Seal')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const revision = (await history(page, slug)).items[0].revision
  const csrf = (await sealed).request().headers()['x-csrf-token']!
  const acl = await (
    await page.request.get(`/api/v1/reports/${slug}/acl`)
  ).json()
  const change = await page.request.put(`/api/v1/reports/${slug}/acl`, {
    headers: { 'x-csrf-token': csrf },
    data: {
      entries: acl.entries.map((e: object) => ({ ...e, can_publish: false })),
    },
  })
  expect(change.status()).toBe(200)
  const denied = await page.request.post(`/api/v1/reports/${slug}/publish`, {
    headers: { 'x-csrf-token': csrf, 'Idempotency-Key': `denied-${slug}` },
    data: { revision_id: revision.revision_id },
  })
  expect(denied.status()).toBe(403)
  expect((await denied.json()).error_class).toBe('denied')
  expect((await history(page, slug)).items[0].publication_events).toEqual([])
  await page.reload()
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await expect(
    page.getByRole('menuitem', { name: 'Publish', exact: true }),
  ).toBeDisabled()
})

for (const theme of ['light', 'dark']) {
  test(`Seal menu and dialog ${theme}: WCAG, trap and return focus`, async ({
    page,
  }) => {
    await create(page)
    await page.getByLabel('Тема', { exact: true }).selectOption(theme)
    await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
    const tags = [
      'wcag2a',
      'wcag2aa',
      'wcag21a',
      'wcag21aa',
      'wcag22a',
      'wcag22aa',
    ]
    const trigger = page.getByRole('button', { name: 'Seal ▾', exact: true })
    // Open non-modal menu. axe reports aria-controls of a popup trigger as
    // "needs review" whether or not the id resolves (ACCEPTANCE UI-8 step 5):
    // the test resolves the reference itself. Nothing else is accepted.
    const auditMenu = async () => {
      const result = await new AxeBuilder({ page }).withTags(tags).analyze()
      expect(result.violations).toEqual([])
      if (result.incomplete.length === 0) return
      expect(result.incomplete.map((rule) => rule.id)).toEqual([
        'aria-valid-attr-value',
      ])
      const nodes = result.incomplete[0]!.nodes
      expect(nodes).toHaveLength(1)
      const node = nodes[0]!
      expect([...node.any, ...node.none]).toEqual([])
      expect(node.all.map((check) => check.id)).toEqual([
        'aria-valid-attr-value',
      ])
      await expect(trigger).toHaveAttribute('aria-expanded', 'true')
      const controls = await trigger.getAttribute('aria-controls')
      if (!controls) throw new Error('Open Seal trigger has no aria-controls')
      expect(node.all[0]!.data).toEqual({
        messageKey: 'controlsWithinPopup',
        needsReview: `aria-controls="${controls}"`,
      })
      expect(node.target).toHaveLength(1)
      const selector = node.target[0]
      if (typeof selector !== 'string')
        throw new Error('Menu review requires a single document selector')
      expect(
        await trigger.evaluate(
          (element, reported) => element === document.querySelector(reported),
          selector,
        ),
      ).toBe(true)
      const menu = page.getByRole('menu')
      await expect(menu).toHaveCount(1)
      await expect(menu).toBeVisible()
      await expect(menu).toHaveAttribute('id', controls)
      expect(
        await page.evaluate(
          (id) =>
            [...document.querySelectorAll('[id]')].filter(
              (element) => element.id === id,
            ).length,
          controls,
        ),
      ).toBe(1)
    }
    // Open modal dialog. Two results need the review of UI-8 step 5:
    // aria-hidden-focus (axe cannot see the focus trap) and color-contrast of
    // wrapped text whose lines lie over different page elements under the
    // dialog. Any other rule, check or reason fails.
    const auditDialog = async () => {
      const dialog = page.getByRole('dialog')
      await expect(dialog).toBeVisible()
      await expect(dialog.locator(':focus')).toBeVisible()
      const result = await new AxeBuilder({ page }).withTags(tags).analyze()
      expect(result.violations).toEqual([])
      // One frame; a nested array is a path through open shadow roots.
      const locate = (target: (string | string[])[]) => {
        expect(target).toHaveLength(1)
        const [first, ...rest] = [target[0]!].flat()
        return rest.reduce(
          (scope, part) => scope.locator(part),
          page.locator(first!),
        )
      }
      const reported = [] as ReturnType<typeof locate>[]
      const doubted = [] as string[]
      for (const rule of result.incomplete) {
        expect(['aria-hidden-focus', 'color-contrast']).toContain(rule.id)
        for (const node of rule.nodes) {
          const checks = [...node.any, ...node.all, ...node.none]
          if (rule.id === 'aria-hidden-focus') {
            expect(checks.map((check) => check.id)).toEqual([
              'focusable-modal-open',
            ])
            // Radix hides the page around its live regions piece by piece and
            // marks every piece; none of them is inside the dialog.
            const region = locate(node.target)
            await expect(region).toHaveAttribute('aria-hidden', 'true')
            await expect(region).toHaveAttribute('data-aria-hidden', 'true')
            expect(
              await region.evaluate(
                (element) => element.closest('[role="dialog"]') === null,
              ),
            ).toBe(true)
            const related = checks[0]!.relatedNodes ?? []
            expect(related.length).toBeGreaterThan(0)
            reported.push(region, ...related.map((item) => locate(item.target)))
          } else {
            expect(checks.map((check) => check.id)).toEqual(['color-contrast'])
            expect(checks[0]!.data).toMatchObject({
              messageKey: 'elmPartiallyObscuring',
            })
            expect(node.target).toHaveLength(1)
            const selector = node.target[0]
            if (typeof selector !== 'string')
              throw new Error(
                'Contrast review requires a single document selector',
              )
            await expect(dialog.locator(selector)).toHaveCount(1)
            doubted.push(selector)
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
      for (const target of reported) {
        await target.evaluate((element) => {
          if (!(element instanceof HTMLElement))
            throw new Error('Modal review requires an HTML element')
          element.focus()
        })
        await expect(dialog.locator(':focus')).toBeVisible()
      }
      if (doubted.length === 0) return
      // The dialog surface is opaque, so the page under it cannot change the
      // contrast of the dialog text. With that page hidden axe measures every
      // text node of the dialog, including the ones it had doubts about.
      expect(
        await dialog.evaluate((element) => {
          const style = getComputedStyle(element)
          const canvas = document.createElement('canvas')
          canvas.width = 1
          canvas.height = 1
          const context = canvas.getContext('2d')
          if (!context) throw new Error('2D canvas is unavailable')
          context.fillStyle = 'rgba(0, 0, 0, 0)'
          context.fillStyle = style.backgroundColor
          context.fillRect(0, 0, 1, 1)
          return (
            style.opacity === '1' &&
            style.backgroundImage === 'none' &&
            context.getImageData(0, 0, 1, 1).data[3] === 255
          )
        }),
      ).toBe(true)
      const root = page.locator('#root')
      await root.evaluate((element) => {
        element.style.visibility = 'hidden'
      })
      const scoped = await new AxeBuilder({ page })
        .include('[role="dialog"]')
        .withTags(tags)
        .analyze()
        .finally(() =>
          root.evaluate((element) => {
            element.style.visibility = ''
          }),
        )
      expect(scoped.violations).toEqual([])
      expect(scoped.incomplete).toEqual([])
      const measured = (
        scoped.passes.find((rule) => rule.id === 'color-contrast')?.nodes ?? []
      ).flatMap((node) => node.target.flat())
      for (const selector of doubted)
        expect(
          await dialog
            .locator(selector)
            .evaluate(
              (element, selectors) =>
                selectors.some(
                  (item) => document.querySelector(item) === element,
                ),
              measured,
            ),
        ).toBe(true)
    }
    await auditMenu()
    await page.keyboard.press('Home')
    await expect(
      page.getByRole('menuitem', { name: 'Seal', exact: true }),
    ).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(
      page.getByRole('menuitem', { name: 'Publish', exact: true }),
    ).toBeFocused()
    await page.keyboard.press('ArrowUp')
    await expect(
      page.getByRole('menuitem', { name: 'Seal', exact: true }),
    ).toBeFocused()
    const retire = page.getByRole('menuitem', { name: 'Retire', exact: true })
    await expect(retire).toBeDisabled()
    await expect(retire).toHaveAttribute('title', 'Нет опубликованной ревизии')
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
    await expect(
      page.getByRole('button', { name: 'Seal ▾', exact: true }),
    ).toBeFocused()
    await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await expect(dialog.locator(':focus')).toBeVisible()
    const tabStops = await dialog
      .locator(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]',
      )
      .count()
    for (const key of ['Tab', 'Shift+Tab']) {
      for (let i = 0; i <= tabStops; i++) {
        await page.keyboard.press(key)
        await expect(dialog.locator(':focus')).toBeVisible()
      }
    }
    await auditDialog()
    await page
      .getByRole('dialog')
      .getByRole('button', { name: 'Отмена', exact: true })
      .click()
    await expect(
      page.getByRole('button', { name: 'Seal ▾', exact: true }),
    ).toBeFocused()
  })
}

test('transport retry reuses Seal key/body and creates one revision', async ({
  page,
}) => {
  const slug = await create(page)
  await sorted(page)
  const attempts: { key: string; body: unknown; csrf: string }[] = []
  let committed: string | undefined
  await page.route(`**/reports/${slug}/seal`, async (route) => {
    attempts.push({
      key: route.request().headers()['idempotency-key']!,
      csrf: route.request().headers()['x-csrf-token']!,
      body: route.request().postDataJSON(),
    })
    const response = await route.fetch()
    expect(response.status()).toBe(201)
    const revision = await response.json()
    if (attempts.length === 1) {
      committed = revision.revision_id
      await route.abort('connectionfailed')
    } else {
      expect(revision.revision_id).toBe(committed)
      await route.fulfill({ response })
    }
  })
  await confirm(page, 'Seal')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(attempts).toHaveLength(2)
  expect(attempts[1]).toEqual(attempts[0])
  expect((await history(page, slug)).items).toHaveLength(1)
  const conflict = await page.request.post(`/api/v1/reports/${slug}/seal`, {
    headers: {
      'x-csrf-token': attempts[0]!.csrf,
      'Idempotency-Key': attempts[0]!.key,
    },
    data: { ...(attempts[0]!.body as object), note: 'Другой body' },
  })
  expect(conflict.status()).toBe(409)
  expect((await conflict.json()).error_class).toBe('idempotency_conflict')
})

test('rights revoked after confirmation opens: honest denied without publication', async ({
  page,
}) => {
  const slug = await create(page)
  await sorted(page)
  const sealed = page.waitForResponse(
    (r) => r.url().endsWith(`/${slug}/seal`) && r.request().method() === 'POST',
  )
  await confirm(page, 'Seal')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Publish', exact: true }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  const csrf = (await sealed).request().headers()['x-csrf-token']!
  const acl = await (
    await page.request.get(`/api/v1/reports/${slug}/acl`)
  ).json()
  const change = await page.request.put(`/api/v1/reports/${slug}/acl`, {
    headers: { 'x-csrf-token': csrf },
    data: {
      entries: acl.entries.map((e: object) => ({ ...e, can_publish: false })),
    },
  })
  expect(change.status()).toBe(200)
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .click()
  await expect(page.locator('[data-message-key="run.denied"]')).toBeVisible()
  await expect(page.getByText(/Статус: draft/)).toBeVisible()
  expect((await history(page, slug)).items[0].publication_events).toEqual([])
})

// Review 2026-10-24, finding 6: the publish 409 names only reports the
// publisher sees. With none named, the editor asks to check no list.
test('a publish 409 that names no visible report has its own message', async ({
  page,
}) => {
  const slug = await create(page)
  await sorted(page)
  await confirm(page, 'Seal')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const answers = [
    [],
    [
      { report_slug: 'orders_x', trigger_column: 'id' },
      { report_slug: '<b>x</b>', trigger_column: 'id' },
    ],
  ]
  await page.route(`**/reports/${slug}/publish`, (route) =>
    route.fulfill({
      status: 409,
      contentType: 'application/json; charset=utf-8',
      body: JSON.stringify({
        error_class: 'conflict',
        message: 'Конфликт',
        details: {
          message_key: 'publication.incompatible_contract',
          links: answers.shift(),
        },
        trace_id: '018f47e2-6d2c-7a70-8d6b-1dc93f124001',
      }),
    }),
  )
  const list = page.getByRole('list', {
    name: 'Отчёты с несовместимыми контрактами',
  })
  await confirm(page, 'Publish')
  await expect(
    page.locator(
      '[data-message-key="publication.incompatible_contract_hidden"]',
    ),
  ).toHaveText(
    'Публикация отклонена: новый контракт несовместим со связями из отчётов, которые вам недоступны. Обратитесь к администратору.',
  )
  await expect(list).toHaveCount(0)
  await confirm(page, 'Publish')
  await expect(
    page.locator('[data-message-key="publication.incompatible_contract"]'),
  ).toHaveText(
    'Публикация отклонена: контракты связанных отчётов несовместимы. Проверьте перечисленные отчёты.',
  )
  await expect(list.getByRole('listitem')).toHaveText(['orders_x'])
  expect(answers).toEqual([])
  await expect(page.getByText(/Статус: draft/)).toBeVisible()
})

test('dirty Seal requires Save; absent preview refusal focuses Preview', async ({
  page,
}) => {
  const slug = await create(page)
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill('SELECT order_id AS id FROM orders WHERE order_id > 0')
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(
    page.getByRole('status').filter({ hasText: 'Сначала сохраните изменения' }),
  ).toBeVisible()
  const saved = page.waitForResponse(
    (r) => r.url().endsWith(`/${slug}/draft`) && r.request().method() === 'PUT',
  )
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  expect((await saved).status()).toBe(200)
  await expect(
    page.getByRole('status').filter({ hasText: /сохранена/ }),
  ).toBeVisible()
  await confirm(page, 'Seal')
  await expect(
    page.locator('[data-message-key="seal.preview_required"]'),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Предпросмотр', exact: true }),
  ).toBeFocused()
  expect((await history(page, slug)).items).toEqual([])
})

test('draft changed after successful Seal is loaded through conflict, never silently advances expected version', async ({
  page,
}) => {
  const slug = await create(page)
  await sorted(page)
  const winnerSql = 'SELECT order_id AS id FROM orders WHERE order_id > 10000'
  await page.route(`**/reports/${slug}/seal`, async (route) => {
    const sealed = await route.fetch()
    expect(sealed.status()).toBe(201)
    const draft = await (
      await page.request.get(`/api/v1/reports/${slug}/draft`)
    ).json()
    const body = Object.fromEntries(
      [
        'version',
        'sql_text',
        'parameters',
        'columns',
        'sort_contract',
        'visualization',
        'chart_config',
        'budget',
        'export_budget',
        'export_allowed',
        'links',
      ].map((key) => [key, draft[key]]),
    )
    const saved = await page.request.put(`/api/v1/reports/${slug}/draft`, {
      headers: { 'x-csrf-token': route.request().headers()['x-csrf-token']! },
      data: { ...body, sql_text: winnerSql },
    })
    expect(saved.status()).toBe(200)
    await route.fulfill({ response: sealed })
  })
  await confirm(page, 'Seal')
  await expect(
    page.getByRole('dialog', { name: 'Конфликт версий черновика' }),
  ).toBeVisible()
  await expect(
    page.getByLabel('SQL другой сессии', { exact: true }),
  ).toHaveValue(winnerSql)
  await page
    .getByRole('button', { name: 'Загрузить актуальную версию', exact: true })
    .click()
  await page.getByRole('tab', { name: 'Дизайн', exact: true }).click()
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText(winnerSql)
})
