import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readdir, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { expect, test, type BrowserContext, type Page } from '@playwright/test'
import type { EditorDraft } from '../src/api/client'
import {
  action,
  column,
  create,
  history,
  login,
  parameter,
  preview,
  save,
  sql,
  tab,
} from './authoring-helpers'
import { screenshotPath } from './screenshots'

const root = fileURLToPath(new URL('../../', import.meta.url))
const execute = promisify(execFile)
async function webStatus() {
  return (
    await execute('git', ['status', '--porcelain', '--', 'web/'], {
      cwd: root,
      timeout: 10_000,
    })
  ).stdout
}
let before: string
let beforeHash: string

async function webHash() {
  const { stdout } = await execute(
    'git',
    ['ls-files', '-z', '-co', '--exclude-standard', '--', 'web/'],
    { cwd: root, timeout: 10_000 },
  )
  const hash = createHash('sha256')
  for (const path of stdout.split('\0').filter(Boolean).sort()) {
    hash.update(path).update('\0')
    try {
      const bytes = await readFile(`${root}/${path}`)
      hash.update(`present:${bytes.length}\0`).update(bytes)
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error
      hash.update('missing\0')
    }
    hash.update('\0')
  }
  return hash.digest('hex')
}
const created: string[] = []
const originalACL = new Map<string, unknown>()

test.beforeAll(async () => {
  before = await webStatus()
  beforeHash = await webHash()
})
test.afterAll(async () => {
  expect(await webStatus()).toBe(before)
  expect(await webHash()).toBe(beforeHash)
})

// A fresh context makes cleanup independent of a failed editor or stale CSRF.
// Retire + ACL restoration run after failures too; catalog/foundation share this DB.
test.afterEach(async ({ browser, page }) => {
  if (created.length) {
    const context = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    })
    const failures: unknown[] = []
    try {
      const editor = await context.newPage()
      await login(editor)
      for (const slug of created.splice(0)) {
        try {
          // This API write restores only ACL, never report content (ACL UI is S7b).
          if (originalACL.has(slug)) {
            const csrf = (
              await (await context.request.get('/api/v1/auth/csrf')).json()
            ).csrf_token
            const response = await context.request.put(
              `/api/v1/reports/${slug}/acl`,
              {
                headers: { 'x-csrf-token': csrf },
                data: originalACL.get(slug),
              },
            )
            expect(response.status()).toBe(200)
          }
        } catch (error) {
          failures.push(error)
        }
        try {
          // Navigating reloads the page's CSRF after the ACL API token above.
          await editor.goto(`/authoring/${slug}`)
          await expect(editor.getByText(/Статус: /)).toBeVisible()
          if (
            (await editor.getByText(/Статус: /).textContent())?.includes(
              'published',
            )
          ) {
            expect((await action(editor, slug, 'Retire')).status()).toBe(200)
            await expect(editor.getByText(/Статус: retired/)).toBeVisible()
          }
        } catch (error) {
          failures.push(error)
        }
      }
    } finally {
      await context.close()
      originalACL.clear()
    }
    expect(failures, 'cleanup must restore shared catalog data').toEqual([])
  }
  expect(await page.pageErrors()).toEqual([])
})

async function newReport(
  page: Page,
  slug: string,
  title: string,
  folder?: string,
) {
  const draft = await create(page, slug, title, folder)
  created.push(slug)
  await expect(page).toHaveURL(`/authoring/${slug}`)
  return draft
}

test('UI-9: source names and content contain no reference slug', async () => {
  const referenceSlug =
    /sales_by_month_category|orders_by_month_category|order_lines/
  async function walk(directory: string): Promise<string[]> {
    const entries = await readdir(directory, { withFileTypes: true })
    const paths: string[] = []
    for (const entry of entries) {
      paths.push(entry.name)
      if (entry.isDirectory())
        paths.push(...(await walk(`${directory}/${entry.name}`)))
      else if (entry.isFile())
        expect(
          await readFile(`${directory}/${entry.name}`, 'utf8'),
          `reference slug in ${directory}/${entry.name}`,
        ).not.toMatch(referenceSlug)
    }
    return paths
  }
  expect(
    (await walk(`${root}/web/src`)).filter((name) => referenceSlug.test(name)),
  ).toEqual([])
})

const references = [
  {
    section: '4.3',
    slug: 'order_lines_ui',
    title: 'Строки заказа',
    parameters: [['order_id', 'integer', false, null]],
    names: [
      'order_id',
      'product_id',
      'product_name',
      'category_name',
      'unit_price',
      'quantity',
      'discount',
      'line_amount',
    ],
    labels: [
      'order_id',
      'product_id',
      'product_name',
      'category_name',
      'unit_price',
      'quantity',
      'discount',
      'line_amount',
    ],
    keys: ['order_id', 'product_id'],
    sort: ['order_id', 'product_id'],
    sortable: [
      'order_id',
      'product_id',
      'product_name',
      'quantity',
      'line_amount',
    ],
  },
  {
    section: '4.2',
    slug: 'orders_by_month_category_ui',
    title: 'Заказы за месяц по категории',
    parameters: [
      ['month', 'date', true, '1997-07-01'],
      ['category_id', 'smallint', true, '1'],
    ],
    names: [
      'order_id',
      'order_date',
      'customer_id',
      'ship_name',
      'ship_country',
      'freight',
      'order_sales',
    ],
    labels: [
      'Заказ',
      'Дата',
      'Клиент',
      'Грузополучатель',
      'Страна',
      'Фрахт',
      'Сумма',
    ],
    keys: ['order_id'],
    sort: ['order_date', 'order_id'],
    sortable: [
      'order_id',
      'order_date',
      'customer_id',
      'ship_country',
      'freight',
      'order_sales',
    ],
  },
  {
    section: '4.1',
    slug: 'sales_by_month_category_ui',
    title: 'Продажи по месяцам и категориям',
    parameters: [
      ['from_date', 'date', true, '1996-07-01'],
      ['to_date', 'date', true, '1998-06-01'],
    ],
    names: [
      'month',
      'category_id',
      'category_name',
      'units',
      'sales_amount',
      'order_count',
    ],
    labels: [
      'Месяц',
      'Код категории',
      'Категория',
      'Штук',
      'Сумма продаж',
      'Заказов',
    ],
    keys: ['month', 'category_id'],
    sort: ['month', 'category_id'],
    sortable: [
      'month',
      'category_id',
      'category_name',
      'units',
      'sales_amount',
      'order_count',
    ],
  },
] as const
const config = {
  type: 'bar',
  x: 'month',
  y: 'sales_amount',
  series: 'category_name',
  stacked: false,
}

// Read the canonical SQL verbatim, avoiding a second drifting definition of §4.
async function referenceSQL(section: string) {
  const acceptance = await readFile(`${root}/docs/ACCEPTANCE.md`, 'utf8')
  const part = acceptance.split(`### ${section} REF-`)[1]?.split('\n### ')[0]
  const query = part?.match(/```sql\r?\n([\s\S]*?)\r?\n```/)?.[1]
  expect(query, `canonical SQL §${section}`).toBeTruthy()
  return query!.replaceAll('\r\n', '\n')
}

async function grantViewer(context: BrowserContext, slug: string) {
  // Sole setup API write: can_view for acc_viewer; ACL editor belongs to S7b.
  // Separate session prevents issuing a token that invalidates the editor's CSRF.
  const principals = await (
    await context.request.get(
      `/api/v1/reports/${slug}/acl/principals?search=acc_viewer`,
    )
  ).json()
  const viewer = principals.items.find(
    (entry: { login: string }) => entry.login === 'acc_viewer',
  )
  expect(viewer).toBeTruthy()
  const acl = await (
    await context.request.get(`/api/v1/reports/${slug}/acl`)
  ).json()
  originalACL.set(slug, { entries: acl.entries })
  const csrf = (await (await context.request.get('/api/v1/auth/csrf')).json())
    .csrf_token
  const response = await context.request.put(`/api/v1/reports/${slug}/acl`, {
    headers: { 'x-csrf-token': csrf },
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
  expect(response.status()).toBe(200)
}

test('UX-1: REF-3 → REF-2 → REF-1 entirely through author UI; viewer catalog, grid, chart and PII', async ({
  page,
  browser,
}, info) => {
  test.setTimeout(240_000)
  await login(page)
  const acl = await browser.newContext({ baseURL: info.project.use.baseURL })
  const viewerContext = await browser.newContext({
    baseURL: info.project.use.baseURL,
  })
  try {
    await login(await acl.newPage())
    for (const ref of references) {
      await newReport(page, ref.slug, ref.title)
      const query = await referenceSQL(ref.section)
      await sql(page, query)
      for (const [name, type, required, value] of ref.parameters)
        await parameter(page, name, type, required, value)
      expect((await preview(page, ref.slug)).status()).toBe(200)
      await expect(
        page.getByRole('status').filter({ hasText: 'Предпросмотр завершён' }),
      ).toBeVisible()
      await tab(page, 'Колонки')
      for (const [index, name] of ref.names.entries()) {
        const row = column(page, name)
        await row
          .getByLabel('Подпись', { exact: true })
          .fill(ref.labels[index]!)
        await row.getByLabel('Видимая', { exact: true }).check()
        await row
          .getByLabel('Сортировка', { exact: true })
          .setChecked((ref.sortable as readonly string[]).includes(name))
        await row
          .getByLabel('Ключ', { exact: true })
          .setChecked((ref.keys as readonly string[]).includes(name))
        await row
          .getByLabel('Чувствительность', { exact: true })
          .selectOption(name === 'ship_name' ? 'pii' : 'none')
        await expect(
          row.getByLabel('Триггер ссылки', { exact: true }),
        ).not.toBeChecked()
      }
      for (const name of ref.sort) {
        await page
          .getByRole('button', { name: 'Добавить сортировку', exact: true })
          .click()
        const row = page.getByRole('group', { name: /Сортировка \d+/ }).last()
        await row.getByLabel('Колонка', { exact: true }).selectOption(name)
        await row.getByLabel('Направление', { exact: true }).selectOption('asc')
        await row.getByLabel('NULL', { exact: true }).selectOption('last')
        // Seal requires every component of a composite key in the tie set.
        if ((ref.keys as readonly string[]).includes(name))
          await row.getByLabel('Tie-breaker', { exact: true }).check()
      }
      if (ref.section === '4.1') {
        await column(page, 'month')
          .getByLabel('Формат', { exact: true })
          .selectOption('date')
        await column(page, 'sales_amount')
          .getByLabel('Формат', { exact: true })
          .selectOption('number')
        await column(page, 'sales_amount')
          .getByLabel('Десятичные знаки', { exact: true })
          .selectOption('2')
      }
      await tab(page, 'Визуализация')
      await page.getByRole('radio', { name: 'Таблица', exact: true }).check()
      if (ref.section === '4.1') {
        await page
          .getByLabel('Тип графика', { exact: true })
          .selectOption('bar')
        for (const [label, name] of [
          ['Ось X', 'month'],
          ['Ось Y', 'sales_amount'],
          ['Серия', 'category_name'],
        ])
          await page.getByLabel(label!, { exact: true }).selectOption(name!)
      }
      await tab(page, 'Дизайн')
      await page.getByLabel('Разрешить экспорт', { exact: true }).check()
      const saved = await save(page, ref.slug)
      expect(saved.status()).toBe(200)
      const draft: EditorDraft = await saved.json()
      expect(draft.sql_text).toBe(query)
      expect(draft.visualization).toBe('table')
      expect(draft.export_allowed).toBe(true)
      expect(draft.links).toEqual([])
      expect(
        draft.parameters.map((p) => [
          p.name,
          p.pg_type,
          p.ui_type,
          p.required,
          p.default_value,
          p.sensitivity,
        ]),
      ).toEqual(
        ref.parameters.map(([name, type, required, value]) => [
          name,
          type,
          type === 'date' ? 'date' : 'number',
          required,
          value === '1' ? 1 : value,
          'none',
        ]),
      )
      expect(
        draft.columns.map((c) => [
          c.name,
          c.label,
          c.visible,
          c.sortable,
          c.is_key,
          c.sensitivity,
          c.is_link_trigger,
        ]),
      ).toEqual(
        ref.names.map((name, index) => [
          name,
          ref.labels[index],
          true,
          (ref.sortable as readonly string[]).includes(name),
          (ref.keys as readonly string[]).includes(name),
          name === 'ship_name' ? 'pii' : 'none',
          false,
        ]),
      )
      expect(draft.sort_contract).toEqual(
        ref.sort.map((name) => ({
          column: name,
          direction: 'asc',
          nulls: 'last',
          tie_breaker: (ref.keys as readonly string[]).includes(name),
        })),
      )
      expect(draft.chart_config).toEqual(ref.section === '4.1' ? config : null)
      if (ref.section === '4.1') {
        expect(draft.columns.find((c) => c.name === 'month')?.format).toEqual({
          kind: 'date',
        })
        expect(
          draft.columns.find((c) => c.name === 'sales_amount')?.format,
        ).toEqual({ kind: 'number', decimals: 2 })
        for (const scene of ['light', 'dark', 'mobile'] as const) {
          await page.setViewportSize(
            scene === 'mobile'
              ? { width: 390, height: 844 }
              : { width: 1440, height: 1000 },
          )
          await page
            .getByLabel('Тема', { exact: true })
            .selectOption(scene === 'dark' ? 'dark' : 'light')
          for (const name of ['Дизайн', 'Колонки', 'Визуализация']) {
            await tab(page, name)
            await page.evaluate(() => document.fonts.ready)
            if (name === 'Дизайн')
              await expect(
                page.getByRole('region', { name: 'Предпросмотр данных' }),
              ).toBeVisible()
            if (name === 'Визуализация')
              await expect(
                page.getByRole('region', { name: 'График отчёта' }),
              ).toBeVisible()
            // All tabs in all layouts are attached; three representative PNGs use S7a0.
            const representative =
              name ===
              { light: 'Дизайн', dark: 'Колонки', mobile: 'Визуализация' }[
                scene
              ]
            const path = representative
              ? screenshotPath(`s7a-authoring-${scene}.png`)
              : info.outputPath(`${scene}-${name}.png`)
            await page.screenshot({ path, fullPage: true })
            await info.attach(`${scene}-${name}`, {
              path,
              contentType: 'image/png',
            })
          }
        }
        await page.setViewportSize({ width: 1440, height: 1000 })
      }
      expect((await action(page, ref.slug, 'Seal')).status()).toBe(201)
      expect((await history(page, ref.slug)).items).toHaveLength(1)
      expect((await action(page, ref.slug, 'Publish')).status()).toBe(200)
      await expect(page.getByText(/Статус: published/)).toBeVisible()
      await grantViewer(acl, ref.slug)
    }
    const viewer = await viewerContext.newPage()
    await login(viewer, 'acc_viewer')
    await viewer.goto('/?folder=Northwind')
    for (const ref of references)
      await expect(
        viewer
          .locator(`a[href="/r/${ref.slug}"]`)
          .and(viewer.getByRole('link', { name: ref.title, exact: true })),
      ).toBeVisible()
    await viewer.goto('/r/sales_by_month_category_ui')
    await expect(
      viewer.getByRole('grid', { name: 'Данные отчёта' }),
    ).toBeVisible()
    for (const [index, name] of references[2].names.entries()) {
      await expect(
        viewer.locator(`.ag-header-cell[col-id="${name}"]`),
      ).toContainText(references[2].labels[index]!)
    }
    await expect(viewer.locator('[row-id="0"] [col-id="month"]')).toBeVisible()
    await expect(
      viewer.locator('[row-id="0"] [col-id="month"]'),
    ).not.toHaveText('—')
    await viewer.getByRole('button', { name: 'График', exact: true }).click()
    await expect(
      viewer.getByRole('region', { name: 'График отчёта' }).locator('canvas'),
    ).toBeVisible()
    await expect(
      viewer.getByRole('grid', { name: 'Данные отчёта' }),
    ).toBeVisible()
    await viewer.getByRole('button', { name: 'Таблица', exact: true }).click()
    await expect(
      viewer.getByRole('region', { name: 'График отчёта' }),
    ).toHaveCount(0)
    await viewer.goto('/r/orders_by_month_category_ui')
    await expect(
      viewer.locator('[row-id="0"] [col-id="ship_name"]'),
    ).toHaveText('***')
    expect(await viewer.pageErrors()).toEqual([])
  } finally {
    await viewerContext.close()
    await acl.close()
  }
})

async function negativeDraft(page: Page) {
  await login(page)
  const slug = `s7a5_negative_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
  await newReport(page, slug, `Яя S7a5 ${slug}`, 'S7a5')
  return slug
}

test('editor publication rows align with Save on desktop and mobile', async ({
  page,
}, info) => {
  const slug = await negativeDraft(page)
  await sql(page, 'SELECT 1 AS id')
  expect((await save(page, slug)).status()).toBe(200)
  for (const viewport of [
    { width: 1440, height: 1000 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(viewport)
    await page.evaluate(() => document.fonts.ready)
    const status = page.getByText(/Статус: /)
    await expect(status).toContainText('Статус: draft')
    const saveButton = page.getByRole('button', {
      name: 'Сохранить',
      exact: true,
    })
    const previewButton = page.getByRole('button', {
      name: 'Предпросмотр',
      exact: true,
    })
    const seal = page.getByRole('button', { name: 'Seal ▾', exact: true })
    const boxes = {
      status: await status.boundingBox(),
      save: await saveButton.boundingBox(),
      preview: await previewButton.boundingBox(),
      seal: await seal.boundingBox(),
    }
    await info.attach(`publication-layout-${viewport.width}`, {
      body: JSON.stringify(boxes),
      contentType: 'application/json',
    })
    for (const box of Object.values(boxes)) expect(box).not.toBeNull()
    expect(Math.abs(boxes.status!.x - boxes.save!.x)).toBeLessThanOrEqual(1)
    expect(boxes.status!.y).toBeGreaterThanOrEqual(
      boxes.seal!.y + boxes.seal!.height,
    )
    if (viewport.width === 1440) {
      expect(Math.abs(boxes.save!.y - boxes.preview!.y)).toBeLessThanOrEqual(1)
      expect(Math.abs(boxes.save!.y - boxes.seal!.y)).toBeLessThanOrEqual(1)
    }
  }
})

test('DoD: seal without sort_contract gives a clear refusal and creates no revision', async ({
  page,
}) => {
  const slug = await negativeDraft(page)
  await sql(page, 'SELECT order_id AS id FROM orders')
  expect((await preview(page, slug)).status()).toBe(200)
  await expect(
    page.getByRole('status').filter({ hasText: 'Предпросмотр завершён' }),
  ).toBeVisible()
  const response = await action(page, slug, 'Seal')
  expect(response.status()).toBe(422)
  expect((await response.json()).error_class).toBe('sql_rejected')
  await expect(
    page.locator('[data-message-key="seal.sort_contract_required"]'),
  ).toContainText(/сортиров/i)
  expect((await history(page, slug)).items).toEqual([])
})

test('DoD: parser error displays the server line and column after Cyrillic', async ({
  page,
}) => {
  const slug = await negativeDraft(page)
  await sql(page, 'SELECT\n  1 AS "Привет",\n  2 AS "Мир" FROM WHERE')
  const response = await preview(page, slug)
  expect(response.status()).toBe(422)
  const error = await response.json()
  expect(error.details.message_key).toBe('parse_error')
  const { line, column } = error.details.position
  expect(line).toBe(3)
  expect(column).toBeGreaterThan(0)
  await expect(page.locator('[data-message-key="parse_error"]')).toContainText(
    `строка ${line}, столбец ${column}`,
  )
  await expect(
    page.getByRole('textbox', { name: 'SQL запроса', exact: true }),
  ).toBeFocused()
  await expect(page.locator('.cm-lintRange-error')).toBeVisible()
})

test('DoD: second editor receives 409, sees winner SQL and loads it without overwriting', async ({
  page,
  browser,
}) => {
  const slug = await negativeDraft(page)
  const context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  })
  try {
    const other = await context.newPage()
    await login(other)
    await other.goto(`/authoring/${slug}`)
    await expect(
      other.getByRole('textbox', { name: 'SQL запроса', exact: true }),
    ).toBeVisible()
    await sql(page, 'SELECT 11 AS winner')
    const winner = await save(page, slug)
    expect(winner.status()).toBe(200)
    const version = (await winner.json()).version
    await sql(other, 'SELECT 22 AS loser')
    const loser = await save(other, slug)
    expect(loser.status()).toBe(409)
    expect((await loser.json()).error_class).toBe('conflict')
    const dialog = other.getByRole('dialog')
    await expect(dialog.getByLabel('SQL другой сессии')).toHaveValue(
      'SELECT 11 AS winner',
    )
    await expect(dialog.getByLabel('Ваш SQL')).toHaveValue('SELECT 22 AS loser')
    await dialog
      .getByRole('button', { name: 'Загрузить актуальную версию' })
      .click()
    await expect(
      other.getByRole('textbox', { name: 'SQL запроса', exact: true }),
    ).toHaveText('SELECT 11 AS winner')
    const server = await other.request.get(`/api/v1/reports/${slug}/draft`)
    expect(await server.json()).toMatchObject({
      version,
      sql_text: 'SELECT 11 AS winner',
    })
    expect(await other.pageErrors()).toEqual([])
  } finally {
    await context.close()
  }
})
