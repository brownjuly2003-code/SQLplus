import {
  expect,
  test,
  type Browser,
  type Locator,
  type Page,
} from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { login } from './authoring-helpers'
import { fixtureControl } from './report-controls'
import { screenshotPath } from './screenshots'

const tags = ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']

async function open(page: Page, search = '') {
  await login(page, 'acc_admin')
  await page.goto('/admin/runs' + search)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Журнал запусков',
  )
}

function table(page: Page) {
  return page.getByRole('table', { name: 'Запуски' })
}

function dataRows(page: Page) {
  return table(page).locator('tbody tr')
}

/**
 * Every row of the settled list holds the text. The previous page stays on
 * screen while a new one loads, so the check retries until no row is stale.
 */
async function everyRow(page: Page, text: string) {
  await expect(
    page.getByRole('region', {
      name: 'Журнал запусков с горизонтальной прокруткой',
    }),
  ).toHaveAttribute('aria-busy', 'false')
  await expect(dataRows(page).first()).toBeVisible()
  await expect(dataRows(page).filter({ hasNotText: text })).toHaveCount(0)
}

async function apply(page: Page) {
  await page.getByRole('button', { name: 'Применить фильтры' }).click()
}

async function traces(page: Page) {
  return dataRows(page)
    .getByRole('button', { name: /^Подробнее о запуске / })
    .evaluateAll((buttons) =>
      buttons.map((button) =>
        button.getAttribute('aria-label')!.replace('Подробнее о запуске ', ''),
      ),
    )
}

/** Runs reports as acc_viewer in a separate session and returns their traces. */
async function asViewer<T>(
  browser: Browser,
  work: (
    run: (
      slug: string,
      parameters?: object,
    ) => Promise<{
      status: number
      trace: string
    }>,
  ) => Promise<T>,
) {
  const context = await browser.newContext()
  try {
    const page = await context.newPage()
    await login(page, 'acc_viewer')
    const csrf = (await (await page.request.get('/api/v1/auth/csrf')).json())
      .csrf_token as string
    return await work(async (slug, parameters = {}) => {
      const response = await page.request.post(`/api/v1/reports/${slug}/run`, {
        headers: { 'X-CSRF-Token': csrf },
        data: { parameters, offset: 0, page_size: 100 },
      })
      await response.body()
      return {
        status: response.status(),
        trace: response.headers()['x-sqlplus-trace-id']!,
      }
    })
  } finally {
    await context.close()
  }
}

async function settle(locator: Locator) {
  await locator.evaluate(async (element) => {
    await Promise.all(
      element
        .getAnimations({ subtree: true })
        .map((animation) => animation.finished.catch(() => {})),
    )
  })
}

/**
 * Whether focus is inside the sheet. The active element is read directly:
 * Tab also reaches the inner fields of a datetime-local control, which live
 * in the browser's own shadow tree, where `:focus` does not reach.
 */
async function focusedIn(dialog: Locator) {
  return dialog.evaluate((element) => {
    const active = document.activeElement
    return (
      active !== null &&
      active !== element &&
      element.contains(active) &&
      active.getClientRects().length > 0
    )
  })
}

/**
 * Contrast of sheet text that axe could not measure: the text must be opaque
 * on the opaque sheet, unobscured at every sampled point and at least 4.5:1.
 */
async function reviewContrast(dialog: Locator, target: string) {
  const text = dialog.locator(target)
  await expect(text).toHaveCount(1)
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
      if (color[3] !== 0) throw new Error('Unexpected translucent background')
    }
    if (
      !background ||
      foreground[3] !== 255 ||
      !backgroundElement?.matches('[data-slot="sheet-content"]')
    )
      throw new Error('Expected opaque text on the sheet')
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
          if (hit !== element) throw new Error(`Text is obscured: ${target}`)
          points++
        }
      }
    }
    return {
      points,
      ratio: (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05),
    }
  })
  expect(contrast.points).toBeGreaterThanOrEqual(3)
  expect(contrast.ratio).toBeGreaterThanOrEqual(4.5)
}

/**
 * Axe with an open Radix sheet, as in admin-connections.spec.ts: the focus
 * trap check is reviewed by keyboard, and sheet text whose stack axe cannot
 * resolve (React text nodes or wrapped lines over different page content
 * behind the opaque sheet) gets a direct contrast review. Any other
 * incomplete result fails.
 */
async function auditSheet(page: Page, dialog: Locator) {
  await settle(dialog)
  const audit = await new AxeBuilder({ page }).withTags(tags).analyze()
  expect(audit.violations).toEqual([])
  const targets = new Set<string>()
  for (const rule of audit.incomplete) {
    const report = JSON.stringify(
      rule.nodes.map((node) => [
        node.target,
        node.html.slice(0, 300),
        [...node.any, ...node.all, ...node.none].map((check) => check.message),
      ]),
    )
    if (rule.id === 'color-contrast') {
      for (const node of rule.nodes) {
        expect([...node.all, ...node.none], report).toEqual([])
        expect(node.any, report).toHaveLength(1)
        expect(node.any[0]!.id, report).toBe('color-contrast')
        expect(node.any[0]!.data.messageKey, report).toBe(
          'elmPartiallyObscuring',
        )
        expect(node.target, report).toHaveLength(1)
        await reviewContrast(dialog, String(node.target[0]))
      }
      continue
    }
    expect(rule.id, report).toBe('aria-hidden-focus')
    for (const node of rule.nodes) {
      expect([...node.any, ...node.none]).toEqual([])
      expect(node.all.map((check) => check.id)).toEqual([
        'focusable-modal-open',
      ])
      expect(node.target).toHaveLength(1)
      const hidden = page.locator(String(node.target[0]))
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
      ])
        targets.add(String(reported.target[0]))
    }
  }
  const stops = await dialog
    .locator(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]',
    )
    .count()
  for (const key of ['Tab', 'Shift+Tab']) {
    for (let index = 0; index <= stops; index++) {
      await page.keyboard.press(key)
      await expect.poll(() => focusedIn(dialog)).toBe(true)
    }
  }
  for (const target of targets) {
    await page
      .locator(target)
      .evaluate((element) => (element as HTMLElement).focus())
    await expect.poll(() => focusedIn(dialog)).toBe(true)
  }
}

/** The datetime-local value of an instant in the browser's own time zone. */
async function localMinute(page: Page, instant: number) {
  return page.evaluate((value) => {
    const date = new Date(value)
    const pad = (part: number) => String(part).padStart(2, '0')
    return (
      `${date.getFullYear()}-${pad(date.getMonth() + 1)}-` +
      `${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
    )
  }, instant)
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('journal shows real success, timeout, drift and reaper outcomes', async ({
  page,
  browser,
}) => {
  const outcomes = await asViewer(browser, async (run) => {
    const first = await run('state_acl')
    expect(first.status).toBe(200)
    const timeout = await run('slow_query', { delay: '0.5' })
    expect([200, 504]).toContain(timeout.status)
    await fixtureControl('drift')
    try {
      const drift = await run('state_drift')
      expect(drift.status).toBe(409)
      return { first, timeout, drift }
    } finally {
      await fixtureControl('restore')
    }
  })
  const reaped = String((await fixtureControl('reap')).trace_id)
  await open(page)
  for (const [trace, state, detail, report, key] of [
    [outcomes.first.trace, 'Успешно', 'Полный результат', 'state_acl', null],
    [
      outcomes.timeout.trace,
      'Ошибка',
      'Превышено время выполнения',
      'slow_query',
      'run.timeout',
    ],
    [
      outcomes.drift.trace,
      'Ошибка',
      'Схема источника изменилась',
      'state_drift',
      'run.schema_drift',
    ],
    [reaped, 'Прерван', 'Прерван сервером по сроку', 'orders', null],
  ] as const) {
    await page.getByLabel('Trace ID', { exact: true }).fill(trace)
    await apply(page)
    await expect
      .poll(() => new URL(page.url()).searchParams.get('trace_id'))
      .toBe(trace)
    await expect(dataRows(page)).toHaveCount(1)
    const row = dataRows(page).first()
    await expect(row).toContainText(state)
    await expect(row).toContainText(detail)
    await expect(row).toContainText('acc_viewer')
    await expect(row).toContainText(report)
    if (key)
      await expect(row.locator(`[data-message-key="${key}"]`)).toBeVisible()
    const details = row.getByRole('button', {
      name: `Подробнее о запуске ${trace}`,
    })
    await details.click()
    const dialog = page.getByRole('dialog', {
      name: `Запуск ${trace.slice(0, 8)}`,
    })
    await expect(dialog.getByText(trace, { exact: true })).toBeVisible()
    await expect(dialog).toContainText(state)
    await expect(dialog).toContainText(detail)
    await expect(dialog).toContainText(report)
    await expect(dialog).toContainText('acc_viewer')
    await expect(dialog).not.toContainText('Выполняется')
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(details).toBeFocused()
  }
  // The reaper outcome is also reachable by its own filters.
  await page.getByLabel('Trace ID', { exact: true }).fill('')
  await page.getByLabel('Состояние', { exact: true }).selectOption('aborted')
  await page
    .getByLabel('Класс ошибки', { exact: true })
    .selectOption('deadline_reaper')
  await apply(page)
  await expect(page).not.toHaveURL(/trace_id=/)
  await expect.poll(() => traces(page)).toContain(reaped)
  await everyRow(page, 'Прерван сервером по сроку')
})

test('filters, pivots and the empty state live in the URL', async ({
  page,
}) => {
  await open(page)
  await page.getByLabel('Состояние', { exact: true }).selectOption('failed')
  await page
    .getByLabel('Класс ошибки', { exact: true })
    .selectOption('schema_drift')
  await apply(page)
  await expect(page).toHaveURL(/status=failed/)
  await expect(page).toHaveURL(/error_class=schema_drift/)
  await everyRow(page, 'Схема источника изменилась')
  await page.reload()
  await expect(page.getByLabel('Класс ошибки', { exact: true })).toHaveValue(
    'schema_drift',
  )
  const row = dataRows(page).filter({ hasText: 'orders' }).first()
  await row.getByRole('button', { name: /^Подробнее о запуске / }).click()
  const dialog = page.getByRole('dialog', { name: /^Запуск / })
  await dialog.getByRole('button', { name: 'Запуски пользователя' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(/user_id=/)
  await expect(page).toHaveURL(/status=failed/)
  await expect(
    page.getByRole('heading', { name: 'Запуски', exact: true }),
  ).toBeFocused()
  const user = page.getByRole('button', {
    name: 'Убрать фильтр «Пользователь: acc_viewer»',
  })
  await expect(user).toBeVisible()
  await everyRow(page, 'acc_viewer')
  await dataRows(page)
    .first()
    .getByRole('button', { name: /^Подробнее о запуске / })
    .click()
  await expect(
    dialog.getByRole('button', { name: 'Запуски пользователя' }),
  ).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Запуски отчёта' }).click()
  await expect(page).toHaveURL(/report_id=/)
  await expect(
    page.getByRole('button', { name: /^Убрать фильтр «Отчёт: / }),
  ).toBeVisible()
  // Applying the form keeps the object filters; an impossible pair is empty.
  await page
    .getByLabel('Полнота результата', { exact: true })
    .selectOption('truncated')
  await apply(page)
  await expect(page).toHaveURL(/completeness=truncated/)
  await expect(page).toHaveURL(/user_id=/)
  const empty = page.locator('[data-message-key="admin.empty"]')
  await expect(empty).toContainText('Записей с такими фильтрами нет.')
  await expect(table(page)).toHaveCount(0)
  await user.click()
  await expect(page).not.toHaveURL(/user_id=/)
  await expect(
    page.getByRole('heading', { name: 'Запуски', exact: true }),
  ).toBeFocused()
  await expect(page).toHaveURL(/report_id=/)
  await page.getByRole('button', { name: 'Сбросить фильтры' }).click()
  await expect(page).toHaveURL(/\/admin\/runs$/)
  await expect(dataRows(page).first()).toBeVisible()
})

test('trace and time filters are checked before a request', async ({
  page,
}) => {
  await open(page)
  await expect(dataRows(page).first()).toBeVisible()
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/admin/runs'))
      requests.push(request.url())
  })
  const trace = page.getByLabel('Trace ID', { exact: true })
  await trace.fill('not-a-trace')
  await apply(page)
  await expect(page.getByRole('alert')).toHaveText(
    'Введите trace ID полностью: 32 шестнадцатеричных символа с дефисами.',
  )
  await expect(trace).toHaveAttribute('aria-invalid', 'true')
  await trace.fill('')
  const from = page.getByLabel('Начало с', { exact: true })
  const to = page.getByLabel('Начало до', { exact: true })
  await from.fill('2026-10-02T10:00')
  await to.fill('2026-10-01T10:00')
  await apply(page)
  await expect(page.getByRole('alert')).toHaveText(
    'Конец периода раньше его начала.',
  )
  await expect(to).toHaveAttribute('aria-invalid', 'true')
  expect(requests).toEqual([])
  // A window in the future is empty; the URL carries it in UTC.
  const future = Math.ceil(Date.now() / 60_000) * 60_000 + 3_600_000
  await from.fill(await localMinute(page, future))
  await to.fill('')
  await apply(page)
  await expect(page.locator('[data-message-key="admin.empty"]')).toBeVisible()
  const search = new URL(page.url()).searchParams
  expect(search.get('started_from')).toBe(
    new Date(future).toISOString().replace('.000Z', 'Z'),
  )
  expect(search.has('started_to')).toBe(false)
  expect(requests).toHaveLength(1)
  expect(new URL(requests[0]!).searchParams.get('started_from')).toBe(
    search.get('started_from'),
  )
  await page.reload()
  await expect(page.getByLabel('Начало с', { exact: true })).toHaveValue(
    await localMinute(page, future),
  )
  // The past hour up to the future minute holds the latest runs.
  await page
    .getByLabel('Начало с', { exact: true })
    .fill(await localMinute(page, future - 2 * 3_600_000))
  await page
    .getByLabel('Начало до', { exact: true })
    .fill(await localMinute(page, future))
  await apply(page)
  await expect(page).toHaveURL(/started_to=/)
  await expect(dataRows(page).first()).toBeVisible()
})

for (const search of [
  '?status=done',
  '?user_id=0',
  '?trace_id=00000000-0000-0000-0000-00000000000G',
  '?started_from=2026-02-30T00:00:00Z',
  '?started_from=2026-10-02T00:00:00Z&started_to=2026-10-01T00:00:00Z',
  '?limit=5',
]) {
  test(`invalid journal link ${search} makes no request`, async ({ page }) => {
    await login(page, 'acc_admin')
    const requests: string[] = []
    page.on('request', (request) => {
      if (request.url().includes('/api/v1/admin/runs'))
        requests.push(request.url())
    })
    await page.goto('/admin/runs' + search)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(
      'Параметры ссылки неверны',
    )
    expect(requests).toEqual([])
  })
}

test('journal pages keep their order across reload', async ({
  page,
  browser,
}) => {
  const created = await asViewer(browser, async (run) => {
    const result: string[] = []
    for (let index = 0; index < 51; index++) {
      const outcome = await run('state_acl')
      expect(outcome.status).toBe(200)
      result.push(outcome.trace)
    }
    return result
  })
  await open(page)
  const sample = (
    await (
      await page.request.get(`/api/v1/admin/runs?trace_id=${created[0]}`)
    ).json()
  ).items[0]
  const filter = `?user_id=${sample.user_id}&report_id=${sample.report_id}`
  const all = (
    await (
      await page.request.get(`/api/v1/admin/runs${filter}&limit=100`)
    ).json()
  ).items.map((item: { trace_id: string }) => item.trace_id)
  expect(all.length).toBeGreaterThanOrEqual(51)
  expect(all).toEqual(expect.arrayContaining(created))
  await page.goto('/admin/runs' + filter)
  await expect(
    page.getByRole('button', {
      name: 'Убрать фильтр «Пользователь: acc_viewer»',
    }),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Убрать фильтр «Отчёт: state_acl»' }),
  ).toBeVisible()
  await expect(dataRows(page)).toHaveCount(50)
  expect(await traces(page)).toEqual(all.slice(0, 50))
  await page.getByRole('button', { name: 'Следующая страница' }).click()
  await expect(page).toHaveURL(/cursor=/)
  await expect(
    page.getByRole('heading', { name: 'Запуски', exact: true }),
  ).toBeFocused()
  await expect.poll(() => traces(page)).toEqual(all.slice(50, 100))
  await page.reload()
  await expect.poll(() => traces(page)).toEqual(all.slice(50, 100))
  await page.getByRole('button', { name: 'В начало списка' }).click()
  await expect(page).not.toHaveURL(/cursor=/)
  await expect.poll(() => traces(page)).toEqual(all.slice(0, 50))
})

for (const role of ['viewer', 'author']) {
  test(`${role} cannot read the journal screen or API`, async ({ page }) => {
    await login(page, `acc_${role}`)
    await expect(
      page.getByRole('link', { name: 'Администрирование' }),
    ).toHaveCount(0)
    const requests: string[] = []
    page.on('request', (request) => {
      if (request.url().includes('/api/v1/admin/runs'))
        requests.push(request.url())
    })
    await page.goto('/admin/runs?status=failed')
    await expect(page).toHaveURL('/403')
    expect(requests).toEqual([])
    const response = await page.request.get('/api/v1/admin/runs?status=bad')
    expect(response.status()).toBe(403)
    expect(await response.json()).toMatchObject({ error_class: 'denied' })
  })
}

test('journal supports keyboard, themes and a narrow viewport', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await open(page, '?status=failed')
  await expect(dataRows(page).first()).toBeVisible()
  await expect(
    page.getByRole('link', { name: 'Журнал запусков', exact: true }),
  ).toHaveAttribute('aria-current', 'page')
  for (const [theme, width] of [
    ['Светлая', 1440],
    ['Тёмная', 390],
  ] as const) {
    await page.getByLabel('Тема').selectOption({ label: theme })
    await page.setViewportSize({ width, height: 1000 })
    if (width === 390) {
      await page.getByRole('button', { name: 'Фильтры', exact: true }).click()
      const filters = page.getByRole('dialog', { name: 'Фильтры журнала' })
      await expect(filters.getByLabel('Состояние')).toHaveValue('failed')
      await auditSheet(page, filters)
      await page.keyboard.press('Escape')
      await expect(filters).toHaveCount(0)
    }
    const audit = await new AxeBuilder({ page }).withTags(tags).analyze()
    expect(audit.violations).toEqual([])
    expect(audit.incomplete).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.screenshot({
      path: screenshotPath(`s10-runs-list-${width}.png`),
      fullPage: true,
    })
    const details = dataRows(page)
      .first()
      .getByRole('button', { name: /^Подробнее о запуске / })
    await details.focus()
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('dialog', { name: /^Запуск / })
    await expect(dialog.getByText('Trace ID', { exact: true })).toBeVisible()
    await auditSheet(page, dialog)
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    // The sheet is fixed to the viewport: capture it from its top.
    await dialog.evaluate((element) => element.scrollTo({ top: 0 }))
    await page.screenshot({ path: screenshotPath(`s10-runs-${width}.png`) })
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(details).toBeFocused()
  }
})
