import AxeBuilder from '@axe-core/playwright'
import { execFile } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import {
  expect,
  test as base,
  type APIRequestContext,
  type Page,
} from '@playwright/test'
import { login, tab } from './authoring-helpers'

type Entry = {
  role: string | null
  user_id: string | null
  can_view: boolean
  can_view_pii: boolean
  can_export: boolean
  can_edit: boolean
  can_publish: boolean
  can_manage_acl: boolean
}
const empty = {
  can_view: false,
  can_view_pii: false,
  can_export: false,
  can_edit: false,
  can_publish: false,
  can_manage_acl: false,
}
const root = fileURLToPath(new URL('../../', import.meta.url))
const execute = promisify(execFile)
async function stored(slug: string) {
  const { stdout } = await execute(
    process.env.SQLPLUS_PYTHON ??
      `${root}api/.venv/${process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'}`,
    [
      '-c',
      `import json,sys,pathlib,psycopg
sys.path.insert(0, 'api/tests')
from pgutil import NAME_RE
from psycopg.conninfo import conninfo_to_dict
s=json.loads(pathlib.Path('.tmp/frontend-e2e.json').read_text(encoding='utf-8'))
assert NAME_RE.fullmatch(s['name'])
d=conninfo_to_dict(s['admin_url']); d['dbname']=s['name']
with psycopg.connect(**d) as c:
 rows=c.execute("SELECT a.role,a.user_id::text,a.can_view,a.can_view_pii,a.can_export,a.can_edit,a.can_publish,a.can_manage_acl FROM report_acl a JOIN report r ON r.id=a.report_id WHERE r.slug=%s ORDER BY a.role NULLS LAST,a.user_id",(sys.argv[1],)).fetchall()
 print(json.dumps(rows))`,
      slug,
    ],
    { cwd: root, timeout: 10_000 },
  )
  return JSON.parse(stdout)
}
type Fixture = {
  slug: string
  request: APIRequestContext
  headers: Record<string, string>
  original: Entry[]
  owner: string
  editor: string
  manager: string
  inactive: string
  read: () => Promise<Entry[]>
  write: (entries: Entry[]) => Promise<void>
  publish: () => Promise<void>
}
const test = base.extend<{ acl: Fixture }>({
  acl: async ({ browser, baseURL }, use) => {
    const context = await browser.newContext({ baseURL })
    const request = context.request
    const auth = await request.post('/api/v1/auth/login', {
      data: { login: 'acc_author', password: 'SQLplus-browser-fixture-2026' },
    })
    expect(auth.status(), 'fixture login').toBe(200)
    const headers = { 'x-csrf-token': (await auth.json()).csrf_token }
    const slug = `s7b2_${randomUUID().replaceAll('-', '')}`
    const path = `/api/v1/reports/${slug}`
    const choices = await request.get('/api/v1/connections')
    expect(choices.status()).toBe(200)
    const connection = (await choices.json()).items.find(
      (c: { name: string }) => c.name === 'northwind',
    )
    const created = await request.post('/api/v1/reports', {
      headers,
      data: {
        slug,
        title: `ACL ${slug}`,
        folder: 'S7b2',
        connection_id: connection.connection_id,
      },
    })
    expect(created.status()).toBe(201)
    const read = async (): Promise<Entry[]> => {
      const response = await request.get(`${path}/acl`)
      expect(response.status(), 'fixture read ACL').toBe(200)
      return (await response.json()).entries
    }
    const write = async (entries: Entry[]) => {
      const response = await request.put(`${path}/acl`, {
        headers,
        data: { entries },
      })
      expect(
        response.status(),
        `fixture replace ACL: ${await response.text()}`,
      ).toBe(200)
    }
    const directory = await request.get(`${path}/acl/principals?limit=100`)
    expect(directory.status()).toBe(200)
    const users = new Map<string, string>(
      (await directory.json()).items.map(
        (u: { login: string; user_id: string }) => [u.login, u.user_id],
      ),
    )
    const owner = users.get('acc_author')!
    const editor = users.get('acc_author_noedit')!
    const manager = users.get('acc_acl_manager')!
    // The inactive row is deliberately absent from the directory, but exists in DB.
    const { stdout } = await execute(
      process.env.SQLPLUS_PYTHON ??
        `${root}api/.venv/${process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'}`,
      [
        '-c',
        `import json,pathlib,psycopg,sys
sys.path.insert(0,'api/tests')
from pgutil import NAME_RE
from psycopg.conninfo import conninfo_to_dict
s=json.loads(pathlib.Path('.tmp/frontend-e2e.json').read_text(encoding='utf-8')); assert NAME_RE.fullmatch(s['name'])
d=conninfo_to_dict(s['admin_url']); d['dbname']=s['name']
with psycopg.connect(**d) as c: print(c.execute("SELECT id FROM app_user WHERE login='acc_acl_inactive'").fetchone()[0])`,
      ],
      { cwd: root, timeout: 10_000 },
    )
    const inactive = stdout.trim()
    const original = [
      ...(await read()),
      { ...empty, role: null, user_id: editor, can_edit: true },
      { ...empty, role: null, user_id: inactive },
    ]
    await write(original)
    const publish = async () => {
      let draft = await (await request.get(`${path}/draft`)).json()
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
      const save = async () => {
        const result = await request.put(`${path}/draft`, {
          headers,
          data: Object.fromEntries(fields.map((k) => [k, draft[k]])),
        })
        expect(result.status(), 'fixture save').toBe(200)
        draft = await result.json()
      }
      const capture = async () => {
        const result = await request.post(`${path}/preview`, {
          headers,
          data: { version: draft.version, parameters: {} },
        })
        expect(result.status(), 'fixture preview').toBe(200)
        expect(
          JSON.parse((await result.text()).trim().split('\n').at(-1)!).error,
        ).toBeNull()
        draft = await (await request.get(`${path}/draft`)).json()
        expect(draft.schema_fingerprint, 'captured schema').not.toBeNull()
      }
      draft.sql_text = 'SELECT 1::integer AS id'
      await save()
      await capture()
      draft.columns = draft.columns.map((c: object) => ({
        ...c,
        sortable: true,
        is_key: true,
      }))
      draft.sort_contract = [
        { column: 'id', direction: 'asc', nulls: 'last', tie_breaker: true },
      ]
      await save()
      await capture()
      const seal = await request.post(`${path}/seal`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { version: draft.version },
      })
      expect(seal.status(), 'fixture seal').toBe(201)
      const result = await request.post(`${path}/publish`, {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { revision_id: (await seal.json()).revision_id },
      })
      expect(result.status(), 'fixture publish').toBe(200)
    }
    try {
      await use({
        slug,
        request,
        headers,
        original,
        owner,
        editor,
        manager,
        inactive,
        read,
        write,
        publish,
      })
    } finally {
      // Another manager can restore owner rights after the self-revocation cases.
      const cleanup = await browser.newContext({ baseURL })
      try {
        const auth = await cleanup.request.post('/api/v1/auth/login', {
          data: {
            login: 'acc_acl_manager',
            password: 'SQLplus-browser-fixture-2026',
          },
        })
        expect(auth.status()).toBe(200)
        const view = await request.get(path)
        const canManage =
          view.status() === 200 &&
          (await view.json()).report.capabilities.can_manage_acl
        const response = await (canManage ? request : cleanup.request).put(
          `${path}/acl`,
          {
            headers: canManage
              ? headers
              : { 'x-csrf-token': (await auth.json()).csrf_token },
            data: { entries: original },
          },
        )
        expect(
          response.status(),
          'cleanup revokes viewer and restores owner',
        ).toBe(200)
        const restored = await request.get(path)
        expect(restored.status()).toBe(200)
        const revision_id = (await restored.json()).report.published_revision_id
        if (revision_id) {
          const retired = await request.post(`${path}/retire`, {
            headers: { ...headers, 'Idempotency-Key': randomUUID() },
            data: { revision_id },
          })
          expect(retired.status(), 'cleanup retire').toBe(200)
        }
      } finally {
        await cleanup.close()
        await context.close()
      }
    }
  },
})
async function open(page: Page, acl: Fixture) {
  await login(page)
  await page.goto(`/authoring/${acl.slug}?tab=acl`)
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toBeVisible()
  await expect(
    page.getByText('Олег Волков (acc_author)', { exact: true }),
  ).toBeVisible()
}
async function saveAcl(page: Page, slug: string) {
  await page.getByRole('button', { name: 'Сохранить ACL', exact: true }).click()
  const response = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === `/api/v1/reports/${slug}/acl` &&
      r.request().method() === 'PUT',
  )
  await page
    .getByRole('alertdialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .click()
  return response
}
const ownerManage = (page: Page) =>
  page.getByRole('checkbox', {
    name: 'Олег Волков (acc_author): Управление ACL',
    exact: true,
  })

test('successful ACL status clears on edit and stays empty after a refused save', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const status = page.locator('[data-author-panel="acl"] [role="status"]')
  await page
    .getByRole('button', {
      name: `Удалить Пользователь #${acl.inactive} (неактивен или недоступен)`,
      exact: true,
    })
    .click()
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  await expect(status).toHaveText('ACL сохранён.')
  const before = await stored(acl.slug)
  await ownerManage(page).uncheck()
  await expect(status).toBeEmpty()
  expect((await saveAcl(page, acl.slug)).status()).toBe(409)
  await expect(
    page.locator('[data-message-key="acl.last_manager"]'),
  ).toHaveText(
    'Сохранение отклонено: в ACL должен остаться хотя бы один действующий автор или администратор с правом «Управление ACL». Право у зрителей и у неактивных пользователей не считается.',
  )
  await expect(status).toBeEmpty()
  await expect(ownerManage(page)).not.toBeChecked()
  expect(
    await stored(acl.slug),
    'refusal after success preserves stored ACL',
  ).toEqual(before)
})

test('successful ACL status is not announced again after returning to the tab', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  await page
    .getByRole('button', {
      name: `Удалить Пользователь #${acl.inactive} (неактивен или недоступен)`,
      exact: true,
    })
    .click()
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  await expect(
    page.locator('[data-author-panel="acl"] [role="status"]'),
  ).toHaveText('ACL сохранён.')
  await tab(page, 'Дизайн')
  await expect(
    page.locator('[data-author-panel="acl"] [role="status"]'),
  ).toHaveCount(0)
  await tab(page, 'Права доступа')
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toBeVisible()
  await expect(
    page.locator('[data-author-panel="acl"] [role="status"]'),
  ).toBeEmpty()
})

test('removing own edit right on a published report forces forbidden despite view and manage rights', async ({
  page,
  acl,
}) => {
  await acl.write([
    ...acl.original,
    { ...empty, role: null, user_id: acl.manager, can_manage_acl: true },
  ])
  await acl.publish()
  await open(page, acl)
  await expect(
    page.getByRole('checkbox', {
      name: 'Олег Волков (acc_author): Просмотр',
      exact: true,
    }),
  ).toBeChecked()
  await expect(ownerManage(page)).toBeChecked()
  page.on('dialog', async (dialog) => {
    await dialog.dismiss()
    throw new Error(
      `Loss of can_edit raised leave confirmation: ${dialog.message()}`,
    )
  })
  await page
    .getByRole('checkbox', {
      name: 'Олег Волков (acc_author): Редактирование',
      exact: true,
    })
    .uncheck()
  const refreshed = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}` &&
      r.request().method() === 'GET',
  )
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  const view = await refreshed
  expect(
    view.status(),
    'published report remains viewable after loss of can_edit',
  ).toBe(200)
  const rights = (await view.json()).report.capabilities
  expect(rights.can_edit).toBe(false)
  expect(rights.can_view).toBe(true)
  expect(rights.can_manage_acl).toBe(true)
  await expect(page).toHaveURL(`${baseURLFor(page)}/403`)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Недостаточно прав',
  )
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
})

test('ACL summary caps eleven removed names and names added and changed groups; cancel sends no PUT', async ({
  page,
  acl,
}) => {
  const directory = await acl.request.get(
    `/api/v1/reports/${acl.slug}/acl/principals?search=zzz_acl_0&limit=20`,
  )
  expect(directory.status()).toBe(200)
  const candidates: { user_id: string; display_name: string; login: string }[] =
    (await directory.json()).items.slice(0, 12)
  expect(candidates).toHaveLength(12)
  await acl.write([
    ...acl.original,
    ...candidates.map((u) => ({ ...empty, role: null, user_id: u.user_id })),
  ])
  await open(page, acl)
  await expect(
    page.getByRole('rowheader', {
      name: 'Кандидат 011 (zzz_acl_011)',
      exact: true,
    }),
  ).toBeVisible()
  const storedOrder = await acl.read()
  const removedIds = new Set(candidates.slice(0, 11).map((u) => u.user_id))
  const names = new Map(
    candidates.map((u) => [u.user_id, `${u.display_name} (${u.login})`]),
  )
  const removedNames = storedOrder
    .filter((e) => removedIds.has(e.user_id!))
    .map((e) => names.get(e.user_id!)!)
  const urls: string[] = []
  page.on('request', (r) => {
    if (
      new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}/acl` &&
      r.method() === 'PUT'
    )
      urls.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  for (const u of candidates.slice(0, 11)) {
    await page
      .getByRole('button', {
        name: `Удалить ${u.display_name} (${u.login})`,
        exact: true,
      })
      .click()
    await expect(
      page.getByRole('rowheader', {
        name: `${u.display_name} (${u.login})`,
        exact: true,
      }),
    ).toHaveCount(0)
  }
  await page.getByLabel('Добавить роль', { exact: true }).selectOption('viewer')
  await page.getByRole('button', { name: 'Добавить роль', exact: true }).click()
  await ownerManage(page).uncheck()
  await page.getByRole('button', { name: 'Сохранить ACL', exact: true }).click()
  const dialog = page.getByRole('alertdialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('.author-acl-summary li').nth(0)).toHaveText(
    'Добавлено (1): Все зрители',
  )
  await expect(dialog.locator('.author-acl-summary li').nth(1)).toHaveText(
    `Удалено (11): ${removedNames.slice(0, 10).join(', ')}, и ещё 1`,
  )
  await expect(dialog.locator('.author-acl-summary li').nth(2)).toHaveText(
    'Изменено (1): Олег Волков (acc_author)',
  )
  await dialog.getByRole('button', { name: 'Отмена', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  expect(urls, 'cancelling the capped summary sends no ACL PUT').toEqual([])
})

test('failed report reread after ACL save retries rights without losing the saved baseline', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  await page
    .getByRole('button', {
      name: 'Удалить Автор без доступа (acc_author_noedit)',
      exact: true,
    })
    .click()
  const matcher = (url: URL) => url.pathname === `/api/v1/reports/${acl.slug}`
  let aborted = false
  await page.route(matcher, (route) => {
    if (!aborted && route.request().method() === 'GET') {
      aborted = true
      return route.abort('connectionfailed')
    }
    return route.continue()
  })
  try {
    expect((await saveAcl(page, acl.slug)).status()).toBe(200)
    await expect(
      page.getByRole('button', {
        name: 'Повторить проверку прав',
        exact: true,
      }),
    ).toBeVisible()
    expect(aborted, 'the report reread failed exactly once').toBe(true)
    await expect(
      page.locator('[data-author-panel="acl"] [role="alert"]'),
    ).toBeVisible()
    await expect(
      page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
    ).toBeDisabled()
    await expect(
      page.getByRole('rowheader', {
        name: 'Автор без доступа (acc_author_noedit)',
        exact: true,
      }),
    ).toHaveCount(0)
    expect(
      (await acl.read()).some((e) => e.user_id === acl.editor),
      'successful PUT remains saved despite reread failure',
    ).toBe(false)
  } finally {
    await page.unroute(matcher)
  }
  const refreshed = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}` &&
      r.request().method() === 'GET',
  )
  await page
    .getByRole('button', { name: 'Повторить проверку прав', exact: true })
    .click()
  expect((await refreshed).status()).toBe(200)
  await expect(
    page.getByRole('button', { name: 'Повторить проверку прав', exact: true }),
  ).toHaveCount(0)
  await expect(
    page.locator('[data-author-panel="acl"] [role="alert"]'),
  ).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toBeDisabled()
  await expect(ownerManage(page)).toBeChecked()
})

test('late publication report snapshot cannot restore ACL right after a newer denial', async ({
  page,
  acl,
}) => {
  await login(page)
  const matcher = (url: URL) => url.pathname === `/api/v1/reports/${acl.slug}`
  let reads = 0
  let release!: () => void
  let fetched!: () => void
  let fulfilled!: () => void
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  const snapshot = new Promise<void>((resolve) => {
    fetched = resolve
  })
  const delivered = new Promise<void>((resolve) => {
    fulfilled = resolve
  })
  await page.route(matcher, async (route) => {
    if (route.request().method() !== 'GET' || ++reads !== 2)
      return route.continue()
    const response = await route.fetch()
    expect(response.status(), 'held publication refresh snapshot').toBe(200)
    expect(
      (await response.json()).report.capabilities.can_manage_acl,
      'snapshot predates revocation',
    ).toBe(true)
    fetched()
    await held
    await route.fulfill({ response })
    fulfilled()
  })
  const urls: string[] = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}/acl`)
      urls.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  try {
    await page.goto(`/authoring/${acl.slug}`)
    await snapshot
    await acl.write([
      ...acl.original.map((e) =>
        e.user_id === acl.owner ? { ...e, can_manage_acl: false } : e,
      ),
      { ...empty, role: null, user_id: acl.manager, can_manage_acl: true },
    ])
    const refused = page.waitForResponse(
      (r) => new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}/acl`,
    )
    const currentRights = page.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}` &&
        r.request().method() === 'GET',
    )
    await tab(page, 'Права доступа')
    expect((await refused).status()).toBe(403)
    await expect(
      page.locator('[data-author-panel="acl"] [data-message-key="run.denied"]'),
    ).toHaveText('Недостаточно прав для этого действия.')
    expect((await currentRights).status()).toBe(200)
    const history = page.waitForResponse(
      (r) =>
        new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}/history`,
    )
    release()
    await delivered
    expect(
      (await history).status(),
      'publication refresh finishes after delivering held snapshot',
    ).toBe(200)
    await expect(
      page.locator('[data-author-panel="acl"] [data-message-key="run.denied"]'),
    ).toHaveText('Недостаточно прав для этого действия.')
    await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
    expect(
      urls,
      'late report snapshot sends no second refused ACL GET',
    ).toEqual([`GET /api/v1/reports/${acl.slug}/acl`])
  } finally {
    release()
    await page.unroute(matcher)
  }
})

test('picker with its first page already in ACL offers pagination without claiming no users', async ({
  page,
  acl,
}) => {
  const directory = await acl.request.get(
    `/api/v1/reports/${acl.slug}/acl/principals?search=zzz_acl_0&limit=20`,
  )
  expect(directory.status()).toBe(200)
  const users: { user_id: string }[] = (await directory.json()).items
  expect(users).toHaveLength(20)
  await acl.write([
    ...acl.original,
    ...users.map((u) => ({ ...empty, role: null, user_id: u.user_id })),
  ])
  await open(page, acl)
  await expect(
    page.getByRole('rowheader', {
      name: 'Кандидат 019 (zzz_acl_019)',
      exact: true,
    }),
  ).toBeVisible()
  await page.getByLabel('Найти пользователя', { exact: true }).fill('zzz_acl_0')
  await expect(
    page.locator('[data-message-key="acl.page_in_table"]'),
  ).toHaveText('Все найденные на этой странице пользователи уже в таблице.')
  await expect(
    page.getByRole('button', { name: 'Показать ещё', exact: true }),
  ).toBeVisible()
  await expect(
    page.getByText('Нет пользователей для добавления.', { exact: true }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: /^Добавить Кандидат/ }),
  ).toHaveCount(0)
  await page.getByRole('button', { name: 'Показать ещё', exact: true }).click()
  await expect(
    page.getByRole('button', {
      name: 'Добавить Кандидат 020 (zzz_acl_020)',
      exact: true,
    }),
  ).toBeVisible()
  await expect(
    page.locator('[data-message-key="acl.page_in_table"]'),
  ).toHaveCount(0)
})

test('lazy ACL, names, picker grant makes published report visible to viewer', async ({
  page,
  browser,
  baseURL,
  acl,
}) => {
  await acl.publish()
  await login(page)
  const urls: string[] = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.endsWith(`/${acl.slug}/acl`))
      urls.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  await page.goto(`/authoring/${acl.slug}`)
  await expect(page.getByText(/Статус: published/)).toBeVisible()
  expect(urls, 'ACL request log before opening tab').toEqual([])
  await tab(page, 'Права доступа')
  await expect(
    page.getByText('Олег Волков (acc_author)', { exact: true }),
  ).toBeVisible()
  expect(urls, 'ACL request log at first opening').toEqual([
    `GET /api/v1/reports/${acl.slug}/acl`,
  ])
  await expect(
    page.getByText(`Пользователь #${acl.inactive} (неактивен или недоступен)`, {
      exact: true,
    }),
  ).toBeVisible()
  await page
    .getByLabel('Найти пользователя', { exact: true })
    .fill('acc_viewer')
  await page
    .getByRole('button', {
      name: 'Добавить Анна Смирнова (acc_viewer)',
      exact: true,
    })
    .click()
  await page
    .getByRole('checkbox', {
      name: 'Анна Смирнова (acc_viewer): Просмотр',
      exact: true,
    })
    .check()
  await tab(page, 'Дизайн')
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
  await expect(page.locator('[data-author-panel="acl"]')).toHaveText('')
  await tab(page, 'Права доступа')
  await expect(
    page.getByRole('checkbox', {
      name: 'Анна Смирнова (acc_viewer): Просмотр',
      exact: true,
    }),
  ).toBeChecked()
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toHaveAttribute('aria-disabled', 'false')
  expect(urls, 'ACL request log after switching away and back').toEqual([
    `GET /api/v1/reports/${acl.slug}/acl`,
  ])
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  await expect(
    page.getByRole('status').filter({ hasText: 'ACL сохранён.' }),
  ).toHaveText('ACL сохранён.')
  const viewer = await browser.newContext({ baseURL })
  try {
    const reader = await viewer.newPage()
    await login(reader, 'acc_viewer')
    await reader.goto(`/?folder=S7b2&search=${acl.slug}`)
    await expect(
      reader.getByRole('link', { name: `ACL ${acl.slug}`, exact: true }),
    ).toBeVisible()
    await reader.goto(`/r/${acl.slug}`)
    await expect(reader.getByRole('grid')).toBeVisible()
  } finally {
    await viewer.close()
  }
})
test('SEC-S7-04 editor direct URL denies without ACL GET, forced GET/PUT deny and DB stays unchanged', async ({
  page,
  acl,
}) => {
  const before = await stored(acl.slug)
  await login(page, 'acc_author_noedit')
  const urls: string[] = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.includes(`/${acl.slug}/acl`))
      urls.push(r.url())
  })
  await page.goto(`/authoring/${acl.slug}`)
  await expect(
    page.getByRole('tab', { name: 'Дизайн', exact: true }),
  ).toHaveAttribute('data-state', 'active')
  await expect(page.locator('[data-message-key="run.denied"]')).toHaveCount(0)
  await expect(page.locator('[data-author-panel="acl"]')).toHaveText('')
  await tab(page, 'Права доступа')
  await expect(
    page.locator('[data-author-panel="acl"] [data-message-key="run.denied"]'),
  ).toHaveText('Недостаточно прав для этого действия.')
  await tab(page, 'Дизайн')
  await expect(page.locator('[data-message-key="run.denied"]')).toHaveCount(0)
  await expect(page.locator('[data-author-panel="acl"]')).toHaveText('')
  expect(urls, 'UI ACL request URLs throughout denied tab switches').toEqual([])
  await page.goto(`/authoring/${acl.slug}?tab=acl`)
  await expect(
    page.locator('[data-author-panel="acl"] [data-message-key="run.denied"]'),
  ).toHaveText('Недостаточно прав для этого действия.')
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
  expect(urls, 'UI ACL request URLs without can_manage_acl').toEqual([])
  const denied = await page.request.get(`/api/v1/reports/${acl.slug}/acl`)
  expect(denied.status()).toBe(403)
  expect((await denied.json()).error_class).toBe('denied')
  const token = (await (await page.request.get('/api/v1/auth/csrf')).json())
    .csrf_token
  const put = await page.request.put(`/api/v1/reports/${acl.slug}/acl`, {
    headers: { 'x-csrf-token': token },
    data: { entries: [] },
  })
  expect(put.status()).toBe(403)
  expect((await put.json()).error_class).toBe('denied')
  expect(await stored(acl.slug), 'database ACL after denied GET/PUT').toEqual(
    before,
  )
})
test('last effective manager 409 preserves edits and DB; reread restores server ACL', async ({
  page,
  acl,
}) => {
  const before = await stored(acl.slug)
  await open(page, acl)
  await expect(
    page.getByRole('button', { name: 'Перечитать', exact: true }),
  ).toHaveCount(0)
  await ownerManage(page).uncheck()
  await expect(
    page.locator('[data-message-key="acl.no_manager_hint"]'),
  ).toHaveText(
    'Ни у кого не отмечено право «Управление ACL». Сервер отклонит такое сохранение.',
  )
  const response = await saveAcl(page, acl.slug)
  expect(response.status()).toBe(409)
  expect((await response.json()).details.message_key).toBe('resource.conflict')
  await expect(
    page.locator(
      '[data-author-panel="acl"] [data-message-key="acl.last_manager"]',
    ),
  ).toHaveText(
    'Сохранение отклонено: в ACL должен остаться хотя бы один действующий автор или администратор с правом «Управление ACL». Право у зрителей и у неактивных пользователей не считается.',
  )
  await expect(ownerManage(page)).not.toBeChecked()
  expect(await stored(acl.slug), '409 leaves stored ACL unchanged').toEqual(
    before,
  )
  await page.getByRole('button', { name: 'Перечитать', exact: true }).click()
  await expect(ownerManage(page)).toBeChecked()
  await expect(
    page.getByRole('button', { name: 'Перечитать', exact: true }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toBeDisabled()
})
test('successful ACL save clears a failed reread and preserves corrected edits', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  await ownerManage(page).uncheck()
  const refused = await saveAcl(page, acl.slug)
  expect(refused.status()).toBe(409)
  expect((await refused.json()).details.message_key).toBe('resource.conflict')

  await page.route(
    `**/api/v1/reports/${acl.slug}/acl`,
    (route) => {
      expect(route.request().method()).toBe('GET')
      return route.abort('failed')
    },
    { times: 1 },
  )
  await page.getByRole('button', { name: 'Перечитать', exact: true }).click()
  const loadError = page.locator('[data-message-key="acl.load_failed"]')
  await expect(loadError).toHaveText('Не удалось загрузить ACL отчёта.')
  await expect(ownerManage(page)).not.toBeChecked()

  await ownerManage(page).check()
  await page
    .getByRole('button', {
      name: `Удалить Пользователь #${acl.inactive} (неактивен или недоступен)`,
      exact: true,
    })
    .click()
  await expect(loadError).toBeVisible()
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  await expect(
    page.locator('[data-author-panel="acl"] [role="status"]'),
  ).toHaveText('ACL сохранён.')
  const saved = await acl.read()
  expect(saved.some((entry) => entry.user_id === acl.inactive)).toBe(false)
  expect(
    saved.find((entry) => entry.user_id === acl.owner)?.can_manage_acl,
  ).toBe(true)
  await expect(loadError).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Перечитать', exact: true }),
  ).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toBeDisabled()
})

test('viewer role manager does not prevent last effective manager conflict', async ({
  page,
  acl,
}) => {
  const before = await stored(acl.slug)
  await open(page, acl)
  await ownerManage(page).uncheck()
  await page.getByLabel('Добавить роль', { exact: true }).selectOption('viewer')
  await page.getByRole('button', { name: 'Добавить роль', exact: true }).click()
  await page
    .getByRole('checkbox', { name: 'Все зрители: Управление ACL', exact: true })
    .check()
  await expect(
    page.getByText(
      'Ни у кого не отмечено право «Управление ACL». Сервер отклонит такое сохранение.',
      { exact: true },
    ),
  ).toHaveCount(0)
  expect((await saveAcl(page, acl.slug)).status()).toBe(409)
  await expect(
    page.locator('[data-message-key="acl.last_manager"]'),
  ).toHaveText(
    'Сохранение отклонено: в ACL должен остаться хотя бы один действующий автор или администратор с правом «Управление ACL». Право у зрителей и у неактивных пользователей не считается.',
  )
  await expect(ownerManage(page)).not.toBeChecked()
  expect(
    await stored(acl.slug),
    'viewer role does not count as effective manager',
  ).toEqual(before)
})
test('unsaved ACL asks before leaving; dismiss preserves edits and accept opens catalog', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  await ownerManage(page).uncheck()
  page.once('dialog', async (dialog) => {
    expect(dialog.message()).toBe(
      'Есть несохранённые изменения. Покинуть редактор?',
    )
    await dialog.dismiss()
  })
  await page
    .getByRole('navigation', { name: 'Основная навигация', exact: true })
    .getByRole('link', { name: 'Каталог', exact: true })
    .click()
  await expect(page).toHaveURL(new RegExp(`/authoring/${acl.slug}\\?tab=acl$`))
  await expect(ownerManage(page)).not.toBeChecked()
  page.once('dialog', async (dialog) => {
    expect(dialog.message()).toBe(
      'Есть несохранённые изменения. Покинуть редактор?',
    )
    await dialog.accept()
  })
  await page
    .getByRole('navigation', { name: 'Основная навигация', exact: true })
    .getByRole('link', { name: 'Каталог', exact: true })
    .click()
  await expect(page).toHaveURL(`${baseURLFor(page)}/`)
})
test('FALSE-REJECT CONTROL clean draft and ACL leave without confirmation', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  page.on('dialog', async (dialog) => {
    await dialog.dismiss()
    throw new Error(
      `Clean editor raised unexpected confirmation: ${dialog.message()}`,
    )
  })
  await page
    .getByRole('navigation', { name: 'Основная навигация', exact: true })
    .getByRole('link', { name: 'Каталог', exact: true })
    .click()
  await expect(page).toHaveURL(`${baseURLFor(page)}/`)
})
test('removing own access saves ACL then opens forbidden without leave confirmation', async ({
  page,
  acl,
}) => {
  await acl.write([
    ...acl.original,
    { ...empty, role: null, user_id: acl.manager, can_manage_acl: true },
  ])
  await open(page, acl)
  page.on('dialog', async (dialog) => {
    await dialog.dismiss()
    throw new Error(
      `Forced forbidden transition raised confirmation: ${dialog.message()}`,
    )
  })
  await page
    .getByRole('button', {
      name: 'Удалить Олег Волков (acc_author)',
      exact: true,
    })
    .click()
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  await expect(page).toHaveURL(`${baseURLFor(page)}/403`)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Недостаточно прав',
  )
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
})
for (const remote of [false, true]) {
  test(`${remote ? 'another session revokes right: PUT 403' : 'self-revocation: PUT 200'} clears ACL and refreshes publication rights`, async ({
    page,
    acl,
  }) => {
    const entries = [
      ...acl.original,
      { ...empty, role: null, user_id: acl.manager, can_manage_acl: true },
    ]
    await acl.write(entries)
    await open(page, acl)
    await ownerManage(page).uncheck()
    await page
      .getByRole('checkbox', {
        name: 'Олег Волков (acc_author): Публикация',
        exact: true,
      })
      .uncheck()
    if (remote)
      await acl.write(
        entries.map((e) =>
          e.user_id === acl.owner
            ? { ...e, can_manage_acl: false, can_publish: false }
            : e,
        ),
      )
    expect((await saveAcl(page, acl.slug)).status()).toBe(remote ? 403 : 200)
    await expect(
      page.locator('[data-author-panel="acl"] [data-message-key="run.denied"]'),
    ).toHaveText('Недостаточно прав для этого действия.')
    await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
    if (!remote)
      await expect(
        page.getByRole('status').filter({ hasText: 'ACL сохранён.' }),
      ).toHaveText('ACL сохранён.')
    await expect(
      page.getByText('Олег Волков (acc_author)', { exact: true }),
    ).toHaveCount(0)
    await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
    await expect(
      page.getByRole('menuitem', { name: 'Publish', exact: true }),
    ).toBeDisabled()
  })
}
for (const directory of [false, true]) {
  test(`${directory ? 'directory' : 'ACL'} failed GET is an error with retry, never an empty answer`, async ({
    page,
    acl,
  }) => {
    await login(page)
    const path = `/api/v1/reports/${acl.slug}/acl${directory ? '/principals' : ''}`
    const matcher = (url: URL) => url.pathname === path
    let aborted = false
    await page.route(matcher, (route) => {
      if (!aborted && route.request().method() === 'GET') {
        aborted = true
        return route.abort('connectionfailed')
      }
      return route.continue()
    })
    await page.goto(`/authoring/${acl.slug}?tab=acl`)
    const key = directory ? 'acl.directory_failed' : 'acl.load_failed'
    await expect(page.locator(`[data-message-key="${key}"]`)).toHaveText(
      directory
        ? 'Не удалось загрузить справочник пользователей.'
        : 'Не удалось загрузить ACL отчёта.',
    )
    await expect(page.getByText(/неактивен или недоступен/)).toHaveCount(0)
    await page.unroute(matcher)
    await page
      .getByRole('button', {
        name: directory ? 'Повторить загрузку пользователей' : 'Перечитать',
        exact: true,
      })
      .click()
    await expect(
      page.getByText('Олег Волков (acc_author)', { exact: true }),
    ).toBeVisible()
  })
}
test('picker pagination, role uniqueness and independent draft/ACL saves', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const searches: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (
      url.pathname === `/api/v1/reports/${acl.slug}/acl/principals` &&
      url.searchParams.has('search')
    )
      searches.push(url.href)
  })
  await expect(
    page.getByText('Введите имя или login пользователя.', { exact: true }),
  ).toBeVisible()
  await expect(
    page.getByLabel('Найти пользователя', { exact: true }),
  ).toBeEnabled()
  await page.waitForTimeout(350)
  expect(searches, 'empty picker search request URLs').toEqual([])
  await expect(
    page.getByRole('button', { name: /^Добавить Кандидат/ }),
  ).toHaveCount(0)
  await page.getByLabel('Найти пользователя', { exact: true }).fill('zzz_acl_0')
  await expect(
    page.getByRole('button', {
      name: 'Добавить Кандидат 019 (zzz_acl_019)',
      exact: true,
    }),
  ).toBeVisible()
  expect(searches, 'first picker search uses 20 entries').toEqual([
    `${baseURLFor(page)}/api/v1/reports/${acl.slug}/acl/principals?limit=20&search=zzz_acl_0`,
  ])
  await expect(
    page.getByRole('button', {
      name: 'Добавить Кандидат 020 (zzz_acl_020)',
      exact: true,
    }),
  ).toHaveCount(0)
  await page.getByRole('button', { name: 'Показать ещё', exact: true }).click()
  await expect(
    page.getByRole('button', {
      name: 'Добавить Кандидат 020 (zzz_acl_020)',
      exact: true,
    }),
  ).toBeVisible()
  await page
    .getByLabel('Найти пользователя', { exact: true })
    .fill('zzz_acl_100')
  await page
    .getByRole('button', {
      name: 'Добавить Кандидат 100 (zzz_acl_100)',
      exact: true,
    })
    .click()
  await expect(
    page.getByRole('button', {
      name: 'Добавить Кандидат 100 (zzz_acl_100)',
      exact: true,
    }),
  ).toHaveCount(0)
  await page.getByLabel('Добавить роль', { exact: true }).selectOption('viewer')
  await page.getByRole('button', { name: 'Добавить роль', exact: true }).click()
  await expect(
    page
      .getByLabel('Добавить роль', { exact: true })
      .locator('option[value="viewer"]'),
  ).toHaveCount(0)
  const draftBefore = await (
    await acl.request.get(`/api/v1/reports/${acl.slug}/draft`)
  ).json()
  expect((await saveAcl(page, acl.slug)).status()).toBe(200)
  expect(
    await (await acl.request.get(`/api/v1/reports/${acl.slug}/draft`)).json(),
    'ACL save leaves draft unchanged',
  ).toEqual(draftBefore)
  await page.reload()
  await expect(
    page.getByRole('rowheader', {
      name: 'Кандидат 100 (zzz_acl_100)',
      exact: true,
    }),
  ).toBeVisible()
  await page
    .getByRole('checkbox', { name: 'Все зрители: Просмотр', exact: true })
    .check()
  const before = await stored(acl.slug)
  await tab(page, 'Дизайн')
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill('SELECT 2::integer AS id')
  const saved = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/${acl.slug}/draft`) && r.request().method() === 'PUT',
  )
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  expect((await saved).status()).toBe(200)
  expect(await stored(acl.slug), 'draft save leaves ACL unchanged').toEqual(
    before,
  )
  await tab(page, 'Права доступа')
  await expect(
    page.getByRole('checkbox', { name: 'Все зрители: Просмотр', exact: true }),
  ).toBeChecked()
})

test('server GET denied after navigation clears ACL without disclosure', async ({
  page,
  acl,
}) => {
  await login(page)
  const headerLoaded = page.waitForResponse(
    (r) => new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}/history`,
  )
  await page.goto(`/authoring/${acl.slug}`)
  expect(
    (await headerLoaded).status(),
    'header completed its initial refresh before remote revocation',
  ).toBe(200)
  await expect(page.getByText(/Статус: draft/)).toBeVisible()
  await acl.write([
    ...acl.original.map((e) =>
      e.user_id === acl.owner ? { ...e, can_manage_acl: false } : e,
    ),
    { ...empty, role: null, user_id: acl.manager, can_manage_acl: true },
  ])
  const urls: string[] = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname.endsWith(`/${acl.slug}/acl`))
      urls.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  const response = page.waitForResponse(
    (r) => new URL(r.url()).pathname === `/api/v1/reports/${acl.slug}/acl`,
  )
  await tab(page, 'Права доступа')
  expect((await response).status()).toBe(403)
  await expect(
    page.locator('[data-author-panel="acl"] [data-message-key="run.denied"]'),
  ).toHaveText('Недостаточно прав для этого действия.')
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
  expect(urls, 'only one refused ACL GET').toEqual([
    `GET /api/v1/reports/${acl.slug}/acl`,
  ])
})

test('failed picker search has retry and cannot claim no users', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const matcher = (url: URL) =>
    url.pathname === `/api/v1/reports/${acl.slug}/acl/principals` &&
    url.searchParams.get('search') === 'acc_viewer'
  let aborted = false
  await page.route(matcher, (route) => {
    if (!aborted && route.request().method() === 'GET') {
      aborted = true
      return route.abort('connectionfailed')
    }
    return route.continue()
  })
  await page
    .getByLabel('Найти пользователя', { exact: true })
    .fill('acc_viewer')
  await expect(
    page.locator('[data-message-key="acl.directory_failed"]'),
  ).toHaveText('Не удалось загрузить справочник пользователей.')
  await expect(
    page.getByText('Нет пользователей для добавления.', { exact: true }),
  ).toHaveCount(0)
  await page.unroute(matcher)
  await page
    .getByRole('button', { name: 'Повторить поиск пользователей', exact: true })
    .click()
  await expect(
    page.getByRole('button', {
      name: 'Добавить Анна Смирнова (acc_viewer)',
      exact: true,
    }),
  ).toBeVisible()
})
test('real invalid_request keeps edits and loaded state', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const before = await stored(acl.slug)
  await ownerManage(page).uncheck()
  const matcher = (url: URL) =>
    url.pathname === `/api/v1/reports/${acl.slug}/acl`
  await page.route(matcher, (route) => {
    if (route.request().method() !== 'PUT') return route.continue()
    const body = route.request().postDataJSON()
    return route.continue({
      postData: JSON.stringify({
        entries: [...body.entries, body.entries[0]],
      }),
    })
  })
  try {
    expect((await saveAcl(page, acl.slug)).status()).toBe(400)
    await expect(
      page.locator(
        '[data-author-panel="acl"] [data-message-key="request.invalid"]',
      ),
    ).toHaveText('Запрос содержит неверные данные.')
    await expect(ownerManage(page)).not.toBeChecked()
    expect(await stored(acl.slug)).toEqual(before)
    await expect(
      page.getByRole('button', { name: 'Перечитать', exact: true }),
    ).toBeVisible()
  } finally {
    await page.unroute(matcher)
  }
  await page.getByRole('button', { name: 'Перечитать', exact: true }).click()
  await expect(ownerManage(page)).toBeChecked()
  await expect(
    page.locator(
      '[data-author-panel="acl"] [data-message-key="request.invalid"]',
    ),
  ).toHaveCount(0)
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toBeDisabled()
})
test('ACL 404 uses editor not-found screen', async ({ page, acl }) => {
  await login(page)
  await page.route(
    (url) => url.pathname === `/api/v1/reports/${acl.slug}/acl`,
    async (route) => {
      const missing = await acl.request.get(
        '/api/v1/reports/s7b2_missing_report/acl',
      )
      expect(missing.status()).toBe(404)
      await route.fulfill({ response: missing })
    },
  )
  await page.goto(`/authoring/${acl.slug}?tab=acl`)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    'Страница не найдена',
  )
  await expect(page.getByRole('table', { name: 'ACL отчёта' })).toHaveCount(0)
})
for (const theme of ['light', 'dark']) {
  test(`keyboard, focus trap, Escape, single PUT and WCAG 2.2 ${theme}`, async ({
    page,
    acl,
  }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await open(page, acl)
    await page.getByLabel('Тема', { exact: true }).selectOption(theme)
    const audit = async (modal = false) => {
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
      expect(result.violations, JSON.stringify(result.violations)).toEqual([])
      await test
        .info()
        .attach(`acl-axe-${theme}-${modal ? 'dialog' : 'tab-picker'}`, {
          body: JSON.stringify(result, null, 2),
          contentType: 'application/json',
        })
      const doubted: string[] = []
      for (const rule of result.incomplete) {
        expect(
          modal && ['aria-hidden-focus', 'color-contrast'].includes(rule.id),
          `unreviewed axe incomplete: ${JSON.stringify(rule)}`,
        ).toBe(true)
        for (const node of rule.nodes) {
          if (rule.id === 'color-contrast') {
            const checks = [...node.any, ...node.all, ...node.none]
            expect(checks.map((c) => c.id)).toEqual(['color-contrast'])
            expect(checks[0]!.data).toMatchObject({
              messageKey: 'elmPartiallyObscuring',
            })
            expect(node.target).toHaveLength(1)
            const selector = node.target[0]
            if (typeof selector !== 'string')
              throw new Error('Contrast review requires one document selector')
            await expect(
              page.getByRole('alertdialog').locator(selector),
            ).toHaveCount(1)
            doubted.push(selector)
            continue
          }
          expect(
            [...node.any, ...node.all, ...node.none].map((c) => c.id),
          ).toEqual(['focusable-modal-open'])
          const hiddenTarget = [node.target[0]!]
            .flat()
            .reduce(
              (scope, selector, index) =>
                index === 0 ? page.locator(selector) : scope.locator(selector),
              page.locator('body'),
            )
          await expect(hiddenTarget).toHaveAttribute('aria-hidden', 'true')
          await expect(hiddenTarget).toHaveAttribute('data-aria-hidden', 'true')
          for (const target of [
            node.target,
            ...node.all.flatMap((c) =>
              (c.relatedNodes ?? []).map((n) => n.target),
            ),
          ]) {
            expect(target).toHaveLength(1)
            const [first, ...rest] = [target[0]!].flat()
            const element = rest.reduce(
              (scope, selector) => scope.locator(selector),
              page.locator(first!),
            )
            await element.evaluate((e) => {
              if (e instanceof HTMLElement) e.focus()
            })
            await expect(
              page.getByRole('alertdialog').locator(':focus'),
            ).toBeVisible()
          }
        }
      }
      if (doubted.length) {
        const dialog = page.getByRole('alertdialog')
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
        const rootElement = page.locator('#root')
        await rootElement.evaluate((e) => {
          e.style.visibility = 'hidden'
        })
        const scoped = await new AxeBuilder({ page })
          .include('[role="alertdialog"]')
          .withTags([
            'wcag2a',
            'wcag2aa',
            'wcag21a',
            'wcag21aa',
            'wcag22a',
            'wcag22aa',
          ])
          .analyze()
          .finally(() =>
            rootElement.evaluate((e) => {
              e.style.visibility = ''
            }),
          )
        expect(scoped.violations).toEqual([])
        expect(scoped.incomplete).toEqual([])
        const measured = (
          scoped.passes.find((rule) => rule.id === 'color-contrast')?.nodes ??
          []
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
    }
    await expect(
      page.getByText('Введите имя или login пользователя.', { exact: true }),
    ).toBeVisible()
    await expect(
      page.getByLabel('Найти пользователя', { exact: true }),
    ).toBeEnabled()
    await audit()
    const search = page.getByLabel('Найти пользователя', { exact: true })
    await search.focus()
    await page.keyboard.type('acc_viewer')
    const add = page.getByRole('button', {
      name: 'Добавить Анна Смирнова (acc_viewer)',
      exact: true,
    })
    await expect(add).toBeVisible()
    await audit()
    await page.keyboard.press('Tab')
    await expect(add).toBeFocused()
    await page.keyboard.press('Enter')
    const checkbox = page.getByRole('checkbox', {
      name: 'Анна Смирнова (acc_viewer): Просмотр',
      exact: true,
    })
    await expect(checkbox).toBeFocused()
    await page.keyboard.press('Space')
    const reach = async (target: ReturnType<Page['getByRole']>) => {
      for (let i = 0; i < 40; i++) {
        if (
          await target.evaluate((element) => element === document.activeElement)
        )
          break
        await page.keyboard.press('Tab')
      }
      await expect(target).toBeFocused()
    }
    const remove = page.getByRole('button', {
      name: 'Удалить Анна Смирнова (acc_viewer)',
      exact: true,
    })
    await reach(remove)
    await page.keyboard.press('Enter')
    const previousRemove = page.getByRole('button', {
      name: `Удалить Пользователь #${acl.inactive} (неактивен или недоступен)`,
      exact: true,
    })
    await expect(previousRemove).toBeFocused()
    await reach(search)
    await page.keyboard.press('ControlOrMeta+A')
    await page.keyboard.type('acc_viewer')
    await expect(add).toBeEnabled()
    await reach(add)
    await page.keyboard.press('Enter')
    await expect(checkbox).toBeFocused()
    await page.keyboard.press('Space')
    const save = page.getByRole('button', {
      name: 'Сохранить ACL',
      exact: true,
    })
    const puts: string[] = []
    page.on('request', (r) => {
      if (
        r.method() === 'PUT' &&
        new URL(r.url()).pathname.endsWith(`/${acl.slug}/acl`)
      )
        puts.push(r.url())
    })
    await reach(save)
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toBeVisible()
    await expect(dialog).toContainText(
      'Добавлено (1): Анна Смирнова (acc_viewer)',
    )
    for (const key of ['Tab', 'Shift+Tab'])
      for (let i = 0; i < 4; i++) {
        await page.keyboard.press(key)
        await expect(dialog.locator(':focus')).toBeVisible()
      }
    await audit(true)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(save).toBeFocused()
    expect(puts, 'Escape sends no PUT URLs').toEqual([])
    await page.keyboard.press('Enter')
    const confirm = dialog.getByRole('button', {
      name: 'Подтвердить',
      exact: true,
    })
    await expect(dialog).toBeVisible()
    await reach(confirm)
    await page.keyboard.press('Enter')
    await page.keyboard.press('Enter')
    await expect(dialog).toHaveCount(0)
    expect(puts, 'double confirmation request URLs').toEqual([
      `${baseURLFor(page)}/api/v1/reports/${acl.slug}/acl`,
    ])
    await expect(save).toBeFocused()
  })
}
function baseURLFor(page: Page) {
  return new URL(page.url()).origin
}
test('keyboard role addition and removal focus next, previous and empty role select', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const reach = async (target: ReturnType<Page['getByRole']>) => {
    for (let i = 0; i < 40; i++) {
      if (
        await target.evaluate((element) => element === document.activeElement)
      )
        break
      await page.keyboard.press('Tab')
    }
    await expect(target).toBeFocused()
  }
  const role = page.getByLabel('Добавить роль', { exact: true })
  await role.selectOption('viewer')
  await expect(role).toHaveValue('viewer')
  await role.focus()
  await page.keyboard.press('Tab')
  await expect(
    page.getByRole('button', { name: 'Добавить роль', exact: true }),
  ).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(
    page.getByRole('checkbox', { name: 'Все зрители: Просмотр', exact: true }),
  ).toBeFocused()
  const removals = page
    .getByRole('table', { name: 'ACL отчёта' })
    .getByRole('button', { name: /^Удалить / })
  // Remove the last row: focus moves to the preceding row.
  await reach(
    page.getByRole('button', { name: 'Удалить Все зрители', exact: true }),
  )
  await page.keyboard.press('Enter')
  await expect(removals.last()).toBeFocused()
  // Remove the first row: focus moves to the next row until the table is empty.
  for (let remaining = 3; remaining > 0; remaining--) {
    await expect(removals).toHaveCount(remaining)
    await reach(removals.first())
    await page.keyboard.press('Enter')
    if (remaining > 1) await expect(removals.first()).toBeFocused()
    else await expect(role).toBeFocused()
  }
})
test('narrow viewport confines horizontal ACL scrolling to its region', async ({
  page,
  acl,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, acl)
  const region = page.getByRole('region', { name: 'Таблица ACL' })
  expect(
    await region.evaluate((e) => e.scrollWidth > e.clientWidth),
    'ACL region horizontal overflow',
  ).toBe(true)
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    'page has no horizontal overflow',
  ).toBe(true)
  await region.focus()
  await page.keyboard.press('End')
  await expect(region).toBeFocused()
})

test('ACL1 stale save keeps edits, refuses lost update and rereads on demand', async ({
  page,
  browser,
  acl,
}) => {
  await acl.write([
    ...acl.original,
    { ...empty, role: null, user_id: acl.manager, can_manage_acl: true },
  ])
  await open(page, acl)
  const loaded = await acl.read()
  const urls: string[] = []
  const bodies: { entries: Entry[]; expected_entries: Entry[] }[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path !== `/api/v1/reports/${acl.slug}/acl`) return
    urls.push(`${request.method()} ${path}`)
    if (request.method() === 'PUT') bodies.push(request.postDataJSON())
  })
  const other = await browser.newContext({ baseURL: baseURLFor(page) })
  try {
    const auth = await other.request.post('/api/v1/auth/login', {
      data: {
        login: 'acc_acl_manager',
        password: 'SQLplus-browser-fixture-2026',
      },
    })
    expect(auth.status(), 'other manager login').toBe(200)
    const remote = await other.request.put(`/api/v1/reports/${acl.slug}/acl`, {
      headers: { 'x-csrf-token': (await auth.json()).csrf_token },
      data: {
        entries: loaded.map((entry) =>
          entry.user_id === acl.owner
            ? { ...entry, can_view_pii: false }
            : entry,
        ),
      },
    })
    expect(remote.status(), 'other manager revokes PII').toBe(200)
    const remoteEntries = (await remote.json()).entries as Entry[]
    const remoteRows = await stored(acl.slug)
    const exportControl = page.getByRole('checkbox', {
      name: 'Олег Волков (acc_author): Экспорт',
      exact: true,
    })
    const piiControl = page.getByRole('checkbox', {
      name: 'Олег Волков (acc_author): Просмотр персональных данных',
      exact: true,
    })
    await exportControl.uncheck()
    const refused = await saveAcl(page, acl.slug)
    expect(refused.status(), 'stale form is refused').toBe(409)
    expect(
      (await refused.json()).details.message_key,
      'precondition refusal key',
    ).toBe('acl.changed')
    await expect(page.locator('[data-message-key="acl.changed"]')).toHaveText(
      'ACL отчёта изменён после загрузки формы. Перечитайте список и повторите правки.',
    )
    expect(
      await stored(acl.slug),
      'refusal preserves other manager rows',
    ).toEqual(remoteRows)
    await expect(exportControl, 'local export edit remains').not.toBeChecked()
    await expect(piiControl, 'loaded state has not been replaced').toBeChecked()
    await expect(
      page.getByRole('button', { name: 'Перечитать', exact: true }),
    ).toBeVisible()
    expect(urls, `no pre-dialog GET; observed ${urls.join(', ')}`).toEqual([
      `PUT /api/v1/reports/${acl.slug}/acl`,
    ])
    expect(bodies[0]?.expected_entries, 'PUT carries loaded ACL').toEqual(
      loaded,
    )
    await page.getByRole('button', { name: 'Перечитать', exact: true }).click()
    await expect(
      piiControl,
      'reread shows remote PII revocation',
    ).not.toBeChecked()
    await expect(
      exportControl,
      'reread discards local export edit',
    ).toBeChecked()
    await expect(page.locator('[data-message-key="acl.changed"]')).toHaveCount(
      0,
    )
    await expect(
      page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
    ).toBeDisabled()
    await exportControl.uncheck()
    const saved = await saveAcl(page, acl.slug)
    expect(saved.status(), 'edit after reread succeeds').toBe(200)
    expect(bodies[1]?.expected_entries, 'next PUT uses reread ACL').toEqual(
      remoteEntries,
    )
    await expect(
      page.locator('[data-author-panel="acl"] [role="status"]'),
    ).toHaveText('ACL сохранён.')
    expect(
      await acl.read(),
      'saved ACL contains local edit and remote revocation',
    ).toEqual(
      remoteEntries.map((entry) =>
        entry.user_id === acl.owner ? { ...entry, can_export: false } : entry,
      ),
    )
    expect(urls, `ACL requests after recovery: ${urls.join(', ')}`).toEqual([
      `PUT /api/v1/reports/${acl.slug}/acl`,
      `GET /api/v1/reports/${acl.slug}/acl`,
      `PUT /api/v1/reports/${acl.slug}/acl`,
    ])
  } finally {
    await other.close()
  }
})

test('ACL1 consecutive saves use GET then successful PUT entries as preconditions', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const loaded = await acl.read()
  const urls: string[] = []
  const bodies: { entries: Entry[]; expected_entries: Entry[] }[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path !== `/api/v1/reports/${acl.slug}/acl`) return
    urls.push(`${request.method()} ${path}`)
    if (request.method() === 'PUT') bodies.push(request.postDataJSON())
  })
  const exportControl = page.getByRole('checkbox', {
    name: 'Олег Волков (acc_author): Экспорт',
    exact: true,
  })
  await exportControl.uncheck()
  const first = await saveAcl(page, acl.slug)
  expect(first.status(), 'first save accepts loaded GET precondition').toBe(200)
  const firstEntries = (await first.json()).entries as Entry[]
  expect(
    bodies[0]?.expected_entries,
    'first request sends loaded GET entries',
  ).toEqual(loaded)
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toBeDisabled()
  await exportControl.check()
  const second = await saveAcl(page, acl.slug)
  expect(second.status(), 'second save accepts prior PUT precondition').toBe(
    200,
  )
  expect(
    bodies[1]?.expected_entries,
    'second request sends first PUT response',
  ).toEqual(firstEntries)
  await expect(
    page.locator('[data-author-panel="acl"] [role="status"]'),
  ).toHaveText('ACL сохранён.')
  expect(await acl.read(), 'two saves restore original ACL').toEqual(loaded)
  expect(urls, `consecutive save requests: ${urls.join(', ')}`).toEqual([
    `PUT /api/v1/reports/${acl.slug}/acl`,
    `PUT /api/v1/reports/${acl.slug}/acl`,
  ])
})

test('ACL1 retry after a lost PUT response is refused as changed and reread shows the saved rows', async ({
  page,
  acl,
}) => {
  await open(page, acl)
  const loaded = await acl.read()
  const wanted = loaded.map((entry) =>
    entry.user_id === acl.owner ? { ...entry, can_export: false } : entry,
  )
  const exportControl = page.getByRole('checkbox', {
    name: 'Олег Волков (acc_author): Экспорт',
    exact: true,
  })
  await exportControl.uncheck()
  const matcher = (url: URL) =>
    url.pathname === `/api/v1/reports/${acl.slug}/acl`
  let lost = false
  await page.route(matcher, async (route) => {
    if (lost || route.request().method() !== 'PUT') return route.continue()
    lost = true
    const response = await route.fetch()
    expect(response.status(), 'server commits the first save').toBe(200)
    return route.abort('connectionfailed')
  })
  try {
    await page
      .getByRole('button', { name: 'Сохранить ACL', exact: true })
      .click()
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Подтвердить', exact: true })
      .click()
    await expect(
      page.locator(
        '[data-author-panel="acl"] [data-message-key="service.unavailable"]',
      ),
    ).toBeVisible()
    expect(lost, 'the first PUT response was dropped').toBe(true)
    expect(await acl.read(), 'the save without a response is stored').toEqual(
      wanted,
    )
    await expect(exportControl, 'edit stays in the form').not.toBeChecked()
    const refused = await saveAcl(page, acl.slug)
    expect(refused.status(), 'retry of the same form is refused').toBe(409)
    expect(
      (await refused.json()).details.message_key,
      'retry refusal key',
    ).toBe('acl.changed')
    expect(
      refused.request().postDataJSON().expected_entries,
      'retry carries the list loaded before the lost save',
    ).toEqual(loaded)
    await expect(page.locator('[data-message-key="acl.changed"]')).toHaveText(
      'ACL отчёта изменён после загрузки формы. Перечитайте список и повторите правки.',
    )
    expect(await acl.read(), 'refused retry writes nothing').toEqual(wanted)
  } finally {
    await page.unroute(matcher)
  }
  await page.getByRole('button', { name: 'Перечитать', exact: true }).click()
  await expect(page.locator('[data-message-key="acl.changed"]')).toHaveCount(0)
  await expect(exportControl, 'reread shows the saved edit').not.toBeChecked()
  await expect(
    page.getByRole('button', { name: 'Сохранить ACL', exact: true }),
  ).toBeDisabled()
})
