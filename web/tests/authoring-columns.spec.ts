import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import type { EditorDraft, PutDraftBody } from '../src/api/client'
import { screenshotPath } from './screenshots'

// Acceptance §4.1, using the real Northwind target provided by report_fixture.
const sales = `SELECT
  date_trunc('month', o.order_date)::date AS month,
  c.category_id AS category_id,
  c.category_name AS category_name,
  SUM(od.quantity)::integer AS units,
  SUM(od.unit_price * od.quantity * (1 - od.discount))::numeric(14,2) AS sales_amount,
  COUNT(DISTINCT o.order_id)::integer AS order_count
FROM orders AS o
JOIN order_details AS od ON od.order_id = o.order_id
JOIN products AS p ON p.product_id = od.product_id
JOIN categories AS c ON c.category_id = p.category_id
WHERE o.order_date >= :from_date
  AND o.order_date < :to_date
GROUP BY 1, 2, 3`
const labels = [
  'Месяц',
  'Код категории',
  'Категория',
  'Штук',
  'Сумма продаж',
  'Заказов',
]
const names = [
  'month',
  'category_id',
  'category_name',
  'units',
  'sales_amount',
  'order_count',
]
const config = {
  type: 'bar',
  x: 'month',
  y: 'sales_amount',
  series: 'category_name',
  stacked: false,
} as const

function body(draft: EditorDraft): PutDraftBody {
  return Object.fromEntries(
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
    ].map((key) => [key, draft[key as keyof EditorDraft]]),
  ) as PutDraftBody
}
async function draft(page: Page, slug: string): Promise<EditorDraft> {
  const response = await page.request.get(`/api/v1/reports/${slug}/draft`)
  expect(response.status()).toBe(200)
  return response.json()
}
async function tab(page: Page, name: string) {
  await page.getByRole('tab', { name, exact: true }).click()
  await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  )
}
function column(page: Page, name: string) {
  return page.getByRole('row', { name: new RegExp(`^${name} `) })
}
async function save(page: Page, slug: string) {
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/draft`) &&
      r.request().method() === 'PUT',
  )
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  const response = await pending
  expect(response.status()).toBe(200)
  const saved: EditorDraft = await response.json()
  await expect(
    page
      .getByRole('status')
      .filter({ hasText: `Версия ${saved.version} сохранена` }),
  ).toBeVisible()
  return { saved, csrf: response.request().headers()['x-csrf-token']! }
}
async function capture(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_author')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
  const slug = `columns_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`
  await page.goto('/authoring/new')
  await page
    .getByLabel('Источник данных', { exact: true })
    .selectOption({ label: 'northwind' })
  await page.getByLabel('Slug', { exact: true }).fill(slug)
  await page
    .getByLabel('Название', { exact: true })
    .fill('Продажи по месяцам и категориям')
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  await expect(page).toHaveURL(`/authoring/${slug}`)
  await tab(page, 'Колонки')
  await expect(
    page.locator('[data-message-key="draft.empty_columns"]'),
  ).toBeVisible()
  await tab(page, 'Дизайн')
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill(sales)
  for (const [name, value] of [
    ['from_date', '1996-07-01'],
    ['to_date', '1998-06-01'],
  ]) {
    await page
      .getByRole('button', { name: 'Добавить параметр', exact: true })
      .click()
    const row = page.getByRole('group', { name: /Параметр \d+/ }).last()
    await row.getByLabel('Имя', { exact: true }).fill(name!)
    await row.getByLabel('Тип PostgreSQL', { exact: true }).selectOption('date')
    await row.getByLabel('Обязательный', { exact: true }).check()
    await row.getByLabel('Без значения по умолчанию', { exact: true }).uncheck()
    await row.getByLabel('По умолчанию', { exact: true }).fill(value!)
  }
  const preview = page.waitForResponse((r) =>
    r.url().endsWith(`/reports/${slug}/preview`),
  )
  await page.getByRole('button', { name: 'Предпросмотр', exact: true }).click()
  expect((await preview).status()).toBe(200)
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByRole('status').filter({ hasText: 'Предпросмотр завершён' }),
  ).toBeVisible()
  return slug
}
async function chart(page: Page) {
  await tab(page, 'Визуализация')
  await page.getByLabel('Тип графика', { exact: true }).selectOption('bar')
  await page.getByLabel('Ось X', { exact: true }).selectOption('month')
  await page.getByLabel('Ось Y', { exact: true }).selectOption('sales_amount')
  await page.getByLabel('Серия', { exact: true }).selectOption('category_name')
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('valid REF-1 control: columns, sort, table chart_config and budgets round-trip unchanged', async ({
  page,
}) => {
  const slug = await capture(page)
  const captured = await draft(page, slug)
  await tab(page, 'Колонки')
  await expect(
    page.getByText('без tie-breaker отчёт нельзя запечатать', { exact: true }),
  ).toBeVisible()
  for (let i = 0; i < names.length; i++) {
    const row = column(page, names[i]!)
    await row.getByLabel('Подпись', { exact: true }).fill(labels[i]!)
    await row.getByLabel('Сортировка', { exact: true }).check()
    await expect(
      row.getByLabel('Триггер ссылки', { exact: true }),
    ).not.toBeChecked()
    await expect(
      row.getByLabel('Триггер ссылки', { exact: true }),
    ).toBeDisabled()
  }
  await column(page, 'month').getByLabel('Ключ', { exact: true }).check()
  await column(page, 'category_id').getByLabel('Ключ', { exact: true }).check()
  await column(page, 'month')
    .getByLabel('Формат', { exact: true })
    .selectOption('date')
  await column(page, 'sales_amount')
    .getByLabel('Формат', { exact: true })
    .selectOption('number')
  await column(page, 'sales_amount')
    .getByLabel('Десятичные знаки', { exact: true })
    .selectOption('2')
  await expect(
    column(page, 'month')
      .getByLabel('Формат', { exact: true })
      .locator('option'),
  ).toHaveText(['Нет', 'Обычный', 'Дата'])
  await expect(
    column(page, 'sales_amount')
      .getByLabel('Десятичные знаки', { exact: true })
      .locator('option'),
  ).toHaveText(['0', '1', '2', '3', '4', '5', '6'])
  for (const name of ['month', 'category_id']) {
    await page
      .getByRole('button', { name: 'Добавить сортировку', exact: true })
      .click()
    const item = page.getByRole('group', { name: /Сортировка \d+/ }).last()
    await item.getByLabel('Колонка', { exact: true }).selectOption(name)
    if (name === 'category_id')
      await item.getByLabel('Tie-breaker', { exact: true }).check()
  }
  await page
    .getByRole('group', { name: 'Сортировка 2', exact: true })
    .getByRole('button', { name: 'Выше', exact: true })
    .click()
  await page
    .getByRole('group', { name: 'Сортировка 1', exact: true })
    .getByRole('button', { name: 'Ниже', exact: true })
    .click()
  await chart(page)
  await expect(
    page.getByRole('radio', { name: 'Таблица', exact: true }),
  ).toBeChecked()
  await expect(
    page.getByRole('region', { name: 'График отчёта', exact: true }),
  ).toBeVisible()
  await tab(page, 'Дизайн')
  for (const [group, values] of [
    ['Бюджет отчёта', [300, 1048576, 32768, 4000, 4500]],
    ['Бюджет экспорта', [100000, 33554432, 32768, 30000, 40000]],
  ] as const) {
    for (const [i, key] of [
      'row_cap',
      'byte_cap',
      'cell_cap',
      'timeout_ms',
      'overall_timeout_ms',
    ].entries())
      await page
        .getByRole('group', { name: group, exact: true })
        .getByLabel(key, { exact: true })
        .fill(String(values[i]))
  }
  await page.getByLabel('Разрешить экспорт', { exact: true }).uncheck()
  const { saved } = await save(page, slug)
  expect(saved.schema_fingerprint).toBe(captured.schema_fingerprint)
  expect(saved.chart_config).toEqual(config)
  expect(saved.visualization).toBe('table')
  expect(saved.columns.map((c) => c.name)).toEqual(names)
  expect(saved.columns.map((c) => c.label)).toEqual(labels)
  expect(saved.columns.map((c) => c.position)).toEqual(
    captured.columns.map((c) => c.position),
  )
  expect(saved.columns.map((c) => c.is_key)).toEqual([
    true,
    true,
    false,
    false,
    false,
    false,
  ])
  expect(
    saved.columns.every(
      (c) =>
        c.visible &&
        c.sortable &&
        c.sensitivity === 'none' &&
        !c.is_link_trigger,
    ),
  ).toBe(true)
  expect(saved.columns[0]!.format).toEqual({ kind: 'date' })
  expect(saved.columns[4]!.format).toEqual({ kind: 'number', decimals: 2 })
  expect(saved.sort_contract).toEqual([
    { column: 'month', direction: 'asc', nulls: 'last', tie_breaker: false },
    {
      column: 'category_id',
      direction: 'asc',
      nulls: 'last',
      tie_breaker: true,
    },
  ])
  expect(saved.budget).toEqual({
    row_cap: 300,
    byte_cap: 1048576,
    cell_cap: 32768,
    timeout_ms: 4000,
    overall_timeout_ms: 4500,
  })
  expect(saved.export_budget).toEqual({
    row_cap: 100000,
    byte_cap: 33554432,
    cell_cap: 32768,
    timeout_ms: 30000,
    overall_timeout_ms: 40000,
  })
  expect(saved.export_allowed).toBe(false)
  await page.reload()
  expect(await draft(page, slug)).toEqual(saved)
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByLabel('Разрешить экспорт', { exact: true }),
  ).not.toBeChecked()
  for (const [group, values] of [
    ['Бюджет отчёта', saved.budget],
    ['Бюджет экспорта', saved.export_budget],
  ] as const)
    for (const [key, value] of Object.entries(values))
      await expect(
        page
          .getByRole('group', { name: group, exact: true })
          .getByLabel(key, { exact: true }),
      ).toHaveValue(String(value))
  await tab(page, 'Колонки')
  for (const c of saved.columns) {
    const row = column(page, c.name)
    await expect(row.getByLabel('Подпись', { exact: true })).toHaveValue(
      c.label,
    )
    await expect(row.getByLabel('Формат', { exact: true })).toHaveValue(
      c.format?.kind ?? '',
    )
    await expect(
      row.getByLabel('Чувствительность', { exact: true }),
    ).toHaveValue(c.sensitivity)
    await expect(row.getByLabel('Ключ', { exact: true })).toBeChecked({
      checked: c.is_key,
    })
    await expect(row.getByLabel('Видимая', { exact: true })).toBeChecked({
      checked: c.visible,
    })
    await expect(row.getByLabel('Сортировка', { exact: true })).toBeChecked({
      checked: c.sortable,
    })
    if (c.format?.kind === 'number' || c.format?.kind === 'percent')
      await expect(
        row.getByLabel('Десятичные знаки', { exact: true }),
      ).toHaveValue(String(c.format.decimals))
  }
  for (const [i, item] of saved.sort_contract!.entries()) {
    const row = page.getByRole('group', {
      name: `Сортировка ${i + 1}`,
      exact: true,
    })
    await expect(row.getByLabel('Колонка', { exact: true })).toHaveValue(
      item.column,
    )
    await expect(row.getByLabel('Направление', { exact: true })).toHaveValue(
      item.direction,
    )
    await expect(row.getByLabel('NULL', { exact: true })).toHaveValue(
      item.nulls,
    )
    await expect(row.getByLabel('Tie-breaker', { exact: true })).toBeChecked({
      checked: item.tie_breaker,
    })
  }
  await tab(page, 'Визуализация')
  for (const [label, value] of [
    ['Тип графика', config.type],
    ['Ось X', config.x],
    ['Ось Y', config.y],
    ['Серия', config.series],
  ])
    await expect(page.getByLabel(label!, { exact: true })).toHaveValue(value!)
  await expect(page.getByLabel('Накопление', { exact: true })).not.toBeChecked()
  await expect(
    page.getByRole('radio', { name: 'Таблица', exact: true }),
  ).toBeChecked()
  await expect(
    page.getByText(
      'Нет строк последнего успешного предпросмотра. Выполните предпросмотр на вкладке «Дизайн».',
      { exact: true },
    ),
  ).toBeVisible()
})

test('chart choices exclude nonnumeric, hidden and sensitive columns; both UI and API reject hidden config', async ({
  page,
}) => {
  const slug = await capture(page)
  await chart(page)
  const { saved, csrf } = await save(page, slug)
  const y = page.getByLabel('Ось Y', { exact: true })
  await expect(
    y.locator('option[value="month"], option[value="category_name"]'),
  ).toHaveCount(0)
  await tab(page, 'Колонки')
  await column(page, 'units')
    .getByLabel('Чувствительность', { exact: true })
    .selectOption('pii')
  await column(page, 'order_count')
    .getByLabel('Чувствительность', { exact: true })
    .selectOption('secret')
  await column(page, 'sales_amount')
    .getByLabel('Видимая', { exact: true })
    .uncheck()
  await column(page, 'category_name')
    .getByLabel('Видимая', { exact: true })
    .uncheck()
  await tab(page, 'Визуализация')
  await expect(
    y.locator(
      'option[value="units"], option[value="order_count"], option[value="sales_amount"]',
    ),
  ).toHaveCount(0)
  await expect(
    page
      .getByLabel('Серия', { exact: true })
      .locator('option[value="category_name"]'),
  ).toHaveCount(0)
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'PUT') writes.push(r.url())
  })
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(y).toBeFocused()
  await expect(y).toHaveAttribute('aria-invalid', 'true')
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  expect(writes).toEqual([])
  const response = await page.request.put(`/api/v1/reports/${slug}/draft`, {
    headers: { 'x-csrf-token': csrf },
    data: {
      ...body(saved),
      columns: saved.columns.map((c) =>
        c.name === 'sales_amount' ? { ...c, visible: false } : c,
      ),
    },
  })
  expect(response.status()).toBe(400)
  expect((await response.json()).error_class).toBe('invalid_request')
  expect(await draft(page, slug)).toEqual(saved)
})

test('tie-breaker requires key, can be removed, and its absence does not block saving', async ({
  page,
}) => {
  const slug = await capture(page)
  await tab(page, 'Колонки')
  await column(page, 'month').getByLabel('Сортировка', { exact: true }).check()
  await page
    .getByRole('button', { name: 'Добавить сортировку', exact: true })
    .click()
  const item = page.getByRole('group', { name: 'Сортировка 1', exact: true })
  await item.getByLabel('Колонка', { exact: true }).selectOption('month')
  await expect(item.getByLabel('Tie-breaker', { exact: true })).toBeDisabled()
  await column(page, 'month').getByLabel('Ключ', { exact: true }).check()
  await item.getByLabel('Tie-breaker', { exact: true }).check()
  await column(page, 'month').getByLabel('Ключ', { exact: true }).uncheck()
  await expect(
    item.getByLabel('Tie-breaker', { exact: true }),
  ).not.toBeChecked()
  await expect(item.getByLabel('Tie-breaker', { exact: true })).toBeDisabled()
  expect((await save(page, slug)).saved.sort_contract![0]!.tie_breaker).toBe(
    false,
  )
  await item.getByRole('button', { name: 'Удалить', exact: true }).click()
  expect((await save(page, slug)).saved.sort_contract).toEqual([])
})

test('presentation preserves capture; SQL clears it; incomplete chart and invalid budgets focus fields', async ({
  page,
}) => {
  const slug = await capture(page)
  const captured = await draft(page, slug)
  await tab(page, 'Визуализация')
  await page.getByRole('radio', { name: 'График', exact: true }).check()
  await expect(page.getByLabel('Ось X', { exact: true })).toBeFocused()
  await expect(page.getByLabel('Ось X', { exact: true })).toHaveAttribute(
    'aria-invalid',
    'true',
  )
  await chart(page)
  await page.getByLabel('Тип графика', { exact: true }).selectOption('line')
  await page.getByLabel('Серия', { exact: true }).selectOption('')
  await expect(page.getByLabel('Накопление', { exact: true })).toBeDisabled()
  const line = await save(page, slug)
  expect(line.saved.chart_config).toEqual({
    ...config,
    type: 'line',
    series: null,
  })
  expect(line.saved.schema_fingerprint).toBe(captured.schema_fingerprint)
  await tab(page, 'Колонки')
  await column(page, 'month')
    .getByLabel('Подпись', { exact: true })
    .fill('Период')
  expect((await save(page, slug)).saved.schema_fingerprint).toBe(
    captured.schema_fingerprint,
  )
  await tab(page, 'Дизайн')
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
  ).toBeVisible()
  const cap = page
    .getByRole('group', { name: 'Бюджет отчёта', exact: true })
    .getByLabel('row_cap', { exact: true })
  for (const value of ['0', '-1', '1.5', 'abc']) {
    await cap.fill(value)
    await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(cap).toHaveAttribute('aria-invalid', 'true')
    await expect(cap).toBeFocused()
  }
  await cap.fill('')
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill(sales + '\n-- changed')
  await expect(
    page.locator('[data-message-key="draft.empty_columns"]'),
  ).toBeVisible()
  expect((await save(page, slug)).saved.schema_fingerprint).toBeNull()
  expect((await draft(page, slug)).schema_fingerprint).toBeNull()
})

test('presentation edits during PUT survive its response and retain the capture', async ({
  page,
}) => {
  const slug = await capture(page)
  const captured = await draft(page, slug)
  await tab(page, 'Колонки')
  const label = column(page, 'month').getByLabel('Подпись', { exact: true })
  await label.fill('Отправленная подпись')
  let release!: () => void
  let reached!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  const fetched = new Promise<void>((resolve) => {
    reached = resolve
  })
  await page.route(`**/reports/${slug}/draft`, async (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    const response = await route.fetch()
    reached()
    await held
    await route.fulfill({ response })
  })
  try {
    const response = page.waitForResponse(
      (r) =>
        r.url().endsWith(`/reports/${slug}/draft`) &&
        r.request().method() === 'PUT',
    )
    await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await fetched
    await label.fill('Правка во время сохранения')
    release()
    const saved: EditorDraft = await (await response).json()
    await expect(
      page
        .getByRole('status')
        .filter({ hasText: `Версия ${saved.version} сохранена` }),
    ).toContainText('Есть несохранённые изменения')
    await expect(label).toHaveValue('Правка во время сохранения')
    expect((await draft(page, slug)).columns[0]!.label).toBe(
      'Отправленная подпись',
    )
    expect(saved.schema_fingerprint).toBe(captured.schema_fingerprint)
  } finally {
    release()
    await page.unroute(`**/reports/${slug}/draft`)
  }
  expect((await save(page, slug)).saved.columns[0]!.label).toBe(
    'Правка во время сохранения',
  )
})

test('PUT invalid_request details select the field, otherwise focus the active tab first control', async ({
  page,
}) => {
  const slug = await capture(page)
  await tab(page, 'Колонки')
  await page.route(`**/reports/${slug}/draft`, async (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    await route.fulfill({
      status: 400,
      contentType: 'application/json',
      body: JSON.stringify({
        error_class: 'invalid_request',
        message: '',
        details: { field: 'columns.4.label' },
        trace_id: 'fixture',
      }),
    })
  })
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(
    column(page, 'sales_amount').getByLabel('Подпись', { exact: true }),
  ).toBeFocused()
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  await page.unroute(`**/reports/${slug}/draft`)
  await tab(page, 'Визуализация')
  await page.route(`**/reports/${slug}/draft`, async (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    await route.fulfill({
      status: 400,
      contentType: 'application/json',
      body: JSON.stringify({
        error_class: 'invalid_request',
        message: '',
        details: {},
        trace_id: 'fixture',
      }),
    })
  })
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(
    page.getByRole('radio', { name: 'Таблица', exact: true }),
  ).toBeFocused()
})

for (const trigger of ['button', 'shortcut', 'sql-shortcut']) {
  test(`Preview ${trigger}: invalid label retains editable capture without requests`, async ({
    page,
  }) => {
    const slug = await capture(page)
    const captured = await draft(page, slug)
    await tab(page, 'Колонки')
    const label = column(page, 'month').getByLabel('Подпись', { exact: true })
    await label.fill('')
    const requests: string[] = []
    page.on('request', (request) => {
      if (['PUT', 'POST'].includes(request.method()))
        requests.push(request.url())
    })
    if (trigger === 'button')
      await page
        .getByRole('button', { name: 'Предпросмотр', exact: true })
        .click()
    else if (trigger === 'shortcut') await label.press('Control+Enter')
    else {
      await tab(page, 'Дизайн')
      await page
        .getByRole('textbox', { name: 'SQL запроса', exact: true })
        .press('Control+Enter')
    }
    await expect(label).toBeFocused()
    await expect(label).toHaveAttribute('aria-invalid', 'true')
    expect(requests).toEqual([])
    await label.fill('Исправленная подпись')
    const saved = (await save(page, slug)).saved
    expect(saved.columns[0]!.label).toBe('Исправленная подпись')
    expect(saved.schema_fingerprint).toBe(captured.schema_fingerprint)
    await expect(label).toHaveValue('Исправленная подпись')
  })
}

test('pre-Preview save keeps capture and focuses the column on server 400', async ({
  page,
}) => {
  const slug = await capture(page)
  await tab(page, 'Колонки')
  const label = column(page, 'month').getByLabel('Подпись', { exact: true })
  await label.fill('Новая подпись')
  await tab(page, 'Дизайн')
  let puts = 0
  let posts = 0
  page.on('request', (request) => {
    if (request.url().endsWith(`/reports/${slug}/preview`)) posts++
  })
  await page.route(`**/reports/${slug}/draft`, async (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    puts++
    await route.fulfill({
      status: 400,
      contentType: 'application/json',
      body: JSON.stringify({
        error_class: 'invalid_request',
        message: '',
        details: { field: 'columns.0.label' },
        trace_id: 'fixture',
      }),
    })
  })
  await page.getByRole('button', { name: 'Предпросмотр', exact: true }).click()
  await expect(label).toBeFocused()
  await expect(label).toHaveValue('Новая подпись')
  await expect(
    page.locator('[data-message-key="request.invalid"]'),
  ).toBeVisible()
  expect(puts).toBe(1)
  expect(posts).toBe(0)
})

test('pre-Preview presentation save never confirms capture during pending or failed Preview', async ({
  page,
}) => {
  const slug = await capture(page)
  await tab(page, 'Колонки')
  await column(page, 'month')
    .getByLabel('Подпись', { exact: true })
    .fill('Период')
  await tab(page, 'Дизайн')
  let release!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  let reached!: () => void
  const started = new Promise<void>((resolve) => {
    reached = resolve
  })
  await page.route(`**/reports/${slug}/preview`, async (route) => {
    reached()
    await held
    await route.abort('connectionfailed')
  })
  try {
    await page
      .getByRole('button', { name: 'Предпросмотр', exact: true })
      .click()
    await started
    await expect(
      page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
    ).toHaveCount(0)
    await tab(page, 'Колонки')
    await expect(
      page.locator('[data-message-key="draft.empty_columns"]'),
    ).toBeVisible()
    release()
    await expect(
      page.getByRole('button', { name: 'Предпросмотр', exact: true }),
    ).toBeEnabled()
    await expect(
      page.locator('[data-message-key="draft.empty_columns"]'),
    ).toBeVisible()
    await tab(page, 'Дизайн')
    await expect(
      page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
    ).toHaveCount(0)
  } finally {
    release()
    await page.unroute(`**/reports/${slug}/preview`)
  }
})

async function accessible(
  page: Page,
  info: TestInfo,
  name: string,
  include?: string,
) {
  const builder = new AxeBuilder({ page }).withTags([
    'wcag2a',
    'wcag2aa',
    'wcag21a',
    'wcag21aa',
    'wcag22a',
    'wcag22aa',
  ])
  if (include) builder.include(include)
  const result = await builder.analyze()
  const path = info.outputPath(`axe-${name}.json`)
  await writeFile(path, JSON.stringify(result, null, 2), 'utf8')
  await info.attach(name, { path, contentType: 'application/json' })
  expect(result.violations).toEqual([])
  return result
}
for (const scene of ['light', 'dark', 'narrow']) {
  test(`columns and visualization ${scene}: WCAG 2.2, CSP and contained scrolling`, async ({
    page,
  }, info) => {
    await page.addInitScript(() => {
      Object.assign(window, { columnsCsp: [] as string[] })
      document.addEventListener('securitypolicyviolation', (event) =>
        (window as unknown as { columnsCsp: string[] }).columnsCsp.push(
          event.violatedDirective,
        ),
      )
    })
    await capture(page)
    await chart(page)
    await page
      .getByLabel('Тема', { exact: true })
      .selectOption(scene === 'light' ? 'light' : 'dark')
    if (scene === 'narrow')
      await page.setViewportSize({ width: 390, height: 844 })
    for (const name of ['Колонки', 'Визуализация']) {
      await tab(page, name)
      const result = await accessible(page, info, `${scene}-${name}`)
      if (scene === 'narrow') {
        // Same reviewed offscreen tab reason as authoring.spec.ts. Table
        // controls are checked separately after scrolling them fully into view.
        let visibleIndex = 0
        for (const entry of result.incomplete) {
          expect(entry.id).toBe('color-contrast')
          for (const node of entry.nodes) {
            const target = page.locator(String(node.target[0]))
            expect(
              await target.evaluate(
                (element) =>
                  !!element.closest('[role="tablist"], .author-columns-scroll'),
              ),
            ).toBe(true)
            for (const check of [...node.any, ...node.all, ...node.none]) {
              expect(check.id).toBe('color-contrast')
              expect(check.data).toMatchObject({
                messageKey: 'elmPartiallyObscured',
              })
            }
            await target.scrollIntoViewIfNeeded()
            const visible = await accessible(
              page,
              info,
              `${scene}-${name}-visible-${visibleIndex++}`,
              String(node.target[0]),
            )
            expect(visible.incomplete).toEqual([])
          }
        }
      } else expect(result.incomplete).toEqual([])
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true)
      await page.screenshot({
        path: screenshotPath(
          `s7a3-${scene}-${name === 'Колонки' ? 'columns' : 'visualization'}.png`,
        ),
        fullPage: true,
      })
    }
    expect(
      await page.evaluate(
        () => (window as unknown as { columnsCsp: string[] }).columnsCsp,
      ),
    ).toEqual([])
  })
}
