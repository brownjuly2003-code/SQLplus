import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Locator, type Page } from '@playwright/test'
import { screenshotPath } from './screenshots'
import { fixtureControl, observeSlot } from './report-controls'
import { keepStreamBodies, settled, streamText } from './stream-body'
import { readRun } from '../src/lib/report-data'

const password = 'SQLplus-browser-fixture-2026'
const lines = `SELECT od.order_id AS order_id, od.product_id AS product_id,
od.quantity AS quantity FROM order_details AS od
WHERE od.order_id = COALESCE(:order_id, od.order_id)`

async function login(page: Page, user = 'acc_author') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(user)
  await page.getByLabel('Пароль', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}
async function create(page: Page, connection = 'northwind') {
  await login(page)
  const slug = `preview_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
  await page.goto('/authoring/new')
  await page
    .getByLabel('Источник данных', { exact: true })
    .selectOption({ label: connection })
  await page.getByLabel('Slug', { exact: true }).fill(slug)
  await page
    .getByLabel('Название', { exact: true })
    .fill('Проверка предпросмотра')
  await page
    .getByLabel('Папка (необязательно)', { exact: true })
    .fill('Тесты S7a2')
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  await expect(page).toHaveURL(`/authoring/${slug}`)
  return slug
}
async function sql(page: Page, value: string) {
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill(value)
}
async function parameter(page: Page, name = 'order_id', type = 'integer') {
  await page
    .getByRole('button', { name: 'Добавить параметр', exact: true })
    .click()
  const row = page.getByRole('group', { name: /Параметр \d+/ }).last()
  await row.getByLabel('Имя', { exact: true }).fill(name)
  await row.getByLabel('Тип PostgreSQL', { exact: true }).selectOption(type)
  return row
}
async function preview(page: Page, slug: string, keyboard = false) {
  const response = page.waitForResponse((r) =>
    r.url().endsWith(`/reports/${slug}/preview`),
  )
  if (keyboard) await page.keyboard.press('Control+Enter')
  else
    await page
      .getByRole('button', { name: 'Предпросмотр', exact: true })
      .click()
  return response
}
async function saved(page: Page, slug: string) {
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/draft`) &&
      r.request().method() === 'PUT',
  )
  await page.keyboard.press('Control+s')
  const result = await response
  expect(result.status()).toBe(200)
  return result
}
function body(draft: Record<string, unknown>) {
  return Object.fromEntries(
    [
      'version',
      'sql_text',
      'visualization',
      'chart_config',
      'sort_contract',
      'budget',
      'export_budget',
      'export_allowed',
      'parameters',
      'columns',
      'links',
    ].map((key) => [key, draft[key]]),
  )
}

// 1-based {line, column} of the editor caret in Unicode characters.
function readCursor(editor: Locator) {
  return editor.evaluate((el) => {
    const root = el.getRootNode() as ShadowRoot
    const selection = (
      root as unknown as { getSelection(): Selection }
    ).getSelection()
    const anchor = selection.anchorNode!
    const line = (
      anchor instanceof Element ? anchor : anchor.parentElement!
    ).closest('.cm-line')!
    const range = document.createRange()
    range.selectNodeContents(line)
    range.setEnd(anchor, selection.anchorOffset)
    return {
      line: [...el.querySelectorAll('.cm-line')].indexOf(line) + 1,
      column: [...range.toString()].length + 1,
    }
  })
}

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('ordered parameters validate and preserve precise wire values through save and reload', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, 'SELECT :amount AS amount, :order_id AS order_id')
  const first = await parameter(page, '__sqlplus_bad', 'numeric')
  await page.keyboard.press('Control+s')
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  await expect(first.getByLabel('Имя', { exact: true })).toBeFocused()
  await first.getByLabel('Имя', { exact: true }).fill('amount')
  await first
    .getByLabel('По умолчанию', { exact: true })
    .fill('9007199254740993.25')
  const second = await parameter(page)
  await second
    .getByLabel('Допустимые значения (JSON)', { exact: true })
    .fill('[10248,10249]')
  await second.getByRole('button', { name: 'Выше', exact: true }).click()
  const result = await saved(page, slug)
  const draft = await result.json()
  expect(draft.parameters.map((p: { name: string }) => p.name)).toEqual([
    'order_id',
    'amount',
  ])
  expect(draft.parameters[1]).toMatchObject({
    default_value: '9007199254740993.25',
    sensitivity: 'none',
    position: 1,
    ui_type: 'number',
  })
  await page.reload()
  await expect(
    page
      .getByRole('group', { name: 'Параметр 2', exact: true })
      .getByLabel('По умолчанию', { exact: true }),
  ).toHaveValue('9007199254740993.25')
  await page
    .getByRole('group', { name: 'Параметр 1', exact: true })
    .getByRole('button', { name: 'Удалить', exact: true })
    .click()
  expect((await (await saved(page, slug)).json()).parameters).toHaveLength(1)
})

test('save then Ctrl+Enter captures REF-3 rows and version; URL restores values; edits invalidate capture', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, lines)
  await parameter(page)
  await page
    .getByRole('form', { name: 'Параметры предпросмотра' })
    .getByLabel('order_id', { exact: true })
    .fill('10248')
  const response = await preview(page, slug, true)
  expect(response.status()).toBe(200)
  expect(response.request().postDataJSON()).toEqual({
    version: 2,
    parameters: { order_id: 10248 },
  })
  await expect(
    page
      .getByRole('region', { name: 'Предпросмотр данных' })
      .getByText('10248', { exact: true })
      .first(),
  ).toBeVisible()
  const draft = await (
    await page.request.get(`/api/v1/reports/${slug}/draft`)
  ).json()
  expect(draft.version).toBe(3)
  expect(draft.schema_fingerprint).toMatch(/^[a-f0-9]{64}$/)
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toContainText('order_id · integer')
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toContainText(draft.schema_fingerprint.slice(0, 12))
  await expect(
    page.getByRole('status').filter({ hasText: 'Версия 3' }),
  ).toBeVisible()
  await expect(page).toHaveURL(/params=/)
  await page.reload()
  await expect(
    page
      .getByRole('form', { name: 'Параметры предпросмотра' })
      .getByLabel('order_id', { exact: true }),
  ).toHaveValue('10248')
  await preview(page, slug)
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toBeVisible()
  await sql(page, lines + '\n-- updated')
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('region', { name: 'Предпросмотр данных' }),
  ).toHaveCount(0)
  await expect(
    page.locator('[data-message-key="draft.empty_columns"]'),
  ).toContainText('устарел')
  await saved(page, slug)
})

test('Ctrl+Enter inside the SQL editor runs Preview once without editing the SQL', async ({
  page,
}) => {
  const slug = await create(page)
  const typed = 'SELECT 42 AS value'
  const editor = page.getByRole('textbox', { name: 'SQL запроса', exact: true })
  await sql(page, typed)
  await editor.click()
  const runs: string[] = []
  page.on('request', (request) => {
    if (request.url().endsWith('/preview')) runs.push(request.url())
  })
  const put = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/draft`) &&
      r.request().method() === 'PUT',
  )
  const run = await preview(page, slug, true)
  const saved = await put
  expect((await run).status()).toBe(200)
  expect(saved.status()).toBe(200)
  expect(saved.request().postDataJSON().sql_text).toBe(typed)
  await expect(editor).toHaveText(typed)
  expect(
    (await (await page.request.get(`/api/v1/reports/${slug}/draft`)).json())
      .sql_text,
  ).toBe(typed)
  expect(runs).toHaveLength(1)
})

test('a capture stored in the draft survives reload without a new Preview', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, 'SELECT 1 AS value')
  expect((await preview(page, slug)).status()).toBe(200)
  const captured = page.getByRole('region', { name: 'Захваченные колонки' })
  await expect(captured).toContainText('value · integer')
  await page.reload()
  const draft = await (
    await page.request.get(`/api/v1/reports/${slug}/draft`)
  ).json()
  await expect(captured).toContainText('value · integer')
  await expect(captured).toContainText(draft.schema_fingerprint.slice(0, 12))
  await expect(
    page.locator('[data-message-key="draft.empty_columns"]'),
  ).toHaveCount(0)
  await expect(
    page.getByRole('region', { name: 'Предпросмотр данных' }),
  ).toHaveCount(0)
})

test('parser position after Cyrillic uses character coordinates; writable CTE is refused without position', async ({
  page,
}) => {
  const slug = await create(page)
  const query = 'SELECT\n  1 AS "Привет",\n  2 AS "Мир" FROM WHERE'
  await sql(page, query)
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  const response = await preview(page, slug)
  expect(response.status()).toBe(422)
  const error = await response.json()
  expect(error.details.message_key).toBe('parse_error')
  const { line, column } = error.details.position
  expect(line).toBe(3)
  await expect(page.locator('[data-message-key="parse_error"]')).toContainText(
    `строка ${line}, столбец ${column}`,
  )
  const editor = page.getByRole('textbox', { name: 'SQL запроса', exact: true })
  await expect(editor).toBeFocused()
  expect(await readCursor(editor)).toEqual({ line, column })
  await expect(page.locator('.cm-lintRange-error')).toBeVisible()
  await sql(
    page,
    'WITH d AS (DELETE FROM orders RETURNING order_id) SELECT order_id FROM d',
  )
  await editor.press('End')
  const caret = await readCursor(editor)
  expect(caret.column).toBeGreaterThan(1)
  const dml = await preview(page, slug)
  expect(dml.status()).toBe(422)
  expect((await dml.json()).details.position).toBeNull()
  await expect(
    page.locator('[data-message-key="data_modification_not_allowed"]'),
  ).toBeVisible()
  await expect(editor).toBeFocused()
  // Without a position the caret stays where the author left it.
  expect(await readCursor(editor)).toEqual(caret)
  await expect(
    page.getByRole('region', { name: 'Предпросмотр данных' }),
  ).toHaveCount(0)
})

test('client-side failures on Design do not re-run the editor loader', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, 'SELECT :order_id AS order_id')
  const url = page.url()
  const loads: string[] = []
  page.on('request', (request) => {
    if (
      request.method() === 'GET' &&
      request.url().endsWith(`/api/v1/reports/${slug}/draft`)
    )
      loads.push(request.url())
  })
  // An invalid definition is rejected by the client before any request.
  const row = await parameter(page, '__sqlplus_bad')
  await page.keyboard.press('Control+s')
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  await expect(row.getByLabel('Имя', { exact: true })).toBeFocused()
  // A preview value the client itself rejects must not send anything either.
  await row.getByLabel('Имя', { exact: true }).fill('order_id')
  const input = page
    .getByRole('form', { name: 'Параметры предпросмотра' })
    .getByLabel('order_id', { exact: true })
  await input.fill('2147483648')
  await page.keyboard.press('Control+Enter')
  await expect(
    page.locator('[data-message-key="run.invalid_parameter"]'),
  ).toContainText('order_id')
  await expect(input).toBeFocused()
  // Returning to Design while already there must not commit the same href:
  // staleTime 0 turns that navigation into a background GET draft + report.
  expect(loads).toEqual([])
  expect(page.url()).toBe(url)
})

test('invalid preview parameter identifies and focuses the field, including server refusal', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, lines)
  await parameter(page)
  const input = page
    .getByRole('form', { name: 'Параметры предпросмотра' })
    .getByLabel('order_id', { exact: true })
  await input.fill('2147483648')
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await page.keyboard.press('Control+Enter')
  await expect(
    page.locator('[data-message-key="run.invalid_parameter"]'),
  ).toContainText('order_id')
  await expect(input).toBeFocused()
  await input.fill('10248')
  await page.route(`**/reports/${slug}/preview`, (route) =>
    route.continue({
      postData: JSON.stringify({
        ...route.request().postDataJSON(),
        parameters: { order_id: 'invalid' },
      }),
    }),
  )
  // The server refusal must arrive while the Columns tab is open, so the
  // refusal handling has to return to Design without losing the params mirror.
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  expect((await preview(page, slug)).status()).toBe(400)
  await expect(
    page.locator('[data-message-key="run.invalid_parameter"]'),
  ).toContainText('order_id')
  await expect(input).toBeFocused()
  // The refusal must not roll back the params mirror written at launch.
  await expect(page).toHaveURL(/params=/)
  await expect(input).toHaveValue('10248')
})

test('a server refusal after a tab switch during the run returns to Design and focuses the field', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, lines)
  await parameter(page)
  const input = page
    .getByRole('form', { name: 'Параметры предпросмотра' })
    .getByLabel('order_id', { exact: true })
  await input.fill('10248')
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  let arrived!: () => void
  const started = new Promise<void>((resolve) => {
    arrived = resolve
  })
  await page.route(`**/reports/${slug}/preview`, async (route) => {
    arrived()
    await held
    await route.continue({
      postData: JSON.stringify({
        ...route.request().postDataJSON(),
        parameters: { order_id: 'invalid' },
      }),
    })
  })
  // Preview starts on Design; the author moves to Columns only while the
  // request is held, so the search captured at launch cannot see that tab.
  const response = preview(page, slug)
  await started
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await expect(
    page.getByRole('tab', { name: 'Колонки', exact: true }),
  ).toHaveAttribute('aria-selected', 'true')
  release()
  expect((await response).status()).toBe(400)
  await expect(
    page.locator('[data-message-key="run.invalid_parameter"]'),
  ).toContainText('order_id')
  await expect(
    page.getByRole('tab', { name: 'Дизайн', exact: true }),
  ).toHaveAttribute('aria-selected', 'true')
  await expect(input).toBeFocused()
  // The return to Design must keep the params mirror written at launch.
  await expect(page).toHaveURL(/params=/)
  await expect(input).toHaveValue('10248')
})

test('preview version race blocks save and preview until conflict reload', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, 'SELECT 1 AS value')
  await page.route(
    `**/reports/${slug}/preview`,
    async (route) => {
      const draft = await (
        await page.request.get(`/api/v1/reports/${slug}/draft`)
      ).json()
      const result = await page.request.put(`/api/v1/reports/${slug}/draft`, {
        headers: { 'x-csrf-token': route.request().headers()['x-csrf-token']! },
        data: { ...body(draft), sql_text: 'SELECT 2 AS value' },
      })
      expect(result.status()).toBe(200)
      await route.continue()
    },
    { times: 1 },
  )
  expect((await preview(page, slug)).status()).toBe(409)
  const dialog = page.getByRole('dialog')
  await expect(
    dialog.locator('[data-message-key="run.draft_conflict"]'),
  ).toBeVisible()
  await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
  // The conflict block alone carries the message, not a second StatusMessage.
  await expect(
    page.locator('[data-message-key="run.draft_conflict"]'),
  ).toHaveCount(1)
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'PUT' || r.url().endsWith('/preview'))
      writes.push(r.url())
  })
  await page.keyboard.press('Control+s')
  await page.keyboard.press('Control+Enter')
  await page.getByRole('button', { name: 'Разрешить конфликт' }).click()
  await dialog
    .getByRole('button', { name: 'Загрузить актуальную версию' })
    .click()
  expect(writes).toEqual([])
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText('SELECT 2 AS value')
  await preview(page, slug)
  await expect(
    page
      .getByRole('region', { name: 'Предпросмотр данных' })
      .getByText('2', { exact: true }),
  ).toBeVisible()
})

test('duplicate names, malformed allowed values and incompatible defaults focus the definition', async ({
  page,
}) => {
  const slug = await create(page)
  await sql(page, 'SELECT :id AS id, :other AS other')
  await parameter(page, 'id')
  const second = await parameter(page, 'id')
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await page.keyboard.press('Control+s')
  await expect(second.getByLabel('Имя', { exact: true })).toBeFocused()
  await second.getByLabel('Имя', { exact: true }).fill('other')
  const allowed = second.getByLabel('Допустимые значения (JSON)', {
    exact: true,
  })
  for (const invalid of ['{', '["bad"]', JSON.stringify(Array(1001).fill(1))]) {
    await allowed.fill(invalid)
    await page.keyboard.press('Control+s')
    await expect(allowed).toBeFocused()
  }
  await allowed.fill('[1,2]')
  const defaultValue = second.getByLabel('По умолчанию', { exact: true })
  await defaultValue.fill('3')
  await page.keyboard.press('Control+s')
  await expect(defaultValue).toBeFocused()
  await defaultValue.fill('2')
  expect(
    (await (await saved(page, slug)).json()).parameters[1].default_value,
  ).toBe(2)
})

test('author with can_edit but no connection can_use receives denied for Preview and Save', async ({
  page,
  browser,
}) => {
  const slug = await create(page)
  await sql(page, 'SELECT 1 AS value')
  const response = await saved(page, slug)
  const headers = {
    'x-csrf-token': response.request().headers()['x-csrf-token']!,
  }
  const other = await browser.newPage({ baseURL: new URL(page.url()).origin })
  try {
    await login(other, 'acc_author_noedit')
    const user = await (await other.request.get('/api/v1/auth/me')).json()
    const acl = await (
      await page.request.get(`/api/v1/reports/${slug}/acl`)
    ).json()
    const updated = await page.request.put(`/api/v1/reports/${slug}/acl`, {
      headers,
      data: {
        entries: [
          ...acl.entries,
          {
            role: null,
            user_id: user.user_id,
            can_view: true,
            can_view_pii: false,
            can_export: false,
            can_edit: true,
            can_publish: false,
            can_manage_acl: false,
          },
        ],
      },
    })
    expect(updated.status()).toBe(200)
    await other.goto(`/authoring/${slug}`)
    expect((await preview(other, slug)).status()).toBe(403)
    await expect(other.locator('[data-message-key="run.denied"]')).toBeVisible()
    await expect(
      other.getByRole('region', { name: 'Предпросмотр данных' }),
    ).toHaveCount(0)
    await sql(other, 'SELECT 2 AS value')
    const writes: string[] = []
    other.on('request', (r) => {
      if (r.url().endsWith('/preview')) writes.push(r.url())
    })
    const refused = other.waitForResponse((r) => r.request().method() === 'PUT')
    await other
      .getByRole('button', { name: 'Предпросмотр', exact: true })
      .click()
    expect((await refused).status()).toBe(403)
    await expect(
      other.getByRole('button', { name: 'Предпросмотр', exact: true }),
    ).toHaveAttribute('aria-busy', 'false')
    expect(writes).toEqual([])
  } finally {
    await other.close()
  }
})

test('PII and secret stay masked in NDJSON, DOM, React state, URL and console', async ({
  page,
}) => {
  const logs: string[] = []
  page.on('console', (message) => logs.push(message.text()))
  const slug = await create(page, 's6b_states')
  await sql(page, 'SELECT id, pii, secret FROM s7a2_sensitive')
  const response = await saved(page, slug)
  const headers = {
    'x-csrf-token': response.request().headers()['x-csrf-token']!,
  }
  const draft = await response.json()
  const columns = ['id', 'pii', 'secret'].map((name, position) => ({
    name,
    pg_type: position ? 'text' : 'integer',
    label: name,
    format: null,
    visible: true,
    sortable: false,
    is_key: false,
    is_link_trigger: false,
    sensitivity: position ? name : 'none',
    position,
  }))
  expect(
    (
      await page.request.put(`/api/v1/reports/${slug}/draft`, {
        headers,
        data: { ...body(draft), columns },
      })
    ).status(),
  ).toBe(200)
  const acl = await (
    await page.request.get(`/api/v1/reports/${slug}/acl`)
  ).json()
  expect(
    (
      await page.request.put(`/api/v1/reports/${slug}/acl`, {
        headers,
        data: {
          entries: acl.entries.map((entry: object) => ({
            ...entry,
            can_view_pii: false,
          })),
        },
      })
    ).status(),
  ).toBe(200)
  await page.reload()
  const run = await preview(page, slug)
  const ndjson = await streamText(run)
  expect(run.status()).toBe(200)
  const records = ndjson
    .trim()
    .split('\n')
    .map((line) => JSON.parse(line))
  expect(
    records[0].columns.map((column: { masked: boolean }) => column.masked),
  ).toEqual([false, true, true])
  expect(records.find((record) => record.type === 'row').values).toEqual([
    1,
    '***',
    '***',
  ])
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toBeVisible()
  await expect(
    page
      .getByRole('region', { name: 'Предпросмотр данных' })
      .getByText('***', { exact: true }),
  ).toHaveCount(2)
  const state = await page.locator('.author-page').evaluate((element) => {
    const key = Object.keys(element).find((key) =>
      key.startsWith('__reactFiber$'),
    )!
    type Fiber = { return: Fiber | null; memoizedState: unknown }
    let fiber = (element as unknown as Record<string, Fiber>)[key]!
    const states: unknown[] = []
    while (fiber) {
      states.push(fiber.memoizedState)
      fiber = fiber.return!
    }
    const seen = new Set<object>()
    return JSON.stringify(states, (_, value: unknown) => {
      if (value instanceof Node || typeof value === 'function') return undefined
      if (value && typeof value === 'object') {
        if (seen.has(value)) return undefined
        seen.add(value)
      }
      return value
    })
  })
  expect(state).toContain('***')
  for (const sentinel of ['S7A2_PII_SENTINEL', 'S7A2_SECRET_SENTINEL']) {
    for (const surface of [
      ndjson,
      await page.content(),
      state,
      page.url(),
      logs.join('\n'),
    ])
      expect(surface).not.toContain(sentinel)
  }
})

test('a terminal draft conflict after the header never captures results', async ({
  page,
}) => {
  const slug = await create(page, 's6b_states')
  await sql(page, 'SELECT 1 AS id FROM (SELECT pg_sleep(2)) AS delay')
  const response = await saved(page, slug)
  const draft = await response.json()
  const run = await preview(page, slug)
  expect(run.status()).toBe(200)
  expect(
    (
      await page.request.put(`/api/v1/reports/${slug}/draft`, {
        headers: {
          'x-csrf-token': response.request().headers()['x-csrf-token']!,
        },
        data: { ...body(draft), sql_text: 'SELECT 2 AS id' },
      })
    ).status(),
  ).toBe(200)
  const records = (await streamText(run))
    .trim()
    .split('\n')
    .map((line) => JSON.parse(line))
  expect(records[0].type).toBe('header')
  expect(records.at(-1).error.error_class).toBe('draft_conflict')
  await expect(
    page.getByRole('dialog').locator('[data-message-key="run.draft_conflict"]'),
  ).toBeVisible()
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('region', { name: 'Предпросмотр данных' }),
  ).toHaveCount(0)
})

test('empty and key warnings are distinct; timeout discards the previous capture', async ({
  page,
}) => {
  const slug = await create(page, 's6b_states')
  await sql(page, 'SELECT 1 AS id WHERE false')
  await preview(page, slug)
  await expect(page.locator('[data-message-key="run.empty"]')).toBeVisible()
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toContainText('id · integer')
  await sql(page, 'SELECT 1 AS id FROM generate_series(1, 2) AS series')
  const response = await saved(page, slug)
  const draft = await response.json()
  const headers = {
    'x-csrf-token': response.request().headers()['x-csrf-token']!,
  }
  expect(
    (
      await page.request.put(`/api/v1/reports/${slug}/draft`, {
        headers,
        data: {
          ...body(draft),
          columns: draft.columns.map((column: object) => ({
            ...column,
            is_key: true,
          })),
          budget: { timeout_ms: 1000 },
        },
      })
    ).status(),
  ).toBe(200)
  await page.reload()
  await preview(page, slug)
  await expect(
    page.locator('[data-message-key="preview.key_columns_not_unique"]'),
  ).toContainText('повторяющиеся')
  await sql(page, 'SELECT 1 AS id FROM (SELECT pg_sleep(3)) AS delay')
  const run = await preview(page, slug)
  await settled(run)
  await expect(page.locator('[data-message-key="run.timeout"]')).toBeVisible()
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('region', { name: 'Предпросмотр данных' }),
  ).toHaveCount(0)
})

test('Preview reports the real connection queue timeout', async ({
  page,
}, testInfo) => {
  const slug = await create(page, 's6b_states')
  await sql(page, 'SELECT 1 AS id')
  const response = await saved(page, slug)
  let releaseRequest!: () => void
  const heldRequest = new Promise<void>((resolve) => {
    releaseRequest = resolve
  })
  let markRequestHeld!: () => void
  const requestHeld = new Promise<void>((resolve) => {
    markRequestHeld = resolve
  })
  await page.route(`**/reports/${slug}/preview`, async (route) => {
    markRequestHeld()
    await heldRequest
    await route.continue()
  })
  const previewResponse = preview(page, slug)
  await requestHeld
  const observer = await observeSlot()
  const pending = page.request.post('/api/v1/reports/state_queue/run', {
    headers: { 'x-csrf-token': response.request().headers()['x-csrf-token']! },
    data: { parameters: { delay: '4' }, offset: 0, page_size: 100 },
  })
  try {
    const observed = await observer.occupied
    const age =
      Number(observed.sleep_elapsed_ms) +
      Date.now() -
      Number(observed.observed_at)
    expect(
      age,
      'Competing query must leave enough time for queue timeout',
    ).toBeLessThan(1500)
    releaseRequest()
    await testInfo.attach('queue-timing', {
      body: JSON.stringify({ ...observed, continued_age_ms: age }),
      contentType: 'application/json',
    })
    expect((await previewResponse).status()).toBe(503)
    await expect(
      page.locator('[data-message-key="run.queue_timeout"]'),
    ).toBeVisible()
    await expect(
      page.getByRole('region', { name: 'Предпросмотр данных' }),
    ).toHaveCount(0)
  } finally {
    releaseRequest()
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await observer.close()
    expect((await pending).status()).toBe(200)
    expect(await fixtureControl('idle')).toEqual({ active_runs: 0 })
  }
})

test('edits during Save survive and cancel chained Preview; edits during Preview never restore stale capture', async ({
  page,
}) => {
  const slug = await create(page, 's6b_states')
  await sql(page, 'SELECT :id AS id')
  await parameter(page, 'id')
  let release!: () => void
  const hold = new Promise<void>((resolve) => {
    release = resolve
  })
  let arrived!: () => void
  const started = new Promise<void>((resolve) => {
    arrived = resolve
  })
  await page.route(
    `**/reports/${slug}/draft`,
    async (route) => {
      if (route.request().method() !== 'PUT') return route.continue()
      arrived()
      await hold
      await route.continue()
    },
    { times: 1 },
  )
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.url().endsWith('/preview')) writes.push(r.url())
  })
  const saveResponse = page.waitForResponse(
    (r) => r.request().method() === 'PUT',
  )
  await page.getByRole('button', { name: 'Предпросмотр', exact: true }).click()
  await started
  try {
    await sql(page, 'SELECT :id AS id FROM (SELECT pg_sleep(2)) AS delay')
    await page
      .getByRole('group', { name: 'Параметр 1', exact: true })
      .getByLabel('По умолчанию', { exact: true })
      .fill('8')
  } finally {
    release()
  }
  expect((await saveResponse).status()).toBe(200)
  await expect(
    page.getByRole('button', { name: 'Предпросмотр', exact: true }),
  ).toHaveAttribute('aria-busy', 'false')
  expect(writes).toEqual([])
  await expect(
    page
      .getByRole('group', { name: 'Параметр 1', exact: true })
      .getByLabel('По умолчанию', { exact: true }),
  ).toHaveValue('8')
  const run = await preview(page, slug)
  await sql(page, 'SELECT :id AS id -- local edit')
  await settled(run)
  await expect(
    page.getByRole('button', { name: 'Предпросмотр', exact: true }),
  ).toHaveAttribute('aria-busy', 'false')
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toHaveText('SELECT :id AS id -- local edit')
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки' }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('region', { name: 'Предпросмотр данных' }),
  ).toHaveCount(0)
  expect((await (await saved(page, slug)).json()).sql_text).toContain(
    'local edit',
  )
})

test('Preview reader sanitizes masked cells and waits for trailer plus EOF', async () => {
  const header = {
    type: 'header',
    trace_id: '00000000-0000-4000-8000-000000000001',
    page: { offset: 0, size: 200 },
    warnings: ['preview.key_columns_not_unique'],
    columns: [
      { name: 'secret', pg_type: 'text', wire_type: 'text', masked: true },
    ],
  }
  const row = {
    type: 'row',
    index: 0,
    values: ['RAW_SENTINEL'],
    links: [],
    truncated_cells: [],
  }
  const trailer = {
    type: 'trailer',
    completeness: 'complete',
    stats: { row_count: 1, byte_count: 100, duration_ms: 1 },
    truncation_reasons: [],
    error: null,
  }
  const encode = (records: unknown[]) =>
    records.map((record) => JSON.stringify(record)).join('\n') + '\n'
  const headers = { 'Content-Type': 'application/x-ndjson' }
  for (const records of [
    [header, row],
    [header, row, trailer, row],
    [{ ...header, warnings: null }, row, trailer],
  ]) {
    await expect(
      readRun(new Response(encode(records), { headers }), 0, 200),
    ).rejects.toMatchObject({ envelope: { error_class: 'connection' } })
  }
  let finish!: ReadableStreamDefaultController<Uint8Array>
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      finish = controller
      controller.enqueue(
        new TextEncoder().encode(encode([header, row, trailer])),
      )
    },
  })
  let complete = false
  const pending = readRun(new Response(stream, { headers }), 0, 200).then(
    (value) => {
      complete = true
      return value
    },
  )
  await new Promise<void>((resolve) => setImmediate(resolve))
  expect(complete).toBe(false)
  finish.close()
  const result = await pending
  expect(result.rows[0]!.values).toEqual(['***'])
  expect(JSON.stringify(result)).not.toContain('RAW_SENTINEL')
  expect(result.warnings).toEqual(['preview.key_columns_not_unique'])
})

for (const scene of ['light', 'dark', 'mobile']) {
  test(`preview ${scene}: WCAG 2.2 and CSP`, async ({ page }, info) => {
    await page.addInitScript(() => {
      Object.assign(window, { previewCsp: [] as string[] })
      document.addEventListener('securitypolicyviolation', (e) =>
        (window as unknown as { previewCsp: string[] }).previewCsp.push(
          e.violatedDirective,
        ),
      )
    })
    const slug = await create(page)
    await page
      .getByLabel('Тема', { exact: true })
      .selectOption(scene === 'mobile' ? 'dark' : scene)
    if (scene === 'mobile')
      await page.setViewportSize({ width: 390, height: 844 })
    await sql(page, lines)
    await parameter(page)
    await preview(page, slug)
    await expect(
      page.getByRole('region', { name: 'Захваченные колонки' }),
    ).toBeVisible()
    await expect(
      page.locator('[data-message-key="run.truncated"]'),
    ).toBeVisible()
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
    const path = info.outputPath(`axe-${scene}.json`)
    await writeFile(path, JSON.stringify(result, null, 2), 'utf8')
    await info.attach(`axe-${scene}`, { path, contentType: 'application/json' })
    expect(result.violations).toEqual([])
    if (scene === 'mobile' && result.incomplete.length) {
      // Offscreen tabs need a visible contrast check after horizontal scrolling.
      expect(result.incomplete.map((item) => item.id)).toEqual([
        'color-contrast',
      ])
      for (const node of result.incomplete[0]!.nodes) {
        for (const check of [...node.any, ...node.all, ...node.none]) {
          expect(check.id).toBe('color-contrast')
          expect(check.data).toMatchObject({
            messageKey: 'elmPartiallyObscured',
          })
        }
        const selector = node.target[0] as string
        const tab = page.locator(selector)
        await expect(tab).toHaveAttribute('role', 'tab')
        expect(
          await tab.evaluate((element) => {
            const container = element.closest('[role="tablist"]')!
            return (
              container.scrollWidth > container.clientWidth &&
              element.getBoundingClientRect().right >
                container.getBoundingClientRect().right
            )
          }),
        ).toBe(true)
        await tab.scrollIntoViewIfNeeded()
        const visible = await new AxeBuilder({ page })
          .include(selector)
          .withTags([
            'wcag2a',
            'wcag2aa',
            'wcag21a',
            'wcag21aa',
            'wcag22a',
            'wcag22aa',
          ])
          .analyze()
        await info.attach('axe-visible-mobile-tab', {
          body: JSON.stringify(visible),
          contentType: 'application/json',
        })
        expect(visible.violations).toEqual([])
        expect(visible.incomplete).toEqual([])
      }
      await page
        .getByRole('tab', { name: 'Дизайн', exact: true })
        .scrollIntoViewIfNeeded()
    } else expect(result.incomplete).toEqual([])
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    expect(
      await page.evaluate(
        () => (window as unknown as { previewCsp: string[] }).previewCsp,
      ),
    ).toEqual([])
    await page.screenshot({
      path: screenshotPath(`s7a2-preview-${scene}.png`),
      fullPage: true,
    })
  })
}
