import AxeBuilder from '@axe-core/playwright'
import { randomUUID } from 'node:crypto'
import {
  expect,
  test as base,
  type APIRequestContext,
  type Locator,
  type Page,
} from '@playwright/test'
import { login, sql as typeSql } from './authoring-helpers'

type Sealed = { revision_id: string; revision_no: number }
type Draft = {
  version: number
  sql_text: string
  columns: { name: string }[]
  base_revision_id: string | null
  last_preview_at: string | null
  schema_fingerprint: string | null
} & Record<string, unknown>
type Fixture = {
  slug: string
  title: string
  path: string
  request: APIRequestContext
  draft: () => Promise<Draft>
  save: (draft: Draft) => Promise<Draft>
  seal: (
    sqlText: string,
    options?: { note?: string; label?: string },
  ) => Promise<Sealed>
  again: (note?: string) => Promise<Sealed>
  act: (action: 'publish' | 'retire', revisionId: string) => Promise<void>
  grant: (login: string, rights: Record<string, boolean>) => Promise<void>
}

const password = 'SQLplus-browser-fixture-2026'
const fields = [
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
]
// Every revision of these tests has the same two columns; only the text differs.
const query = (name: string) =>
  `SELECT 1::integer AS id,\n       '${name}'::text AS name`

const test = base.extend<{ history: Fixture }>({
  history: async ({ browser, baseURL }, use) => {
    const context = await browser.newContext({ baseURL })
    const request = context.request
    const auth = await request.post('/api/v1/auth/login', {
      data: { login: 'acc_author', password },
    })
    expect(auth.status(), 'fixture login').toBe(200)
    const headers = { 'x-csrf-token': (await auth.json()).csrf_token }
    const slug = `s7b3_${randomUUID().replaceAll('-', '')}`
    const title = `История ${slug}`
    const path = `/api/v1/reports/${slug}`
    const choices = await request.get('/api/v1/connections')
    expect(choices.status(), 'fixture connections').toBe(200)
    const connection = (await choices.json()).items.find(
      (c: { name: string }) => c.name === 'northwind',
    )
    const created = await request.post('/api/v1/reports', {
      headers,
      data: {
        slug,
        title,
        folder: 'S7b3',
        connection_id: connection.connection_id,
      },
    })
    expect(created.status(), 'fixture report').toBe(201)
    let original: unknown[] | null = null
    const draft = async (): Promise<Draft> => {
      const response = await request.get(`${path}/draft`)
      expect(response.status(), 'fixture draft').toBe(200)
      return response.json()
    }
    const save = async (value: Draft): Promise<Draft> => {
      const response = await request.put(`${path}/draft`, {
        headers,
        data: Object.fromEntries(fields.map((k) => [k, value[k]])),
      })
      expect(response.status(), `fixture save: ${await response.text()}`).toBe(
        200,
      )
      return response.json()
    }
    const capture = async (version: number) => {
      const response = await request.post(`${path}/preview`, {
        headers,
        data: { version, parameters: {} },
      })
      expect(response.status(), 'fixture preview').toBe(200)
      expect(
        JSON.parse((await response.text()).trim().split('\n').at(-1)!).error,
        'fixture preview error',
      ).toBeNull()
      const value = await draft()
      expect(value.schema_fingerprint, 'captured schema').not.toBeNull()
      return value
    }
    const post = async (action: string, data: Record<string, unknown>) =>
      request.post(`${path}/${action}`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data,
      })
    const seal: Fixture['seal'] = async (sqlText, options = {}) => {
      let value = await save({ ...(await draft()), sql_text: sqlText })
      value = await capture(value.version)
      value = await save({
        ...value,
        columns: value.columns.map((column) => ({
          ...column,
          sortable: column.name === 'id',
          is_key: column.name === 'id',
          ...(options.label && column.name === 'name'
            ? { label: options.label }
            : {}),
        })),
        sort_contract: [
          { column: 'id', direction: 'asc', nulls: 'last', tie_breaker: true },
        ],
      })
      value = await capture(value.version)
      const sealed = await post('seal', {
        version: value.version,
        note: options.note ?? null,
      })
      expect(sealed.status(), `fixture seal: ${await sealed.text()}`).toBe(201)
      return sealed.json()
    }
    // One more revision of the draft as it is: same content, a new number.
    const again: Fixture['again'] = async (note) => {
      const sealed = await post('seal', {
        version: (await draft()).version,
        note: note ?? null,
      })
      expect(
        sealed.status(),
        `fixture seal again: ${await sealed.text()}`,
      ).toBe(201)
      return sealed.json()
    }
    const act: Fixture['act'] = async (action, revisionId) => {
      const response = await post(action, { revision_id: revisionId })
      expect(
        response.status(),
        `fixture ${action}: ${await response.text()}`,
      ).toBe(200)
    }
    const grant: Fixture['grant'] = async (login, rights) => {
      const acl = await request.get(`${path}/acl`)
      expect(acl.status(), 'fixture ACL').toBe(200)
      const entries: unknown[] = (await acl.json()).entries
      original ??= entries
      const directory = await request.get(
        `${path}/acl/principals?limit=100&search=${login}`,
      )
      expect(directory.status(), 'fixture directory').toBe(200)
      const user = (await directory.json()).items.find(
        (u: { login: string }) => u.login === login,
      )
      const response = await request.put(`${path}/acl`, {
        headers,
        data: {
          entries: [
            ...entries,
            {
              role: null,
              user_id: user.user_id,
              can_view: false,
              can_view_pii: false,
              can_export: false,
              can_edit: false,
              can_publish: false,
              can_manage_acl: false,
              ...rights,
            },
          ],
        },
      })
      expect(response.status(), `fixture grant: ${await response.text()}`).toBe(
        200,
      )
    }
    try {
      await use({
        slug,
        title,
        path,
        request,
        draft,
        save,
        seal,
        again,
        act,
        grant,
      })
    } finally {
      // Whatever a test granted or published is taken back, also after a failure.
      try {
        if (original) {
          const restored = await request.put(`${path}/acl`, {
            headers,
            data: { entries: original },
          })
          expect(restored.status(), 'cleanup ACL').toBe(200)
        }
        const view = await request.get(path)
        expect(view.status(), 'cleanup report').toBe(200)
        const published = (await view.json()).report.published_revision_id
        if (published) await act('retire', published)
      } finally {
        await context.close()
      }
    }
  },
})

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

// r1 was published and retired, r2 is the published one; SQL and the label of
// `name` differ between them.
async function standard(history: Fixture) {
  const r1 = await history.seal(query('alpha'), {
    note: 'первая',
    label: 'Имя',
  })
  await history.act('publish', r1.revision_id)
  await history.act('retire', r1.revision_id)
  const r2 = await history.seal(query('beta'), {
    note: 'вторая',
    label: 'Название',
  })
  await history.act('publish', r2.revision_id)
  return { r1, r2 }
}
const rowsOf = (page: Page) =>
  page
    .getByRole('listbox', { name: 'Ревизии отчёта', exact: true })
    .getByRole('option')
const view = (page: Page, name: string) =>
  page.getByRole('textbox', { name, exact: true })
const keyed = (page: Page, key: string) =>
  page.locator(`[data-message-key="${key}"]`)
function requests(page: Page, slug: string, method?: string) {
  const seen: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (
      url.pathname.startsWith(`/api/v1/reports/${slug}`) &&
      (!method || request.method() === method)
    )
      seen.push(`${request.method()} ${url.pathname}${url.search}`)
  })
  return seen
}
// The text of a CodeMirror document, line by line, with its whitespace.
const lines = (page: Page, name: string) =>
  view(page, name).evaluate((element) =>
    [...element.querySelectorAll('.cm-line')].map((line) => line.textContent),
  )

test('list shows badges; the selection and the side of the comparison live in the URL', async ({
  page,
  history,
}) => {
  // Three revisions, two full loads of the page and a reload.
  test.setTimeout(180_000)
  const { r1, r2 } = await standard(history)
  const r3 = await history.again('третья')
  await login(page)
  const diffs = requests(page, history.slug, 'GET')
  await page.goto(`/authoring/${history.slug}/history`)
  const crumbs = page.getByRole('navigation', {
    name: 'Раздел автора',
    exact: true,
  })
  await expect(crumbs.getByText('Автор', { exact: true })).toBeVisible()
  await expect(
    crumbs.getByRole('link', { name: history.title, exact: true }),
  ).toHaveAttribute('href', `/authoring/${history.slug}`)
  await expect(
    crumbs.getByRole('link', { name: 'История', exact: true }),
  ).toHaveAttribute('aria-current', 'page')
  await expect(
    page.getByRole('heading', { level: 1, name: history.title, exact: true }),
  ).toBeFocused()
  const rows = rowsOf(page)
  await expect(rows).toHaveCount(3)
  await expect(rows.nth(0)).toContainText('r3')
  await expect(rows.nth(0)).toContainText('третья')
  await expect(rows.nth(0).locator('[data-status]')).toHaveCount(0)
  await expect(rows.nth(1)).toContainText('r2')
  await expect(rows.nth(1).locator('[data-status="published"]')).toHaveText(
    'Опубликована',
  )
  await expect(rows.nth(2)).toContainText('r1')
  await expect(rows.nth(2).locator('[data-status="retired"]')).toHaveText(
    'Снята с публикации',
  )
  await expect(keyed(page, 'history.select_hint')).toBeVisible()

  await rows.nth(1).click()
  const selected = new RegExp(
    `/authoring/${history.slug}/history\\?revision_id=${r2.revision_id}$`,
  )
  await expect(page).toHaveURL(selected)
  await expect(rows.nth(1)).toHaveAttribute('aria-selected', 'true')
  await expect(rows.nth(0)).toHaveAttribute('aria-selected', 'false')
  await expect(
    page.getByRole('heading', { level: 2, name: 'Ревизия r2', exact: true }),
  ).toBeVisible()
  const diff = view(page, 'Отличия SQL: r1 → r2')
  await expect(diff.locator('.cm-diff-remove')).toHaveText(
    "-       'alpha'::text AS name",
  )
  await expect(diff.locator('.cm-diff-add')).toHaveText(
    "+       'beta'::text AS name",
  )
  await expect(diff).toHaveAttribute('aria-readonly', 'true')
  expect(await lines(page, 'SQL ревизии r2')).toEqual(query('beta').split('\n'))
  const against = page.getByLabel('Сравнить с', { exact: true })
  await expect(against).toHaveValue(r1.revision_id)
  await expect(against.locator('option')).toHaveText(['r3', 'r1 — предыдущая'])

  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  const change = page
    .getByRole('table', { name: 'Колонки: отличия r1 → r2', exact: true })
    .getByRole('row')
    .filter({ hasText: '/columns/1/label' })
  await expect(change.getByRole('cell')).toHaveText([
    'Изменено',
    /^\/columns\/1\/label/,
    'Имя',
    'Название',
  ])
  await expect(
    page
      .getByRole('list', { name: 'Колонки ревизии r2', exact: true })
      .getByRole('listitem'),
  ).toHaveCount(2)

  await page.reload()
  await expect(page).toHaveURL(selected)
  await expect(rowsOf(page).nth(1)).toHaveAttribute('aria-selected', 'true')
  await expect(view(page, 'Отличия SQL: r1 → r2')).toBeVisible()

  // Another side is written to the URL, the default one is not.
  await against.selectOption(r3.revision_id)
  await expect(page).toHaveURL(
    new RegExp(
      `\\?revision_id=${r2.revision_id}&against_revision_id=${r3.revision_id}$`,
    ),
  )
  await expect(
    page.getByRole('heading', { name: 'Отличия SQL: r3 → r2', exact: true }),
  ).toBeVisible()
  await expect(keyed(page, 'history.sql_unchanged')).toHaveText(
    'Текст SQL не отличается.',
  )
  await against.selectOption(r1.revision_id)
  await expect(page).toHaveURL(selected)
  await expect(view(page, 'Отличия SQL: r1 → r2')).toBeVisible()
  // A link that names the default side is read as the default comparison and
  // brought to the same form.
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=${r2.revision_id}&against_revision_id=${r1.revision_id}`,
  )
  await expect(page).toHaveURL(selected)
  await expect(view(page, 'Отличия SQL: r1 → r2')).toBeVisible()
  const compared = `GET ${history.path}/revisions/${r2.revision_id}/diff`
  expect(
    diffs.filter((url) => url.includes('/diff')),
    'comparison requests: on selection, after reload, with r3, by the link',
  ).toEqual([
    compared,
    compared,
    `${compared}?against_revision_id=${r3.revision_id}`,
    compared,
  ])
})

test('DoD: rollback to r1 gives a draft with the SQL of r1 and leaves the publication alone', async ({
  page,
  browser,
  baseURL,
  history,
}) => {
  // Two sessions: the author rolls back, a reader opens the published report.
  test.setTimeout(180_000)
  const { r1, r2 } = await standard(history)
  await history.grant('acc_viewer', { can_view: true })
  const before = await history.draft()
  await login(page)
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=${r1.revision_id}`,
  )
  await page
    .getByRole('button', { name: 'Создать черновик из r1', exact: true })
    .click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toContainText(
    `Текущий черновик (версия ${before.version}) будет заменён`,
  )
  await expect(dialog).toContainText('Публикация не изменится')
  const pending = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === `${history.path}/rollback` &&
      r.request().method() === 'POST',
  )
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const response = await pending
  expect(response.status()).toBe(200)
  expect(response.request().postDataJSON()).toEqual({
    version: before.version,
    revision_id: r1.revision_id,
  })
  await expect(page).toHaveURL(new RegExp(`/authoring/${history.slug}$`))
  const status = page
    .getByRole('status')
    .filter({ hasText: 'Черновик создан из r1' })
  await expect(status).toContainText(`Версия ${before.version + 1}`)
  await expect(status).toBeFocused()

  const detail = await history.request.get(
    `${history.path}/revisions/${r1.revision_id}`,
  )
  expect(detail.status()).toBe(200)
  const revision = await detail.json()
  expect(revision.sql_text).toBe(query('alpha'))
  expect((await lines(page, 'SQL запроса')).join('\n')).toBe(revision.sql_text)
  const draft = await history.draft()
  expect(draft.sql_text).toBe(revision.sql_text)
  expect(String(draft.base_revision_id)).toBe(r1.revision_id)
  expect(draft.last_preview_at).toBeNull()
  expect(draft.schema_fingerprint).toBeNull()
  const report = await history.request.get(history.path)
  expect((await report.json()).report.published_revision_id).toBe(
    r2.revision_id,
  )
  await expect(page.getByText(/Опубликованная ревизия: 2 /)).toBeVisible()

  const viewer = await browser.newContext({ baseURL })
  try {
    const reader = await viewer.newPage()
    await login(reader, 'acc_viewer')
    await reader.goto(`/r/${history.slug}`)
    await expect(reader.getByText('Ревизия 2', { exact: true })).toBeVisible()
    await expect(
      reader
        .getByRole('gridcell')
        .filter({ hasText: /^beta$/ })
        .first(),
    ).toBeVisible()
    const seen = await viewer.request.get(history.path)
    expect((await seen.json()).revision.revision_id).toBe(r2.revision_id)
  } finally {
    await viewer.close()
  }
})

test('no revisions shows history.empty; the first revision has no previous one and no error', async ({
  page,
  history,
}) => {
  await login(page)
  await page.goto(`/authoring/${history.slug}/history`)
  await expect(keyed(page, 'history.empty')).toHaveText(
    'У отчёта пока нет ревизий.',
  )
  await expect(page.getByRole('listbox')).toHaveCount(0)
  await expect(keyed(page, 'history.select_hint')).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)

  await history.seal(query('alpha'), { note: 'первая' })
  await page.reload()
  const answers: number[] = []
  page.on('response', (response) => {
    if (new URL(response.url()).pathname.endsWith('/diff'))
      answers.push(response.status())
  })
  await rowsOf(page).first().click()
  await expect(keyed(page, 'history.no_previous')).toContainText(
    'Предыдущей ревизии нет',
  )
  expect(answers, 'answers of the default comparison').toEqual([404])
  expect(await lines(page, 'SQL ревизии r1')).toEqual(
    query('alpha').split('\n'),
  )
  const against = page.getByLabel('Сравнить с', { exact: true })
  await expect(against).toHaveValue('')
  await expect(against.locator('option')).toHaveText(['нет предыдущей ревизии'])
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(keyed(page, 'history.sql_unchanged')).toHaveCount(0)
  await page.getByRole('tab', { name: 'Параметры', exact: true }).click()
  await expect(keyed(page, 'history.no_changes')).toHaveCount(0)
  await expect(
    page.getByText('В ревизии нет параметров.', { exact: true }),
  ).toBeVisible()
  await page.getByRole('tab', { name: 'Настройки', exact: true }).click()
  await expect(
    page.getByRole('tabpanel').getByText('Вид отчёта', { exact: true }),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: 'Создать черновик из r1', exact: true }),
  ).toBeVisible()
})

test('an author without can_edit gets the Forbidden page, not an empty list', async ({
  page,
  history,
}) => {
  await history.seal(query('alpha'))
  await login(page, 'acc_author_noedit')
  await page.goto(`/authoring/${history.slug}/history`)
  await expect(page).toHaveURL('/403')
  await expect(
    page.getByRole('heading', { name: 'Недостаточно прав', exact: true }),
  ).toBeVisible()
  await expect(page.getByRole('listbox')).toHaveCount(0)
  await expect(keyed(page, 'history.empty')).toHaveCount(0)
})

test('an invalid link shows route.invalid_search and calls no report API; ids stay exact', async ({
  page,
  history,
}) => {
  await history.seal(query('alpha'))
  await login(page)
  const calls = requests(page, history.slug)
  for (const search of [
    'revision_id=abc',
    'revision_id=0',
    'revision_id=01',
    'revision_id=-1',
    'revision_id=9223372036854775808',
    'revision_id=1&revision_id=2',
    'against_revision_id=1',
    'revision_id=5&against_revision_id=5',
    'revision_id=5&against_revision_id=abc',
    'revision_id=5&against_revision_id=1&against_revision_id=2',
    'cursor=',
    'tab=sql',
  ]) {
    await page.goto(`/authoring/${history.slug}/history?${search}`)
    await expect(keyed(page, 'route.invalid_search'), search).toHaveText(
      'Параметры ссылки неверны. Откройте экран без них.',
    )
  }
  expect(calls, 'report API requests of invalid links').toEqual([])
  // The new report screen reads its id with the same codec: a repeated id is
  // refused there in the same way and does not leave an empty page.
  await page.goto('/authoring/new?connection_id=1&connection_id=2')
  await expect(keyed(page, 'route.invalid_search')).toHaveText(
    'Параметры ссылки неверны. Откройте экран без них.',
  )

  // The greatest id is a valid link: it is not rounded and names no revision.
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=9223372036854775807`,
  )
  await expect(keyed(page, 'history.revision_not_found')).toHaveText(
    'Ревизия не найдена в этом отчёте.',
  )
  await expect(page).toHaveURL(/\?revision_id=9223372036854775807$/)
  await expect(rowsOf(page)).toHaveCount(1)
  expect(calls).toContain(`GET ${history.path}/revisions/9223372036854775807`)
  await page.goto('/authoring/s7b3_missing_report/history')
  await expect(
    page.getByRole('heading', { name: 'Страница не найдена', exact: true }),
  ).toBeVisible()
})

test('SQL, note and label with markup are shown as text in the list, the detail and the diff', async ({
  page,
  history,
}) => {
  const marker = `m${randomUUID().replaceAll('-', '')}`
  const markup = `<script>window.${marker}=1</script><img src="x" onerror="window.${marker}=1"><b id="${marker}">text</b>`
  await history.seal(query('alpha'), { note: 'первая', label: 'Имя' })
  const r2 = await history.seal(query(markup), { note: markup, label: markup })
  await login(page)
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=${r2.revision_id}`,
  )
  await expect(rowsOf(page).first()).toContainText(markup)
  await expect(page.locator('.history-meta')).toContainText(markup)
  await expect(
    view(page, 'Отличия SQL: r1 → r2').locator('.cm-diff-add'),
  ).toHaveText(`+       '${markup}'::text AS name`)
  expect(await lines(page, 'SQL ревизии r2')).toEqual(query(markup).split('\n'))
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await expect(
    page
      .getByRole('row')
      .filter({ hasText: '/columns/1/label' })
      .getByRole('cell')
      .nth(3),
  ).toHaveText(markup)
  await expect(
    page.getByRole('list', { name: 'Колонки ревизии r2', exact: true }),
  ).toContainText(markup)
  // Nothing of it became an element, in the page or inside the SQL views.
  await expect(page.locator(`#${marker}`)).toHaveCount(0)
  await expect(page.locator('img[src="x"]')).toHaveCount(0)
  await expect(page.locator('main b')).toHaveCount(0)
  expect(
    await page.evaluate(
      (name) => (window as unknown as Record<string, unknown>)[name],
      marker,
    ),
  ).toBeUndefined()
})

test('a draft saved by another session after the question is not replaced; the next attempt reads the version again', async ({
  page,
  history,
}) => {
  const { r1 } = await standard(history)
  const before = await history.draft()
  await login(page)
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=${r1.revision_id}`,
  )
  const button = page.getByRole('button', {
    name: 'Создать черновик из r1',
    exact: true,
  })
  await button.click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toContainText(`версия ${before.version}`)
  const other = await history.save({ ...before, sql_text: query('gamma') })
  expect(other.version).toBeGreaterThan(before.version)
  const posts = requests(page, history.slug, 'POST')
  const rollback = () =>
    page.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === `${history.path}/rollback` &&
        r.request().method() === 'POST',
    )
  let pending = rollback()
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const refused = await pending
  expect(refused.status()).toBe(409)
  expect((await refused.json()).details.message_key).toBe('resource.conflict')
  await expect(dialog).toHaveCount(0)
  await expect(keyed(page, 'resource.conflict')).toHaveText(
    'Состояние отчёта изменилось. Перезагрузите актуальные данные перед новым действием.',
  )
  await expect(keyed(page, 'history.rollback_refused')).toContainText(
    'Черновик не заменён',
  )
  await expect(page).toHaveURL(
    new RegExp(`/history\\?revision_id=${r1.revision_id}$`),
  )
  await expect(rowsOf(page)).toHaveCount(2)
  await expect(button).toBeFocused()
  const kept = await history.draft()
  expect(kept.version).toBe(other.version)
  expect(kept.sql_text).toBe(query('gamma'))

  await button.click()
  await expect(dialog).toContainText(`версия ${other.version}`)
  await expect(keyed(page, 'resource.conflict')).toHaveCount(0)
  pending = rollback()
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const accepted = await pending
  expect(accepted.status()).toBe(200)
  expect(accepted.request().postDataJSON()).toEqual({
    version: other.version,
    revision_id: r1.revision_id,
  })
  await expect(page).toHaveURL(new RegExp(`/authoring/${history.slug}$`))
  expect(posts, 'rollback requests').toEqual([
    `POST ${history.path}/rollback`,
    `POST ${history.path}/rollback`,
  ])
  expect((await history.draft()).sql_text).toBe(query('alpha'))
})

test('rollback without the right to use the source shows run.denied and keeps the history', async ({
  page,
  history,
}) => {
  const { r1 } = await standard(history)
  await history.grant('acc_author_noedit', { can_edit: true })
  const before = await history.draft()
  await login(page, 'acc_author_noedit')
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=${r1.revision_id}`,
  )
  await page
    .getByRole('button', { name: 'Создать черновик из r1', exact: true })
    .click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toBeVisible()
  const pending = page.waitForResponse(
    (r) => new URL(r.url()).pathname === `${history.path}/rollback`,
  )
  await dialog.getByRole('button', { name: 'Подтвердить', exact: true }).click()
  const refused = await pending
  expect(refused.status()).toBe(403)
  expect((await refused.json()).error_class).toBe('denied')
  await expect(dialog).toHaveCount(0)
  await expect(keyed(page, 'run.denied')).toHaveText(
    'Недостаточно прав для этого действия.',
  )
  await expect(page).toHaveURL(
    new RegExp(`/history\\?revision_id=${r1.revision_id}$`),
  )
  await expect(rowsOf(page)).toHaveCount(2)
  expect((await history.draft()).version).toBe(before.version)
})

test('a failed first page, revision and comparison have their own error and a retry', async ({
  page,
  history,
}) => {
  const { r1, r2 } = await standard(history)
  await login(page)
  const fail = async (pathname: string) => {
    const matcher = (url: URL) => url.pathname === pathname
    await page.route(matcher, (route) =>
      route.request().method() === 'GET' ? route.abort() : route.continue(),
    )
    return () => page.unroute(matcher)
  }
  const retry = page.getByRole('button', { name: 'Повторить', exact: true })

  let restore = await fail(`${history.path}/history`)
  await page.goto(`/authoring/${history.slug}/history`)
  await expect(
    page.getByRole('heading', {
      name: 'Не удалось открыть страницу',
      exact: true,
    }),
  ).toBeVisible()
  await expect(keyed(page, 'history.empty')).toHaveCount(0)
  await restore()
  await retry.click()
  await expect(rowsOf(page)).toHaveCount(2)

  restore = await fail(`${history.path}/revisions/${r2.revision_id}/diff`)
  await rowsOf(page).first().click()
  await expect(keyed(page, 'history.diff_failed')).toHaveText(
    'Не удалось загрузить сравнение ревизий.',
  )
  await expect(rowsOf(page)).toHaveCount(2)
  expect(await lines(page, 'SQL ревизии r2')).toEqual(query('beta').split('\n'))
  await expect(keyed(page, 'history.no_previous')).toHaveCount(0)
  await expect(keyed(page, 'history.sql_unchanged')).toHaveCount(0)
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await expect(keyed(page, 'history.no_changes')).toHaveCount(0)
  await page.getByRole('tab', { name: 'SQL', exact: true }).click()
  await restore()
  await retry.click()
  await expect(view(page, 'Отличия SQL: r1 → r2')).toBeVisible()
  await expect(keyed(page, 'history.diff_failed')).toHaveCount(0)

  restore = await fail(`${history.path}/revisions/${r1.revision_id}`)
  await rowsOf(page).nth(1).click()
  await expect(keyed(page, 'history.detail_failed')).toHaveText(
    'Не удалось загрузить ревизию.',
  )
  await expect(keyed(page, 'history.revision_not_found')).toHaveCount(0)
  await expect(rowsOf(page)).toHaveCount(2)
  await restore()
  await retry.click()
  await expect(
    page.getByRole('heading', { level: 2, name: 'Ревизия r1', exact: true }),
  ).toBeVisible()
  await expect(keyed(page, 'history.detail_failed')).toHaveCount(0)
})

test('the list pages by 20: the cursor is in the URL, a failed page keeps the rows, a gap offers the start', async ({
  page,
  history,
}) => {
  await history.seal(query('alpha'))
  for (let number = 2; number <= 41; number++) await history.again()
  await login(page)
  await page.goto(`/authoring/${history.slug}/history`)
  const rows = rowsOf(page)
  const titles = page.locator('.history-rows .history-row-title')
  await expect(rows).toHaveCount(20)
  await expect(titles.first()).toHaveText('r41')
  await expect(titles.last()).toHaveText('r22')
  await expect(
    page.getByText('Показано ревизий: 20', { exact: true }),
  ).toBeVisible()
  const more = page.getByRole('button', { name: 'Показать ещё', exact: true })

  // The last loaded row: its previous revision is past the loaded pages.
  await rows.last().click()
  const against = page.getByLabel('Сравнить с', { exact: true })
  await expect(against.locator('option:checked')).toHaveText(
    /^предыдущая ревизия \(id \d+\)$/,
  )
  await expect(keyed(page, 'history.sql_unchanged')).toBeVisible()

  const next = (url: URL) =>
    url.pathname === `${history.path}/history` && url.searchParams.has('cursor')
  await page.route(next, (route) => route.abort())
  await more.click()
  await expect(keyed(page, 'history.list_failed')).toHaveText(
    'Не удалось загрузить список ревизий.',
  )
  await expect(rows).toHaveCount(20)
  await expect(keyed(page, 'history.empty')).toHaveCount(0)
  await page.unroute(next)
  await page.getByRole('button', { name: 'Повторить', exact: true }).click()
  await expect(rows).toHaveCount(40)
  await expect(keyed(page, 'history.list_failed')).toHaveCount(0)
  await expect(page).toHaveURL(/\/history\?cursor=[^&]+&revision_id=\d+$/)
  // The row that was the last one now has its neighbour: the side has a name.
  await expect(against.locator('option:checked')).toHaveText('r21 — предыдущая')

  await more.focus()
  await page.keyboard.press('Enter')
  await expect(rows).toHaveCount(41)
  await expect(more).toHaveCount(0)
  await expect(rows.nth(40)).toBeFocused()
  await expect(titles.nth(40)).toHaveText('r1')
  await page.keyboard.press('Enter')
  await expect(rows.nth(40)).toHaveAttribute('aria-selected', 'true')
  await expect(keyed(page, 'history.no_previous')).toBeVisible()

  // A reload keeps the page of the cursor; the pages before it are not there.
  await page.reload()
  await expect(rows).toHaveCount(1)
  await expect(titles).toHaveText(['r1'])
  await expect(rows.first()).toHaveAttribute('aria-selected', 'true')
  await page
    .getByRole('button', { name: 'С начала списка', exact: true })
    .click()
  await expect(rows).toHaveCount(20)
  await expect(page).toHaveURL(/\/history\?revision_id=\d+$/)
  await expect(
    page.getByRole('heading', { level: 2, name: 'Ревизия r1', exact: true }),
  ).toBeVisible()
  await expect(keyed(page, 'history.no_previous')).toBeVisible()
})

test('the editor links to the history and back; unsaved changes ask before leaving', async ({
  page,
  history,
}) => {
  await history.seal(query('alpha'))
  await login(page)
  await page.goto(`/authoring/${history.slug}`)
  const link = page.getByRole('link', { name: 'История', exact: true })
  await link.click()
  await expect(page).toHaveURL(`/authoring/${history.slug}/history`)
  await expect(rowsOf(page)).toHaveCount(1)
  await page.getByRole('link', { name: 'К редактору', exact: true }).click()
  await expect(page).toHaveURL(`/authoring/${history.slug}`)
  const status = page
    .getByRole('status')
    .filter({ hasText: /Изменения сохранены|Есть несохранённые изменения/ })
  await expect(status).toHaveText(/^Версия \d+ · Изменения сохранены$/)
  await expect(
    page.getByRole('heading', { level: 1, name: history.title, exact: true }),
  ).toBeFocused()

  await typeSql(page, 'SELECT 2 AS id')
  await expect(status).toContainText('Есть несохранённые изменения')
  const asked: string[] = []
  page.once('dialog', (dialog) => {
    asked.push(dialog.message())
    void dialog.dismiss()
  })
  await link.click()
  await expect
    .poll(() => asked)
    .toEqual(['Есть несохранённые изменения. Покинуть редактор?'])
  await expect(page).toHaveURL(`/authoring/${history.slug}`)
  page.once('dialog', (dialog) => void dialog.accept())
  await link.click()
  await expect(page).toHaveURL(`/authoring/${history.slug}/history`)
})

for (const theme of ['light', 'dark']) {
  test(`keyboard: list, side, tabs, rollback; one request; WCAG 2.2 ${theme}`, async ({
    page,
    history,
  }, info) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    const { r2 } = await standard(history)
    const r3 = await history.again('третья')
    await login(page)
    await page.goto(`/authoring/${history.slug}/history`)
    await page.getByLabel('Тема', { exact: true }).selectOption(theme)
    const audit = async (scene: string, modal = false) => {
      const tags = [
        'wcag2a',
        'wcag2aa',
        'wcag21a',
        'wcag21aa',
        'wcag22a',
        'wcag22aa',
      ]
      const result = await new AxeBuilder({ page }).withTags(tags).analyze()
      await info.attach(`history-axe-${theme}-${scene}`, {
        body: JSON.stringify(result, null, 2),
        contentType: 'application/json',
      })
      expect(result.violations, JSON.stringify(result.violations)).toEqual([])
      const dialog = page.getByRole('alertdialog')
      const doubted: string[] = []
      for (const rule of result.incomplete) {
        // Only the open dialog may leave doubts: the page behind it is hidden
        // from assistive technology, and its backdrop covers the page.
        expect(
          modal && ['aria-hidden-focus', 'color-contrast'].includes(rule.id),
          `unreviewed axe incomplete: ${JSON.stringify(rule)}`,
        ).toBe(true)
        for (const node of rule.nodes) {
          const checks = [...node.any, ...node.all, ...node.none]
          if (rule.id === 'color-contrast') {
            expect(checks.map((c) => c.id)).toEqual(['color-contrast'])
            expect(checks[0]!.data).toMatchObject({
              messageKey: 'elmPartiallyObscuring',
            })
            expect(node.target).toHaveLength(1)
            const selector = node.target[0]
            if (typeof selector !== 'string')
              throw new Error('Contrast review requires one document selector')
            await expect(dialog.locator(selector)).toHaveCount(1)
            doubted.push(selector)
            continue
          }
          expect(checks.map((c) => c.id)).toEqual(['focusable-modal-open'])
          const locate = (target: (typeof node)['target']) => {
            expect(target).toHaveLength(1)
            const [first, ...rest] = [target[0]!].flat()
            return rest.reduce(
              (scope, selector) => scope.locator(selector),
              page.locator(first!),
            )
          }
          const hidden = locate(node.target)
          await expect(hidden).toHaveAttribute('aria-hidden', 'true')
          await expect(hidden).toHaveAttribute('data-aria-hidden', 'true')
          for (const target of [
            node.target,
            ...node.all.flatMap((c) =>
              (c.relatedNodes ?? []).map((n) => n.target),
            ),
          ]) {
            await locate(target).evaluate((element) => {
              if (element instanceof HTMLElement) element.focus()
            })
            await expect(dialog.locator(':focus')).toBeVisible()
          }
        }
      }
      if (!doubted.length) return
      expect(
        await dialog.evaluate((element) => {
          const style = getComputedStyle(element)
          const canvas = document.createElement('canvas')
          canvas.width = 1
          canvas.height = 1
          const context = canvas.getContext('2d')
          if (!context) throw new Error('2D canvas unavailable')
          context.fillStyle = style.backgroundColor
          context.fillRect(0, 0, 1, 1)
          return (
            style.opacity === '1' &&
            style.backgroundImage === 'none' &&
            context.getImageData(0, 0, 1, 1).data[3] === 255
          )
        }),
        'dialog has an opaque surface',
      ).toBe(true)
      // The doubted texts are measured again with nothing behind the dialog.
      const root = page.locator('#root')
      await root.evaluate((element) => {
        element.style.visibility = 'hidden'
      })
      const scoped = await new AxeBuilder({ page })
        .include('[role="alertdialog"]')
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
                selectors.some((s) => document.querySelector(s) === element),
              measured,
            ),
          `contrast measured for ${selector}`,
        ).toBe(true)
    }
    const reach = async (target: Locator) => {
      for (let press = 0; press < 40; press++) {
        if (
          await target.evaluate((element) => element === document.activeElement)
        )
          break
        await page.keyboard.press('Tab')
      }
      await expect(target).toBeFocused()
    }
    const rows = rowsOf(page)
    await expect(rows).toHaveCount(3)
    await expect(keyed(page, 'history.select_hint')).toBeVisible()
    await audit('list')

    await rows.first().focus()
    await page.keyboard.press('End')
    await expect(rows.nth(2)).toBeFocused()
    await page.keyboard.press('Home')
    await expect(rows.nth(0)).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(rows.nth(1)).toBeFocused()
    await expect(rows.nth(1)).toHaveAttribute('aria-selected', 'false')
    await page.keyboard.press('Enter')
    await expect(rows.nth(1)).toHaveAttribute('aria-selected', 'true')
    await expect(page).toHaveURL(
      new RegExp(`\\?revision_id=${r2.revision_id}$`),
    )
    await expect(rows.nth(1)).toBeFocused()
    await expect(view(page, 'Отличия SQL: r1 → r2')).toBeVisible()
    await audit('revision')

    const against = page.getByLabel('Сравнить с', { exact: true })
    await reach(against)
    await page.keyboard.press('Tab')
    await expect(
      page.getByRole('tab', { name: 'SQL', exact: true }),
    ).toBeFocused()
    // Radix moves the roving focus on a timer: a second key sent before the
    // first has landed is handled by the same tab again.
    await page.keyboard.press('ArrowRight')
    await expect(
      page.getByRole('tab', { name: 'Параметры', exact: true }),
    ).toBeFocused()
    await page.keyboard.press('ArrowRight')
    const columns = page.getByRole('tab', { name: 'Колонки', exact: true })
    await expect(columns).toBeFocused()
    await expect(columns).toHaveAttribute('aria-selected', 'true')
    await expect(
      page.getByRole('table', {
        name: 'Колонки: отличия r1 → r2',
        exact: true,
      }),
    ).toBeVisible()
    await audit('columns')
    // The side of the comparison: a native select is set by its value.
    await page.keyboard.press('Shift+Tab')
    await expect(against).toBeFocused()
    await against.selectOption(r3.revision_id)
    await expect(keyed(page, 'history.no_changes')).toBeVisible()
    await expect(against).toBeFocused()

    const posts = requests(page, history.slug, 'POST')
    const rollback = page.getByRole('button', {
      name: 'Создать черновик из r2',
      exact: true,
    })
    await reach(rollback)
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toContainText('Публикация не изменится')
    for (const key of ['Tab', 'Shift+Tab'])
      for (let press = 0; press < 3; press++) {
        await page.keyboard.press(key)
        await expect(dialog.locator(':focus')).toBeVisible()
      }
    await audit('dialog', true)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(rollback).toBeFocused()
    expect(posts, 'requests after Escape').toEqual([])

    await page.keyboard.press('Enter')
    await expect(dialog).toBeVisible()
    await reach(
      dialog.getByRole('button', { name: 'Подтвердить', exact: true }),
    )
    await page.keyboard.press('Enter')
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(new RegExp(`/authoring/${history.slug}$`))
    await expect(
      page.getByRole('status').filter({ hasText: 'Черновик создан из r2' }),
    ).toBeFocused()
    expect(posts, 'requests of a double confirmation').toEqual([
      `POST ${history.path}/rollback`,
    ])
  })
}

test('narrow screen: the list is a selector above the diff, long lines scroll inside the view', async ({
  page,
  history,
}) => {
  const long = 'x'.repeat(240)
  const r1 = await history.seal(query('alpha'), { label: 'Имя' })
  const r2 = await history.seal(query(long), { label: 'Название' })
  await login(page)
  await page.goto(
    `/authoring/${history.slug}/history?revision_id=${r2.revision_id}`,
  )
  const diff = view(page, 'Отличия SQL: r1 → r2')
  await expect(diff).toBeVisible()
  const measure = () =>
    diff.evaluate((element) => {
      const scroller = element.closest('.cm-scroller')!
      return {
        scrolls: scroller.scrollWidth > scroller.clientWidth,
        whiteSpace: getComputedStyle(element).whiteSpace,
        fits: document.documentElement.scrollWidth <= innerWidth,
      }
    })
  // The line is longer than the section at either width.
  expect(await measure(), 'beside the list').toEqual({
    scrolls: true,
    whiteSpace: 'pre',
    fits: true,
  })

  await page.setViewportSize({ width: 390, height: 844 })
  const picker = page.getByLabel('Ревизия', { exact: true })
  await expect(picker).toBeVisible()
  await expect(picker).toHaveValue(r2.revision_id)
  await expect(page.getByRole('listbox')).toHaveCount(0)
  await picker.selectOption(r1.revision_id)
  await expect(page).toHaveURL(new RegExp(`\\?revision_id=${r1.revision_id}$`))
  await expect(
    page.getByRole('heading', { level: 2, name: 'Ревизия r1', exact: true }),
  ).toBeVisible()
  await picker.selectOption(r2.revision_id)
  await expect(page).toHaveURL(new RegExp(`\\?revision_id=${r2.revision_id}$`))
  await expect(diff).toBeVisible()
  const above = await picker.boundingBox()
  const below = await diff.boundingBox()
  expect(above!.y + above!.height).toBeLessThanOrEqual(below!.y)
  expect(await measure(), 'under the selector').toEqual({
    scrolls: true,
    whiteSpace: 'pre',
    fits: true,
  })
  expect(await lines(page, 'Отличия SQL: r1 → r2')).toEqual(
    expect.arrayContaining([
      "-       'alpha'::text AS name",
      `+       '${long}'::text AS name`,
    ]),
  )
  await page.getByRole('tab', { name: 'Колонки', exact: true }).click()
  await expect(
    page.getByRole('table', { name: 'Колонки: отличия r1 → r2', exact: true }),
  ).toBeVisible()
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    'the page does not scroll sideways',
  ).toBe(true)
})
