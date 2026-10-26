import AxeBuilder from '@axe-core/playwright'
import { randomUUID } from 'node:crypto'
import {
  expect,
  test as base,
  type APIRequestContext,
  type Page,
} from '@playwright/test'
import { action, login, save, tab, column, preview } from './authoring-helpers'

type Draft = {
  version: number
  columns: {
    name: string
    visible: boolean
    sensitivity: string
    is_link_trigger: boolean
  }[]
  links: {
    trigger_column: string
    target_report_id: string
    target_param_contract_hash: string
    mapping: Record<string, string>
    label: string
    mode: string
  }[]
  [key: string]: unknown
}
function replacement(draft: Draft) {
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
    ].map((key) => [
      key,
      key === 'links'
        ? draft.links.map(
            ({
              trigger_column,
              target_report_id,
              target_param_contract_hash,
              mapping,
              label,
              mode,
            }) => ({
              trigger_column,
              target_report_id,
              target_param_contract_hash,
              mapping,
              label,
              mode,
            }),
          )
        : draft[key],
    ]),
  )
}
const parameter = (
  name: string,
  required: boolean,
  default_value: number | null,
  position: number,
) => ({
  name,
  pg_type: 'integer',
  ui_type: 'number',
  required,
  default_value,
  position,
  allowed_values: null,
  sensitivity: 'none',
})
type Fixture = {
  request: APIRequestContext
  headers: Record<string, string>
  source: string
  target: string
  draft: (slug: string) => Promise<Draft>
  write: (slug: string, draft: Draft) => Promise<Draft>
  publish: (slug: string) => Promise<void>
  retire: (slug: string) => Promise<void>
}
const test = base.extend<{ links: Fixture }>({
  links: async ({ browser, baseURL }, use) => {
    const context = await browser.newContext({ baseURL })
    const request = context.request
    const auth = await request.post('/api/v1/auth/login', {
      data: { login: 'acc_author', password: 'SQLplus-browser-fixture-2026' },
    })
    expect(auth.status(), 'fixture author login').toBe(200)
    const headers = { 'x-csrf-token': (await auth.json()).csrf_token }
    const suffix = randomUUID().replaceAll('-', '')
    const source = `s7b1_source_${suffix}`
    const target = `s7b1_target_${suffix}`
    const draft = async (slug: string): Promise<Draft> => {
      const response = await request.get(`/api/v1/reports/${slug}/draft`)
      expect(response.status(), `read draft ${slug}`).toBe(200)
      return response.json()
    }
    const write = async (slug: string, value: Draft): Promise<Draft> => {
      const response = await request.put(`/api/v1/reports/${slug}/draft`, {
        headers,
        data: replacement(value),
      })
      expect(
        response.status(),
        `replace draft ${slug}: ${await response.text()}`,
      ).toBe(200)
      return response.json()
    }
    const publish = async (slug: string) => {
      const value = await draft(slug)
      const sealed = await request.post(`/api/v1/reports/${slug}/seal`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { version: value.version },
      })
      expect(
        sealed.status(),
        `fixture seal ${slug}: ${await sealed.text()}`,
      ).toBe(201)
      const response = await request.post(`/api/v1/reports/${slug}/publish`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { revision_id: (await sealed.json()).revision_id },
      })
      expect(
        response.status(),
        `fixture publish ${slug}: ${await response.text()}`,
      ).toBe(200)
    }
    const retire = async (slug: string) => {
      const view = await request.get(`/api/v1/reports/${slug}`)
      if (view.status() !== 200) return
      const revision_id = (await view.json()).report.published_revision_id
      if (!revision_id) return
      const response = await request.post(`/api/v1/reports/${slug}/retire`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { revision_id },
      })
      expect(response.status(), `cleanup retire ${slug}`).toBe(200)
    }
    try {
      const choices = await request.get('/api/v1/connections')
      expect(choices.status()).toBe(200)
      const connection = (await choices.json()).items.find(
        (c: { name: string }) => c.name === 'northwind',
      )
      expect(connection, 'northwind fixture connection').toBeDefined()
      for (const slug of [source, target]) {
        const created = await request.post('/api/v1/reports', {
          headers,
          data: {
            connection_id: connection.connection_id,
            slug,
            title: slug === target ? `Цель ${suffix}` : `Источник ${suffix}`,
            folder: 'S7b1',
          },
        })
        expect(created.status()).toBe(201)
        let value = await draft(slug)
        value.sql_text =
          slug === source
            ? "SELECT 1::integer AS id, 2::integer AS auxiliary, 'private'::text AS pii, 3::integer AS hidden, 'secret'::text AS secret"
            : 'SELECT CAST(COALESCE(:id, 1) AS integer) AS id, CAST(:extra AS integer) AS extra'
        value.parameters =
          slug === source
            ? []
            : [
                parameter('id', true, null, 0),
                parameter('extra', false, null, 1),
              ]
        value = await write(slug, value)
        const result = await request.post(`/api/v1/reports/${slug}/preview`, {
          headers,
          data: {
            version: value.version,
            parameters: slug === source ? {} : { id: 1, extra: null },
          },
        })
        expect(result.status()).toBe(200)
        expect(
          JSON.parse((await result.text()).trim().split('\n').at(-1)!).error,
          'fixture Preview trailer',
        ).toBeNull()
        value = await draft(slug)
        value.columns = value.columns.map((c) => ({
          ...c,
          visible: c.name !== 'hidden',
          sensitivity: ['pii', 'secret'].includes(c.name) ? c.name : 'none',
          sortable: c.name === 'id',
          is_key: c.name === 'id',
        }))
        value.sort_contract = [
          { column: 'id', direction: 'asc', nulls: 'last', tie_breaker: true },
        ]
        value = await write(slug, value)
        const again = await request.post(`/api/v1/reports/${slug}/preview`, {
          headers,
          data: {
            version: value.version,
            parameters: slug === source ? {} : { id: 1, extra: null },
          },
        })
        expect(again.status()).toBe(200)
        expect(
          JSON.parse((await again.text()).trim().split('\n').at(-1)!).error,
          'fixture second Preview trailer',
        ).toBeNull()
        expect(
          (await draft(slug)).schema_fingerprint,
          'fixture capture after the column edit',
        ).toBeTruthy()
      }
      await publish(target)
      await use({
        request,
        headers,
        source,
        target,
        draft,
        write,
        publish,
        retire,
      })
    } finally {
      await retire(source)
      await retire(target)
      await context.close()
    }
  },
})

async function open(page: Page, links: Fixture) {
  await login(page)
  await page.goto(`/authoring/${links.source}?tab=links`)
  await expect(
    page.getByRole('heading', { name: 'Связи', exact: true }),
  ).toBeVisible()
}
async function form(page: Page, links: Fixture, label = 'Строки цели') {
  await page
    .getByRole('button', { name: 'Добавить связь', exact: true })
    .click()
  await page.getByLabel('Колонка-триггер', { exact: true }).selectOption('id')
  await page.getByLabel('Поиск цели', { exact: true }).fill(links.target)
  await page
    .getByRole('button', { name: new RegExp(`^Цель .*${links.target}`) })
    .click()
  await page.getByLabel('Источник для id', { exact: true }).selectOption('id')
  await page.getByLabel('Подпись связи', { exact: true }).fill(label)
}
async function add(page: Page, links: Fixture, label = 'Строки цели') {
  await form(page, links, label)
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
}
const errors = (page: Page) => page.locator('[data-link-error]')
async function targetParameters(
  links: Fixture,
  name: string,
  required: boolean,
  defaultValue: number | null,
) {
  let value = await links.draft(links.target)
  value.parameters = [
    parameter('id', true, null, 0),
    parameter(name, required, defaultValue, 1),
  ]
  value.sql_text = `SELECT CAST(:id AS integer) AS id, CAST(:${name} AS integer) AS extra`
  value = await links.write(links.target, value)
  const result = await links.request.post(
    `/api/v1/reports/${links.target}/preview`,
    {
      headers: links.headers,
      data: {
        version: value.version,
        parameters: Object.fromEntries([
          ['id', 1],
          [name, defaultValue ?? 2],
        ]),
      },
    },
  )
  expect(result.status(), `Preview parameter ${name}`).toBe(200)
  expect(
    JSON.parse((await result.text()).trim().split('\n').at(-1)!).error,
    `Preview trailer for ${name}`,
  ).toBeNull()
  expect(
    (await links.draft(links.target)).schema_fingerprint,
    `capture for ${name}`,
  ).toBeTruthy()
  await links.publish(links.target)
}

for (const name of ['constructor', 'toString', '__proto__']) {
  for (const kind of ['optional', 'defaulted']) {
    test(`FALSE-REJECT: unmapped ${kind} own-key parameter ${name} saves and seals`, async ({
      page,
      links,
    }) => {
      await targetParameters(
        links,
        name,
        kind === 'defaulted',
        kind === 'defaulted' ? 2 : null,
      )
      await open(page, links)
      await form(page, links)
      await expect(
        page.getByLabel(`Источник для ${name}`, { exact: true }),
      ).toHaveValue('')
      await page
        .getByRole('button', { name: 'Применить связь', exact: true })
        .click()
      await expect(page.getByRole('dialog')).toHaveCount(0)
      expect((await save(page, links.source)).status()).toBe(200)
      expect((await links.draft(links.source)).links[0]!.mapping).toEqual({
        id: 'id',
      })
      await page.reload()
      await expect(
        page.locator('[data-message-key="links.checked"]'),
      ).toBeVisible()
      await expect(errors(page)).toHaveCount(0)
      expect((await action(page, links.source, 'Seal')).status()).toBe(201)
    })
  }
  test(`required own-key parameter ${name}: form refusal, safe mapping and loaded missing mapping`, async ({
    page,
    links,
  }) => {
    await targetParameters(links, name, true, null)
    await open(page, links)
    await form(page, links)
    const source = page.getByLabel(`Источник для ${name}`, { exact: true })
    await expect(source).toHaveValue('')
    await page
      .getByRole('button', { name: 'Применить связь', exact: true })
      .click()
    await expect(page.locator('#link-form-error')).toHaveText(
      'Обязательный параметр без значения по умолчанию нужно связать с колонкой.',
    )
    await expect(source).toBeFocused()
    await expect(source).toHaveAttribute('aria-describedby', 'link-form-error')
    await source.selectOption('auxiliary')
    await page
      .getByRole('button', { name: 'Применить связь', exact: true })
      .click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect((await save(page, links.source)).status()).toBe(200)
    const saved = await links.draft(links.source)
    expect(saved.links[0]!.mapping).toEqual(
      Object.fromEntries([
        ['id', 'id'],
        [name, 'auxiliary'],
      ]),
    )
    await page.reload()
    await expect(
      page.locator('[data-message-key="links.checked"]'),
    ).toBeVisible()
    await expect(errors(page)).toHaveCount(0)
    expect((await action(page, links.source, 'Seal')).status()).toBe(201)
    const value = await links.draft(links.source)
    value.links[0]!.mapping = { id: 'id' }
    await links.write(links.source, value)
    await page.reload()
    await expect(errors(page)).toHaveText(
      'Проверьте параметры цели: имя параметра неизвестно или обязательный параметр не связан с колонкой.',
    )
    const urls = writes(page, links.source)
    await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(page.locator('#author-link-0')).toBeFocused()
    await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
    await expect(page.locator('#author-link-0')).toBeFocused()
    expect(urls, `no writes with missing required ${name}`).toEqual([])
  })
}

test('empty links retain catalog network error and retry; picker never claims an empty catalog after failure', async ({
  page,
  links,
}) => {
  await login(page)
  const catalogUrl = (url: URL) => url.pathname === '/api/v1/reports'
  await page.route(catalogUrl, (route) =>
    route.request().method() === 'GET' ? route.abort() : route.continue(),
  )
  await page.goto(`/authoring/${links.source}?tab=links`)
  const failure = page.locator(
    '[data-author-panel="links"] [data-message-key="links.catalog_failed"]',
  )
  await expect(failure).toHaveText(
    'Не удалось загрузить опубликованные цели. Повторите проверку.',
  )
  await expect(
    page.getByRole('button', { name: 'Повторить проверку', exact: true }),
  ).toBeVisible()
  await page
    .getByRole('button', { name: 'Добавить связь', exact: true })
    .click()
  await expect(
    page
      .getByRole('dialog')
      .locator('[data-message-key="links.catalog_failed"]'),
  ).toHaveText('Не удалось загрузить опубликованные цели. Повторите проверку.')
  await expect(
    page.getByText('Опубликованные цели не найдены.', { exact: true }),
  ).toHaveCount(0)
  await page.getByRole('button', { name: 'Отмена', exact: true }).click()
  await page.unroute(catalogUrl)
  await page
    .getByRole('button', { name: 'Повторить проверку', exact: true })
    .click()
  await expect(failure).toHaveCount(0)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
})

function writes(page: Page, source: string) {
  const urls: string[] = []
  page.on('request', (r) => {
    if (r.method() !== 'GET' && r.url().includes(`/reports/${source}/`))
      urls.push(new URL(r.url()).pathname)
  })
  return urls
}

async function reviewFormAudit(
  page: Page,
  result: Awaited<ReturnType<AxeBuilder['analyze']>>,
) {
  const dialog = page.getByRole('dialog')
  const locate = (target: (string | string[])[]) => {
    expect(target, 'one frame for axe incomplete target').toHaveLength(1)
    const [first, ...rest] = [target[0]!].flat()
    return rest.reduce(
      (scope, part) => scope.locator(part),
      page.locator(first!),
    )
  }
  const focusTargets: ReturnType<typeof locate>[] = []
  const contrastTargets: string[] = []
  for (const rule of result.incomplete) {
    expect(
      ['aria-hidden-focus', 'color-contrast'],
      `reviewed rule ${rule.id}`,
    ).toContain(rule.id)
    for (const node of rule.nodes) {
      const checks = [...node.any, ...node.all, ...node.none]
      if (rule.id === 'aria-hidden-focus') {
        expect(checks.map((check) => check.id)).toEqual([
          'focusable-modal-open',
        ])
        const region = locate(node.target)
        await expect(region).toHaveAttribute('aria-hidden', 'true')
        await expect(region).toHaveAttribute('data-aria-hidden', 'true')
        expect(
          await region.evaluate(
            (element) => element.closest('[role="dialog"]') === null,
          ),
        ).toBe(true)
        expect(
          checks[0]!.relatedNodes?.length,
          'reported background focus targets',
        ).toBeGreaterThan(0)
        focusTargets.push(
          region,
          ...checks[0]!.relatedNodes!.map((item) => locate(item.target)),
        )
      } else {
        expect(checks.map((check) => check.id)).toEqual(['color-contrast'])
        expect(checks[0]!.data).toMatchObject({
          messageKey: 'elmPartiallyObscuring',
        })
        expect(node.target).toHaveLength(1)
        const selector = node.target[0]
        if (typeof selector !== 'string')
          throw new Error('Contrast review requires one document selector')
        await expect(dialog.locator(selector)).toHaveCount(1)
        contrastTargets.push(selector)
      }
    }
  }
  const stops = await dialog
    .locator(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex="0"]',
    )
    .count()
  for (const key of ['Tab', 'Shift+Tab']) {
    for (let n = 0; n <= stops; n++) {
      await page.keyboard.press(key)
      await expect(dialog.locator(':focus')).toBeVisible()
    }
  }
  for (const target of focusTargets) {
    await target.evaluate((element) => {
      if (element instanceof HTMLElement) element.focus()
      else throw new Error('Expected HTML focus target')
    })
    await expect(dialog.locator(':focus')).toBeVisible()
  }
  if (!contrastTargets.length) return
  expect(
    await dialog.evaluate((element) => {
      const style = getComputedStyle(element)
      const canvas = document.createElement('canvas')
      const context = canvas.getContext('2d')!
      context.fillStyle = style.backgroundColor
      context.fillRect(0, 0, 1, 1)
      return (
        style.opacity === '1' &&
        style.backgroundImage === 'none' &&
        context.getImageData(0, 0, 1, 1).data[3] === 255
      )
    }),
    'dialog is opaque for contrast review',
  ).toBe(true)
  const root = page.locator('#root')
  // The scroll lock of the dialog gives body `overflow: hidden`; with the root
  // hidden body is 0 px high and axe takes the dialog for clipped. The
  // measurement runs without the lock attribute and puts it back.
  const lock = await root.evaluate((element) => {
    element.setAttribute('hidden', '')
    const value = document.body.getAttribute('data-scroll-locked')
    document.body.removeAttribute('data-scroll-locked')
    return value
  })
  const scoped = await new AxeBuilder({ page })
    .include('[role="dialog"]')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze()
    .finally(() =>
      root.evaluate((element, value) => {
        element.removeAttribute('hidden')
        if (value !== null)
          document.body.setAttribute('data-scroll-locked', value)
      }, lock),
    )
  expect(scoped.violations, 'measured form contrast').toEqual([])
  expect(scoped.incomplete, 'all form contrast doubts resolved').toEqual([])
  const measured = (
    scoped.passes.find((rule) => rule.id === 'color-contrast')?.nodes ?? []
  ).flatMap((node) => node.target.flat())
  for (const selector of contrastTargets)
    expect(
      await dialog
        .locator(selector)
        .evaluate(
          (element, selectors) =>
            selectors.some((item) => document.querySelector(item) === element),
          measured,
        ),
      selector,
    ).toBe(true)
}

test('FALSE-REJECT: optional unmapped parameter, two labels, reload, same-column Preview and revision round-trip', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  await add(page, links, 'Другой переход')
  expect((await save(page, links.source)).status()).toBe(200)
  await page.reload()
  await expect(
    page.getByRole('cell', { name: 'Строки цели', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByRole('cell', { name: 'Другой переход', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByRole('status').filter({ hasText: 'Контракты связей проверены.' }),
  ).toBeVisible()
  await expect(errors(page)).toHaveCount(0)
  const value = await links.draft(links.source)
  expect(value.links.map((l) => l.label)).toEqual([
    'Строки цели',
    'Другой переход',
  ])
  expect(
    value.columns.filter((c) => c.is_link_trigger).map((c) => c.name),
  ).toEqual(['id'])
  await tab(page, 'Дизайн')
  expect((await preview(page, links.source)).status()).toBe(200)
  await expect(
    page.getByRole('region', { name: 'Захваченные колонки', exact: true }),
  ).toBeVisible()
  await page.getByRole('tab', { name: /^Связи/ }).click()
  await expect(
    page.getByRole('status').filter({ hasText: 'Контракты связей проверены.' }),
  ).toBeVisible()
  await expect(errors(page)).toHaveCount(0)
  const sealed = await action(page, links.source, 'Seal')
  expect(sealed.status(), await sealed.text()).toBe(201)
  const revision = await sealed.json()
  const detail = await links.request.get(
    `/api/v1/reports/${links.source}/revisions/${revision.revision_id}`,
  )
  expect(detail.status()).toBe(200)
  expect(
    (await detail.json()).links.map((l: Draft['links'][number]) => ({
      label: l.label,
      hash: l.target_param_contract_hash,
    })),
  ).toEqual(
    value.links.map((l) => ({
      label: l.label,
      hash: l.target_param_contract_hash,
    })),
  )
})

test('FALSE-REJECT: required parameter with a default may remain unmapped', async ({
  page,
  links,
}) => {
  const target = await links.draft(links.target)
  target.parameters = [
    parameter('id', true, null, 0),
    parameter('extra', true, 7, 1),
  ]
  await links.write(links.target, target)
  const value = await links.draft(links.target)
  const result = await links.request.post(
    `/api/v1/reports/${links.target}/preview`,
    {
      headers: links.headers,
      data: { version: value.version, parameters: { id: 1, extra: 7 } },
    },
  )
  expect(result.status()).toBe(200)
  expect(
    JSON.parse((await result.text()).trim().split('\n').at(-1)!).error,
  ).toBeNull()
  await links.publish(links.target)
  await open(page, links)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
  expect((await action(page, links.source, 'Seal')).status()).toBe(201)
})

test('hidden, pii and secret are absent from both selects; forced pii PUT leaves version unchanged', async ({
  page,
  links,
}) => {
  await open(page, links)
  await form(page, links)
  for (const name of [
    'Колонка-триггер',
    'Источник для id',
    'Источник для extra',
  ]) {
    const select = page.getByLabel(name, { exact: true })
    await expect(select.locator('option')).toHaveText([
      name === 'Колонка-триггер' ? 'выберите колонку' : 'не передавать',
      'id (id)',
      'auxiliary (auxiliary)',
    ])
  }
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  expect((await save(page, links.source)).status()).toBe(200)
  const original = await links.draft(links.source)
  const forced = structuredClone(original)
  forced.links[0]!.trigger_column = 'pii'
  forced.columns.find((c) => c.name === 'pii')!.is_link_trigger = true
  const response = await links.request.put(
    `/api/v1/reports/${links.source}/draft`,
    { headers: links.headers, data: replacement(forced) },
  )
  expect(response.status()).toBe(400)
  expect((await response.json()).error_class).toBe('invalid_request')
  expect((await links.draft(links.source)).version).toBe(original.version)
})

test('required mapping and duplicate tuple focus their fields before Save', async ({
  page,
  links,
}) => {
  await open(page, links)
  await form(page, links)
  await page.getByLabel('Источник для id', { exact: true }).selectOption('')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.locator('#link-form-error')).toHaveText(
    'Обязательный параметр без значения по умолчанию нужно связать с колонкой.',
  )
  await expect(
    page.getByLabel('Источник для id', { exact: true }),
  ).toBeFocused()
  await page.getByLabel('Источник для id', { exact: true }).selectOption('id')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await form(page, links)
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.locator('#link-form-error')).toHaveText(
    'Связь с этой колонкой, целью и подписью уже существует.',
  )
  await expect(page.getByLabel('Подпись связи', { exact: true })).toBeFocused()
})

test('changed contract blocks Seal and Save before requests; refresh keeps surviving mapping and requests new required mapping', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
  const target = await links.draft(links.target)
  target.parameters = [
    parameter('id', true, null, 0),
    parameter('extra', true, null, 1),
  ]
  await links.write(links.target, target)
  const next = await links.draft(links.target)
  const result = await links.request.post(
    `/api/v1/reports/${links.target}/preview`,
    {
      headers: links.headers,
      data: { version: next.version, parameters: { id: 1, extra: 2 } },
    },
  )
  expect(result.status()).toBe(200)
  expect(
    JSON.parse((await result.text()).trim().split('\n').at(-1)!).error,
  ).toBeNull()
  await links.publish(links.target)
  await tab(page, 'Дизайн')
  await page.getByRole('tab', { name: /^Связи/ }).click()
  await expect(errors(page).first()).toHaveText(
    'Контракт параметров цели изменился. Обновите контракт связи.',
  )
  const urls = writes(page, links.source)
  await tab(page, 'Дизайн')
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
  await expect(page.locator('#author-link-0')).toBeFocused()
  await expect(
    page.getByRole('tab', { name: 'Связи — есть ошибки', exact: true }),
  ).toHaveAttribute('aria-selected', 'true')
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(page.locator('#author-link-0')).toBeFocused()
  expect(urls, 'no PUT draft or POST Seal for incompatible target').toEqual([])
  await page
    .getByRole('button', { name: 'Обновить контракт', exact: true })
    .click()
  await expect(page.getByLabel('Источник для id', { exact: true })).toHaveValue(
    'id',
  )
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(
    page.getByLabel('Источник для extra', { exact: true }),
  ).toBeFocused()
  await page
    .getByLabel('Источник для extra', { exact: true })
    .selectOption('auxiliary')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  expect((await save(page, links.source)).status()).toBe(200)
  expect((await action(page, links.source, 'Seal')).status()).toBe(201)
})

test('retired target shows unavailable error with its id on reload', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
  const value = await links.draft(links.source)
  await links.retire(links.target)
  await page.reload()
  await expect(errors(page)).toHaveText(
    'Цель не опубликована или недоступна этому автору.',
  )
  await expect(page.locator('#author-link-0')).toContainText(
    value.links[0]!.target_report_id,
  )
})

for (const name of ['absent', 'extra']) {
  test(`loaded invalid mapping ${name} blocks Save and Seal`, async ({
    page,
    links,
  }) => {
    await open(page, links)
    await add(page, links)
    expect((await save(page, links.source)).status()).toBe(200)
    const draft = await links.draft(links.source)
    draft.links[0]!.mapping = { [name]: 'id' }
    await links.write(links.source, draft)
    await page.reload()
    await expect(errors(page)).toHaveText(
      'Проверьте параметры цели: имя параметра неизвестно или обязательный параметр не связан с колонкой.',
    )
    const urls = writes(page, links.source)
    await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(page.locator('#author-link-0')).toBeFocused()
    await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
    await expect(page.locator('#author-link-0')).toBeFocused()
    expect(
      urls,
      'no writes for unknown or missing required target parameter',
    ).toEqual([])
  })
}

test('server PUT invalid_request stays visible on Links; real backend refuses an injected pii trigger', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  await page.route(`**/api/v1/reports/${links.source}/draft`, async (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    const body = route.request().postDataJSON()
    body.links[0].trigger_column = 'pii'
    body.columns.find(
      (c: { name: string }) => c.name === 'pii',
    ).is_link_trigger = true
    await route.continue({ postData: JSON.stringify(body) })
  })
  const original = await links.draft(links.source)
  const response = await save(page, links.source)
  expect(response.status()).toBe(400)
  expect((await response.json()).error_class).toBe('invalid_request')
  await expect(
    page.locator(
      '[data-author-panel="links"] [data-message-key="invalid_link_source"]',
    ),
  ).toHaveText('Проверьте колонки, используемые в связях.')
  await expect(page.locator('#author-link-0')).toBeFocused()
  expect((await links.draft(links.source)).version).toBe(original.version)
})

test('Seal resource.conflict rechecks the current target and focuses Links after server refusal', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
  await page.route(`**/api/v1/reports/${links.source}/seal`, async (route) => {
    await links.retire(links.target)
    await route.continue()
  })
  const response = await action(page, links.source, 'Seal')
  expect(response.status()).toBe(409)
  expect((await response.json()).details.message_key).toBe('resource.conflict')
  await expect(errors(page)).toHaveText(
    'Цель не опубликована или недоступна этому автору.',
  )
  await expect(page.locator('#author-link-0')).toBeFocused()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const history = await links.request.get(
    `/api/v1/reports/${links.source}/history`,
  )
  expect(history.status()).toBe(200)
  expect((await history.json()).items).toEqual([])
})

test('a target retired during Seal confirmation is refused without a POST and retains link focus', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Seal', exact: true }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await links.retire(links.target)
  const urls = writes(page, links.source)
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('#author-link-0')).toBeFocused()
  await expect(errors(page)).toHaveText(
    'Цель не опубликована или недоступна этому автору.',
  )
  expect(
    urls,
    'no POST Seal when target becomes incompatible during confirmation',
  ).toEqual([])
})

test('label validation, empty mapping and self-link are checked without inventing a self-link ban', async ({
  page,
  links,
}) => {
  await open(page, links)
  await form(page, links, '')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.locator('#link-form-error')).toHaveText(
    'Введите подпись связи длиной от 1 до 256 символов.',
  )
  await expect(page.getByLabel('Подпись связи', { exact: true })).toBeFocused()
  await page.getByLabel('Подпись связи', { exact: true }).fill('Я'.repeat(257))
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.locator('#link-form-error')).toHaveText(
    'Введите подпись связи длиной от 1 до 256 символов.',
  )
  await page.getByRole('button', { name: 'Отмена', exact: true }).click()
  // The target itself is a source with captured id/extra columns and a published contract.
  await page.goto(`/authoring/${links.target}?tab=links`)
  await form(page, { ...links, source: links.target }, 'К себе')
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  expect((await save(page, links.target)).status()).toBe(200)
  const saved = await links.draft(links.target)
  const view = await links.request.get(`/api/v1/reports/${links.target}`)
  expect(view.status()).toBe(200)
  expect(saved.links[0]!.target_report_id).toBe(
    (await view.json()).report.report_id,
  )
  expect((await action(page, links.target, 'Seal')).status()).toBe(201)
})

test('hiding trigger retains link and blocks writes; removing only link clears trigger flag', async ({
  page,
  links,
}) => {
  await open(page, links)
  await add(page, links)
  expect((await save(page, links.source)).status()).toBe(200)
  await tab(page, 'Колонки')
  await column(page, 'id').getByLabel('Видимая', { exact: true }).uncheck()
  const urls = writes(page, links.source)
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  await expect(errors(page)).toHaveText(
    'Колонка-триггер или колонка-источник параметра отсутствует, скрыта или содержит чувствительные данные.',
  )
  expect(urls).toEqual([])
  await expect(page.locator('#author-link-0')).toBeFocused()
  await page
    .getByRole('button', { name: 'Удалить связь 1', exact: true })
    .click()
  expect((await save(page, links.source)).status()).toBe(200)
  const value = await links.draft(links.source)
  expect(value.links).toEqual([])
  expect(value.columns.filter((c) => c.is_link_trigger)).toEqual([])
})

test('keyboard-only add and Ctrl+S', async ({ page, links }) => {
  await open(page, links)
  await page
    .getByRole('button', { name: 'Добавить связь', exact: true })
    .focus()
  await page.keyboard.press('Enter')
  await expect(
    page.getByLabel('Колонка-триггер', { exact: true }),
  ).toBeFocused()
  await page.keyboard.type('id')
  await expect(page.getByLabel('Колонка-триггер', { exact: true })).toHaveValue(
    'id',
  )
  await page.keyboard.press('Tab')
  await page.keyboard.type(links.target)
  await expect(
    page.getByRole('button', { name: new RegExp(`^Цель .*${links.target}`) }),
  ).toBeEnabled()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Enter')
  await expect(
    page.getByLabel('Источник для id', { exact: true }),
  ).toBeFocused()
  await page.keyboard.type('id')
  await expect(page.getByLabel('Источник для id', { exact: true })).toHaveValue(
    'id',
  )
  await page.keyboard.press('Tab')
  await page.keyboard.press('Tab')
  await page.keyboard.type('Клавиатурная связь')
  await page.keyboard.press('Tab')
  await page.keyboard.press('Tab')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/${links.source}/draft`) &&
      r.request().method() === 'PUT',
  )
  await page.keyboard.press('Control+s')
  expect((await response).status()).toBe(200)
  await page.reload()
  await expect(
    page.getByRole('cell', { name: 'Клавиатурная связь', exact: true }),
  ).toBeVisible()
})

test('WCAG light/dark tab and form, reviewed incomplete and narrow scroll', async ({
  page,
  links,
}, testInfo) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await open(page, links)
  await form(page, links)
  for (const theme of ['light', 'dark']) {
    await page.evaluate((value) => {
      localStorage.setItem('sqlplus-theme', value)
      document.documentElement.classList.toggle('dark', value === 'dark')
    }, theme)
    const audit = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    await testInfo.attach(`links-form-${theme}`, {
      body: JSON.stringify(audit),
      contentType: 'application/json',
    })
    expect(audit.violations, `form ${theme}`).toEqual([])
    await reviewFormAudit(page, audit)
  }
  await page
    .getByRole('button', { name: 'Применить связь', exact: true })
    .click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect((await save(page, links.source)).status()).toBe(200)
  await expect(
    page.getByRole('cell', { name: 'Строки цели', exact: true }),
  ).toBeVisible()
  for (const theme of ['light', 'dark']) {
    await page.evaluate(
      (value) =>
        document.documentElement.classList.toggle('dark', value === 'dark'),
      theme,
    )
    const audit = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
      .analyze()
    await testInfo.attach(`links-tab-${theme}`, {
      body: JSON.stringify(audit),
      contentType: 'application/json',
    })
    expect(audit.violations).toEqual([])
    expect(audit.incomplete).toEqual([])
  }
  await page.setViewportSize({ width: 390, height: 844 })
  const region = page.getByRole('region', {
    name: 'Связи черновика',
    exact: true,
  })
  await expect(region).toBeVisible()
  expect(
    await region.evaluate((e) => e.scrollWidth > e.clientWidth),
    'table has its own narrow scroll',
  ).toBe(true)
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    'page does not overlap viewport',
  ).toBe(true)
})
