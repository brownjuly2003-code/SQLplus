import { writeFile } from 'node:fs/promises'
import AxeBuilder from '@axe-core/playwright'
import {
  expect,
  test,
  type Page,
  type Response,
  type TestInfo,
} from '@playwright/test'
import { screenshotPath } from './screenshots'
import { keepStreamBodies, streamText } from './stream-body'
import {
  parseSearch,
  reportSearch,
  stringifySearch,
} from '../src/lib/report-state'

// The drill carriers of report_fixture.py. «Категории: переходы» has two links
// on category_id, one on odd_id, which is NULL in every second row, and one on
// category_name that leads to the report itself.
const categories = {
  slug: 'drill_categories',
  params: {},
  sort: [],
  offset: 0,
}

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

const cell = (page: Page, row: number, column: string) =>
  page.locator(`[row-id="${row}"] [col-id="${column}"]`)
const link = (page: Page, row: number, column: string) =>
  cell(page, row, column).locator('.report-cell-link')
const state = (page: Page) =>
  reportSearch(parseSearch(new URL(page.url()).search))
const trail = (page: Page) =>
  page.getByRole('navigation', { name: 'Путь переходов' })
const heading = (page: Page, name: string) =>
  page.getByRole('heading', { level: 1, name, exact: true })

type Call = { slug: string; kind: string; body: Record<string, unknown> }

/** Every run and drill the page asks for, in the order of the requests. */
function watch(page: Page) {
  const calls: Call[] = []
  page.on('request', (request) => {
    const match = /\/api\/v1\/reports\/([^/]+)\/(run|drill)$/.exec(
      request.url(),
    )
    if (match)
      calls.push({
        slug: match[1]!,
        kind: match[2]!,
        body: request.postDataJSON(),
      })
  })
  return calls
}
const drills = (calls: Call[]) => calls.filter((call) => call.kind === 'drill')
const runs = (calls: Call[]) => calls.filter((call) => call.kind === 'run')

async function records(response: Response) {
  return (await streamText(response))
    .trimEnd()
    .split('\n')
    .map((line) => JSON.parse(line))
}

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})
test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('S8b drill: a cell link runs the target once and opens it over the frame it left', async ({
  page,
}) => {
  await login(page)
  const calls = watch(page)
  await page.goto('/r/drill_categories')
  await expect(cell(page, 0, 'category_name')).toHaveText('Beverages')
  // A link is where the server has given one: a NULL trigger is plain text.
  await expect(link(page, 0, 'odd_id')).toHaveText('1')
  await expect(link(page, 0, 'odd_id')).toHaveAttribute(
    'title',
    'Товары нечётной категории',
  )
  await expect(cell(page, 1, 'odd_id')).toHaveText('—')
  await expect(link(page, 1, 'odd_id')).toHaveCount(0)
  await expect(link(page, 1, 'category_id')).toHaveAttribute(
    'title',
    'Переходы',
  )
  await expect(link(page, 1, 'category_name')).toHaveAttribute(
    'title',
    'Категории начиная с этой',
  )
  // The button is reached through its cell and adds no Tab stop to the grid.
  await expect(link(page, 0, 'odd_id')).toHaveAttribute('tabindex', '-1')

  const header = page.getByRole('columnheader', { name: 'Категория' })
  await header.click()
  await expect.poll(() => state(page).sort?.[0]?.direction).toBe('asc')
  await expect(header).toHaveAttribute('aria-sort', 'ascending')
  await header.click()
  await expect.poll(() => state(page).sort?.[0]?.direction).toBe('desc')
  await expect(cell(page, 0, 'category_name')).toHaveText('Seafood')
  await expect(link(page, 1, 'odd_id')).toHaveText('7')
  const sort = [
    {
      column: 'category_name',
      direction: 'desc' as const,
      nulls: 'last' as const,
    },
  ]
  expect(state(page)).toEqual({ sort })
  const saved = page.url()

  const drilled = page.waitForResponse(
    '**/api/v1/reports/drill_categories/drill',
  )
  await link(page, 1, 'odd_id').click()
  const answer = await records(await drilled)
  await expect(page).toHaveURL(/\/r\/drill_products\?/)
  expect(state(page)).toEqual({
    params: { category_id: 7 },
    path: [{ ...categories, sort }],
  })
  await expect(heading(page, 'Товары категории')).toBeFocused()
  await expect(page.getByLabel('category_id', { exact: true })).toHaveValue('7')
  const rows = answer.filter((line) => line.type === 'row')
  expect(rows.length).toBeGreaterThan(0)
  await expect(cell(page, 0, 'category_id')).toHaveText('7')
  await expect(cell(page, 0, 'product_name')).toHaveText(
    String(rows[0].values[1]),
  )
  await expect(page.locator('.report-run-status')).toContainText(
    `Загружено ${rows.length} строк`,
  )
  await expect(page.locator('.report-trace code')).toHaveText(
    answer[0].trace_id,
  )
  expect(drills(calls)).toEqual([
    {
      slug: 'drill_categories',
      kind: 'drill',
      body: {
        source_revision_id: expect.stringMatching(/^[1-9][0-9]*$/),
        link_id: expect.stringMatching(/^[1-9][0-9]*$/),
        values: { category_id: 7, category_name: 'Produce', odd_id: 7 },
        offset: 0,
        page_size: 100,
      },
    },
  ])
  // The answer to the drill is the first page of the target: the target is
  // not run again for the rows the drill has just returned.
  expect(calls.filter((call) => call.slug === 'drill_products')).toEqual([])

  const crumbs = trail(page).getByRole('link')
  await expect(crumbs).toHaveText([
    'Каталог',
    'Категории: переходы',
    'Товары категории',
  ])
  await expect(crumbs.last()).toHaveAttribute('aria-current', 'page')
  expect(
    new URL((await crumbs.nth(1).getAttribute('href'))!, page.url()).href,
  ).toBe(saved)

  // Back restores the frame from its URL and runs it; only the navigation of
  // the drill itself brings an answer, so Forward and a reload run the target.
  const target = page.url()
  const before = runs(calls).length
  await page.goBack()
  await expect(page).toHaveURL(saved)
  await expect(cell(page, 0, 'category_name')).toHaveText('Seafood')
  await expect(
    page.getByRole('columnheader', { name: 'Категория' }),
  ).toHaveAttribute('aria-sort', 'descending')
  await expect(trail(page)).toHaveCount(0)
  await expect(page.locator('.report-back')).toBeVisible()
  expect(runs(calls).slice(before)).toMatchObject([
    { slug: 'drill_categories', body: { parameters: {}, sort, offset: 0 } },
  ])
  await page.goForward()
  await expect(page).toHaveURL(target)
  await expect(cell(page, 0, 'category_id')).toHaveText('7')
  await expect(heading(page, 'Товары категории')).toBeFocused()
  await page.reload()
  await expect(cell(page, 0, 'category_id')).toHaveText('7')
  await expect(trail(page).getByRole('link')).toHaveText([
    'Каталог',
    'Категории: переходы',
    'Товары категории',
  ])
  expect(calls.filter((call) => call.slug === 'drill_products')).toMatchObject(
    Array(2).fill({
      kind: 'run',
      body: { parameters: { category_id: 7 }, offset: 0 },
    }),
  )
  expect(drills(calls)).toHaveLength(1)
})

test('S8b drill: Enter on a cell follows its only link and opens a menu for several', async ({
  page,
}) => {
  await login(page)
  const calls = watch(page)
  const loaded = page.waitForResponse('**/api/v1/reports/drill_categories/run')
  await page.goto('/r/drill_categories')
  const served = (await records(await loaded)).filter(
    (line) => line.type === 'row',
  )
  await expect(cell(page, 1, 'category_name')).toHaveText('Condiments')
  const saved = page.url()
  const offered = served[1].links.filter(
    (item: { trigger_column: string }) => item.trigger_column === 'category_id',
  )
  expect(
    offered.map((item: { label: string; target_slug: string }) => [
      item.label,
      item.target_slug,
    ]),
  ).toEqual([
    ['Товары категории', 'drill_products'],
    ['Поставщики категории', 'drill_suppliers'],
  ])

  // A cell without a link takes the focus and Enter does nothing there; the
  // arrows of the grid lead to the trigger cells.
  await cell(page, 1, 'odd_id').focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('ArrowLeft')
  await expect(cell(page, 1, 'category_name')).toBeFocused()
  await page.keyboard.press('ArrowLeft')
  await expect(cell(page, 1, 'category_id')).toBeFocused()

  const items = page.getByRole('menu').getByRole('menuitem')
  await page.keyboard.press('Enter')
  await expect(items).toHaveText(['Товары категории', 'Поставщики категории'])
  await expect(items.first()).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
  await expect(cell(page, 1, 'category_id')).toBeFocused()

  // A held Enter opens the menu and does not pick the item under the focus.
  await page.keyboard.down('Enter')
  await expect(items.first()).toBeFocused()
  await page.keyboard.down('Enter')
  await page.keyboard.up('Enter')
  await expect(page.getByRole('menu')).toHaveAttribute('data-state', 'open')
  await expect(items.first()).toBeFocused()
  expect(drills(calls)).toEqual([])
  expect(page.url()).toBe(saved)

  await page.keyboard.press('ArrowDown')
  await expect(items.last()).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/r\/drill_suppliers\?/)
  expect(state(page)).toEqual({
    params: { category_id: 2 },
    path: [categories],
  })
  await expect(heading(page, 'Поставщики категории')).toBeFocused()
  await expect(cell(page, 0, 'company_name')).not.toBeEmpty()
  expect(drills(calls)).toMatchObject([
    {
      slug: 'drill_categories',
      body: {
        link_id: offered[1].revision_link_id,
        values: { category_id: 2, category_name: 'Condiments', odd_id: null },
      },
    },
  ])
  expect(runs(calls).map((call) => call.slug)).toEqual(['drill_categories'])

  // The only link of a cell is followed by Enter at once.
  await page.goBack()
  await expect(page).toHaveURL(saved)
  await expect(cell(page, 1, 'category_name')).toHaveText('Condiments')
  await cell(page, 1, 'odd_id').focus()
  await page.keyboard.press('ArrowLeft')
  await expect(cell(page, 1, 'category_name')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect
    .poll(() => state(page))
    .toEqual({ params: { from_id: 2 }, path: [categories] })
  await expect(cell(page, 0, 'category_id')).toHaveText('2')
  await expect(page.locator('.report-run-status')).toContainText(
    'Загружено 7 строк',
  )
  await expect(heading(page, 'Категории: переходы')).toBeFocused()
  await expect(page.getByLabel('from_id', { exact: true })).toHaveValue('2')

  // The same menu is opened by the pointer. It locks nothing around it: a
  // second click on the link closes it, and a click elsewhere closes it and
  // leaves the focus where the pointer has put it.
  await page.goBack()
  await expect(page).toHaveURL(saved)
  await expect(cell(page, 0, 'category_id')).toHaveText('1')
  await link(page, 0, 'category_id').click()
  await expect(items).toHaveCount(2)
  await link(page, 0, 'category_id').click()
  await expect(page.getByRole('menu')).toHaveCount(0)
  await link(page, 0, 'category_id').click()
  await expect(items).toHaveCount(2)
  await cell(page, 1, 'odd_id').click()
  await expect(page.getByRole('menu')).toHaveCount(0)
  await expect(cell(page, 1, 'odd_id')).toBeFocused()
  expect(drills(calls)).toHaveLength(2)
  await link(page, 0, 'category_id').click()
  await expect(items).toHaveCount(2)
  await items.first().click()
  await expect(page).toHaveURL(/\/r\/drill_products\?/)
  expect(state(page)).toEqual({
    params: { category_id: 1 },
    path: [categories],
  })
  await expect(cell(page, 0, 'category_id')).toHaveText('1')
  expect(drills(calls)).toHaveLength(3)
})

test('S8b drill: a refused drill is announced and leaves the frame and the focus in place', async ({
  page,
}) => {
  await login(page)
  const calls = watch(page)
  await page.goto('/r/drill_categories')
  await expect(cell(page, 2, 'category_name')).toHaveText('Confections')
  const saved = page.url()
  // The server answers every refused link with the same envelope.
  await page.route(
    '**/api/v1/reports/drill_categories/drill',
    (route) =>
      route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({
          error_class: 'denied',
          message: 'Недостаточно прав',
          details: { message_key: 'auth.denied' },
          trace_id: '00000000-0000-4000-8000-0000000000d8',
        }),
      }),
    { times: 1 },
  )
  await cell(page, 2, 'category_id').focus()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowRight')
  await expect(cell(page, 2, 'odd_id')).toBeFocused()
  await page.keyboard.press('Enter')
  const alert = page.getByRole('alert')
  await expect(alert).toHaveAttribute('data-message-key', 'run.denied')
  await expect(alert).toContainText('Нет прав на выполнение отчёта.')
  await expect(cell(page, 2, 'odd_id')).toBeFocused()
  expect(page.url()).toBe(saved)
  // A refusal is not an empty grid: the rows of the frame stay.
  await expect(cell(page, 0, 'category_name')).toHaveText('Beverages')
  await expect(page.locator('.report-run-status')).toContainText(
    'Загружено 8 строк',
  )
  await expect(page.locator('.report-run-status')).not.toContainText(
    'Выполняется переход',
  )

  // The next attempt is a new request and it goes through.
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/r\/drill_products\?/)
  expect(state(page)).toEqual({
    params: { category_id: 3 },
    path: [categories],
  })
  await expect(cell(page, 0, 'category_id')).toHaveText('3')
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(drills(calls)).toHaveLength(2)
})

test('S8b drill: five frames are kept, the sixth drill is refused and every frame is a Back URL', async ({
  page,
}) => {
  await login(page)
  const calls = watch(page)
  await page.goto('/r/drill_categories')
  const urls: string[] = []
  for (let depth = 0; depth < 5; depth++) {
    await expect(cell(page, 0, 'category_id')).toHaveText(String(depth + 1))
    urls.push(page.url())
    await link(page, 1, 'category_name').click()
    await expect.poll(() => state(page).path?.length).toBe(depth + 1)
  }
  await expect(cell(page, 0, 'category_id')).toHaveText('6')
  expect(state(page)).toEqual({
    params: { from_id: 6 },
    path: [
      categories,
      ...[2, 3, 4, 5].map((from_id) => ({
        ...categories,
        params: { from_id },
      })),
    ],
  })
  expect(drills(calls)).toHaveLength(5)
  // Every target was opened with the answer to its drill.
  expect(runs(calls)).toHaveLength(1)

  const deep = page.url()
  await link(page, 1, 'category_name').click()
  const alert = page.getByRole('alert')
  await expect(alert).toHaveAttribute(
    'data-message-key',
    'report.drill_depth_limit',
  )
  await expect(alert).toContainText(
    'Достигнута максимальная глубина переходов: 5.',
  )
  expect(page.url()).toBe(deep)
  expect(drills(calls)).toHaveLength(5)
  await expect(cell(page, 0, 'category_id')).toHaveText('6')

  // No frame is dropped, and the breadcrumb leads to the URLs Back returns to.
  const crumbs = trail(page).getByRole('link')
  await expect(crumbs).toHaveText([
    'Каталог',
    ...Array(6).fill('Категории: переходы'),
  ])
  for (let index = 0; index < 5; index++)
    expect(
      new URL((await crumbs.nth(index + 1).getAttribute('href'))!, deep).href,
      `frame ${index}`,
    ).toBe(urls[index])

  await page.goBack()
  await expect(page).toHaveURL(urls[4]!)
  await expect(cell(page, 0, 'category_id')).toHaveText('5')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await trail(page).getByRole('link').nth(2).click()
  await expect(page).toHaveURL(urls[1]!)
  await expect(cell(page, 0, 'category_id')).toHaveText('2')
  await expect(heading(page, 'Категории: переходы')).toBeFocused()
  expect(drills(calls)).toHaveLength(5)
  expect(runs(calls).at(-1)).toMatchObject({
    slug: 'drill_categories',
    body: { parameters: { from_id: 2 }, offset: 0 },
  })
})

test('S8b drill: a drill into the same state opens a new frame with its own answer', async ({
  page,
}) => {
  await login(page)
  const calls = watch(page)
  const params = { from_id: 3 }
  await page.goto(`/r/drill_categories${stringifySearch({ params })}`)
  await expect(cell(page, 0, 'category_id')).toHaveText('3')
  const trace = page.locator('.report-trace code')
  const first = await trace.textContent()
  const drilled = page.waitForResponse(
    '**/api/v1/reports/drill_categories/drill',
  )
  await link(page, 0, 'category_name').click()
  const answer = await records(await drilled)
  await expect
    .poll(() => state(page))
    .toEqual({ params, path: [{ ...categories, params }] })
  expect(answer[0].trace_id).not.toBe(first)
  await expect(trace).toHaveText(answer[0].trace_id)
  await expect(cell(page, 0, 'category_id')).toHaveText('3')
  await expect(page.locator('.report-run-status')).toContainText(
    'Загружено 6 строк',
  )
  await expect(heading(page, 'Категории: переходы')).toBeFocused()
  expect(runs(calls)).toHaveLength(1)

  await page.goBack()
  await expect.poll(() => state(page)).toEqual({ params })
  await expect(trail(page)).toHaveCount(0)
  await expect.poll(() => runs(calls).length).toBe(2)
  await expect(trace).toHaveText(/^[0-9a-f-]{36}$/)
  await expect(trace).not.toHaveText(answer[0].trace_id)
  await expect(cell(page, 0, 'category_id')).toHaveText('3')
})

async function audit(page: Page, info: TestInfo, name: string) {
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
  const file = info.outputPath(`axe-${name}.json`)
  await writeFile(file, JSON.stringify(result, null, 2), 'utf8')
  await info.attach(`axe-${name}`, {
    path: file,
    contentType: 'application/json',
  })
  expect(result.violations, name).toEqual([])
  expect(result.incomplete, name).toEqual([])
}

for (const scene of ['light', 'dark', 'mobile'] as const) {
  test(`S8b drill: ${scene} link cells, menu and breadcrumb`, async ({
    page,
  }, info) => {
    const csp: string[] = []
    page.on('console', (message) => {
      if (message.text().includes('Content Security Policy'))
        csp.push(message.text().slice(-500))
    })
    await page.emulateMedia({ reducedMotion: 'reduce' })
    if (scene === 'mobile')
      await page.setViewportSize({ width: 390, height: 844 })
    await login(page)
    await page
      .getByLabel('Тема', { exact: true })
      .selectOption(scene === 'mobile' ? 'dark' : scene)
    await page.goto('/r/drill_categories')
    await expect(cell(page, 0, 'category_id')).toHaveText('1')
    await audit(page, info, `${scene}-source`)

    await cell(page, 0, 'category_id').focus()
    await page.keyboard.press('Enter')
    const items = page.getByRole('menu').getByRole('menuitem')
    await expect(items.first()).toBeFocused()
    await page.evaluate(() => document.fonts.ready)
    if (scene === 'light')
      await page.screenshot({
        path: screenshotPath('s8b-drill-light.png'),
        fullPage: true,
      })
    await page.keyboard.press('Enter')
    await expect(page).toHaveURL(/\/r\/drill_products\?/)
    await expect(cell(page, 0, 'category_id')).toHaveText('1')
    await expect(trail(page).getByRole('link')).toHaveCount(3)
    await audit(page, info, `${scene}-target`)
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true)
    await page.evaluate(() => window.scrollTo(0, 0))
    if (scene !== 'light')
      await page.screenshot({
        path: screenshotPath(`s8b-drill-${scene}.png`),
        fullPage: true,
      })
    expect(csp).toEqual([])
  })
}
