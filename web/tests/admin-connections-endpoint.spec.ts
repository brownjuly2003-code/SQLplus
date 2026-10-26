import { randomUUID } from 'node:crypto'
import { expect, test, type APIResponse, type Page } from '@playwright/test'
import { login } from './authoring-helpers'

// S12: a stored target password never follows a connection to a new host or
// port, and an env secret names only a SQLPLUS_TARGET_PASSWORD_ variable.
const SECRET = 'SQLPLUS_TARGET_PASSWORD_E2E'
const REFUSED = [
  'SQLPLUS_SECRET_KEY',
  'PGPASSWORD',
  'SQLPLUS_TARGET_PASSWORD_',
  'SQLPLUS_TARGET_PASSWORD_e2e',
  'XSQLPLUS_TARGET_PASSWORD_E2E',
]
// The form field cannot hold these; only the API sees them.
const REFUSED_BY_API = [
  `${SECRET}\n`,
  `SQLPLUS_TARGET_PASSWORD_${'A'.repeat(105)}`,
]

type Target = { host: string; port: number; dbname: string; username: string }

async function open(page: Page) {
  await login(page, 'acc_admin')
  await page.goto('/admin/connections')
  await expect(page.getByRole('table', { name: 'Подключения' })).toBeVisible()
}

async function source(page: Page): Promise<Target> {
  const response = await page.request.get(
    '/api/v1/admin/connections?search=northwind',
  )
  expect(response.ok()).toBeTruthy()
  return (await response.json()).items.find(
    (item: { name: string }) => item.name === 'northwind',
  )
}

async function csrf(page: Page) {
  const response = await page.request.get('/api/v1/auth/csrf')
  return { 'X-CSRF-Token': (await response.json()).csrf_token }
}

function unique(prefix: string) {
  return `${prefix}_${randomUUID().replaceAll('-', '').slice(0, 8)}`
}

function write(target: Target, name: string, env_var = SECRET) {
  return {
    name,
    host: target.host,
    port: target.port,
    dbname: target.dbname,
    username: target.username,
    secret_provider: 'env',
    secret: { env_var },
  }
}

// PATCH never contacts the target, so the new port need not listen.
function otherPort(port: number) {
  return port === 65535 ? port - 1 : port + 1
}

// Still a local host: the verify-full rule of remote hosts stays out.
function otherHost(host: string) {
  return host === 'localhost' ? '127.0.0.1' : 'localhost'
}

async function refused(response: APIResponse, key: string) {
  expect(response.status(), await response.text()).toBe(400)
  expect(await response.json()).toMatchObject({
    error_class: 'invalid_request',
    details: { message_key: key },
  })
}

// The rows stay for the run, as in the other specs, but none stays active.
async function deactivate(page: Page, name: string) {
  const headers = await csrf(page)
  const response = await page.request.get(
    `/api/v1/admin/connections?search=${encodeURIComponent(name)}`,
  )
  expect(response.ok()).toBeTruthy()
  for (const item of (await response.json()).items)
    if (item.is_active)
      expect(
        (
          await page.request.patch(
            `/api/v1/admin/connections/${item.connection_id}`,
            { headers, data: { is_active: false } },
          )
        ).status(),
      ).toBe(200)
}

test.afterEach(async ({ page }) => {
  expect(await page.pageErrors()).toEqual([])
})

test('a new port asks for the secret before any PATCH; with it one PATCH moves the endpoint', async ({
  page,
  playwright,
  baseURL,
}) => {
  await open(page)
  const name = unique('s12_endpoint_ui')
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.method() !== 'GET' && r.url().includes('/api/v1/admin/connections'))
      writes.push(`${r.method()} ${new URL(r.url()).pathname}`)
  })
  try {
    // The filtered list holds only this row and is refreshed by the save.
    await page.getByLabel('Поиск подключений').fill(name)
    await page.getByRole('button', { name: 'Применить фильтры' }).click()
    await expect(page.getByRole('status')).toContainText(
      'Подключения не найдены',
    )
    const target = await source(page)
    await page
      .getByRole('button', { name: 'Создать подключение', exact: true })
      .click()
    const create = page.getByRole('dialog')
    for (const [label, value] of Object.entries({
      Название: name,
      Хост: target.host,
      Порт: String(target.port),
      'База данных': target.dbname,
      'Пользователь БД': target.username,
    }))
      await create.getByLabel(label, { exact: true }).fill(value)
    await create.getByLabel('Хранение секрета').selectOption('env')
    const env = create.getByLabel('Переменная окружения', { exact: true })
    await expect(env).toHaveAccessibleDescription(/SQLPLUS_TARGET_PASSWORD_/)
    await expect(env).toHaveAttribute('maxlength', '128')
    for (const value of REFUSED) {
      await env.fill(value)
      expect(
        await env.evaluate(
          (input: HTMLInputElement) => input.validity.patternMismatch,
        ),
        value,
      ).toBe(true)
    }
    // The browser keeps a refused name from being submitted.
    await create.getByRole('button', { name: 'Создать', exact: true }).click()
    await env.fill(SECRET)
    // The detail that opens asks for the row again; the answer lands after
    // the edit below, as on a slow server, and must keep it. Meanwhile
    // another admin changes the row: the save sends only what was typed here.
    let release = () => {}
    const held = new Promise<void>((resolve) => (release = resolve))
    await page.route(
      /\/api\/v1\/admin\/connections\/[0-9a-f-]+$/,
      async (route) => {
        if (route.request().method() === 'GET') await held
        await route.continue()
      },
    )
    const posted = page.waitForResponse(
      (r) =>
        r.url().endsWith('/admin/connections') &&
        r.request().method() === 'POST',
    )
    await create.getByRole('button', { name: 'Создать', exact: true }).click()
    const response = await posted
    expect(response.status()).toBe(201)
    const item = await response.json()
    expect(JSON.stringify(item)).not.toContain(SECRET)
    expect(writes).toEqual(['POST /api/v1/admin/connections'])

    const path = `/api/v1/admin/connections/${item.connection_id}`
    const dialog = page.getByRole('dialog', { name, exact: true })
    const port = otherPort(item.port)
    await dialog.getByLabel('Порт', { exact: true }).fill(String(port))
    const concurrency = item.max_concurrency + 1
    const other = await playwright.request.newContext({ baseURL })
    try {
      const signed = await other.post('/api/v1/auth/login', {
        data: { login: 'acc_admin', password: 'SQLplus-browser-fixture-2026' },
      })
      expect(signed.status(), 'second admin session').toBe(200)
      const changed = await other.patch(path, {
        headers: { 'X-CSRF-Token': (await signed.json()).csrf_token },
        data: { max_concurrency: concurrency },
      })
      expect(changed.status(), await changed.text()).toBe(200)
    } finally {
      await other.dispose()
    }
    const reloaded = page.waitForResponse(
      (r) => r.url().endsWith(path) && r.request().method() === 'GET',
    )
    release()
    expect((await reloaded).status()).toBe(200)
    await expect(dialog.getByLabel('Порт', { exact: true })).toHaveValue(
      String(port),
    )
    await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await expect(
      dialog.locator('[data-message-key="connection.secret_required"]'),
    ).toContainText('введите секрет заново')
    await expect(dialog.getByLabel('Заменить секрет')).toBeChecked()
    await expect(dialog.getByLabel('Пароль БД', { exact: true })).toBeVisible()
    await expect(dialog.getByLabel('Порт', { exact: true })).toHaveValue(
      String(port),
    )
    expect(writes).toEqual(['POST /api/v1/admin/connections'])

    await dialog.getByLabel('Хранение секрета').selectOption('env')
    await dialog
      .getByLabel('Переменная окружения', { exact: true })
      .fill(SECRET)
    const patched = page.waitForResponse(
      (r) => r.url().endsWith(path) && r.request().method() === 'PATCH',
    )
    await dialog.getByRole('button', { name: 'Сохранить', exact: true }).click()
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Подтвердить' })
      .click()
    const saved = await patched
    expect(saved.status()).toBe(200)
    expect(saved.request().postDataJSON()).toEqual({
      port,
      secret_provider: 'env',
      secret: { env_var: SECRET },
    })
    await expect(dialog.getByRole('status')).toContainText(
      'Изменения сохранены',
    )
    await expect(
      dialog.getByLabel('Переменная окружения', { exact: true }),
    ).toHaveCount(0)
    await expect(dialog.getByText('Аудит ещё не выполнен')).toBeVisible()
    // Filled again from the saved row, the change of the other admin kept.
    await expect(dialog.getByLabel('Порт', { exact: true })).toHaveValue(
      String(port),
    )
    await expect(dialog.getByLabel('Одновременные запросы')).toHaveValue(
      String(concurrency),
    )
    expect(writes).toEqual(['POST /api/v1/admin/connections', `PATCH ${path}`])

    await dialog.getByRole('button', { name: 'Закрыть', exact: true }).click()
    const row = page
      .getByRole('table', { name: 'Подключения' })
      .locator('tbody tr')
    await expect(row).toHaveCount(1)
    await expect(row).toContainText(`${item.host}:${port}`)
  } finally {
    await deactivate(page, name)
  }
})

test('API: a new host or port without a secret is refused and writes nothing; other fields need none', async ({
  page,
}) => {
  await login(page, 'acc_admin')
  const name = unique('s12_endpoint_api')
  try {
    const headers = await csrf(page)
    const created = await page.request.post('/api/v1/admin/connections', {
      headers,
      data: write(await source(page), name),
    })
    expect(created.status(), await created.text()).toBe(201)
    const path = `/api/v1/admin/connections/${(await created.json()).connection_id}`
    const read = async () => (await page.request.get(path)).json()
    const stored = await read()
    const host = otherHost(stored.host)
    const port = otherPort(stored.port)
    for (const data of [
      { port },
      { host },
      { host, port },
      // Fields allowed on their own are not written with a refused endpoint.
      { name: `${name}_renamed`, is_active: false, port },
    ]) {
      await refused(
        await page.request.patch(path, { headers, data }),
        'connection.secret_required',
      )
      expect(await read(), JSON.stringify(data)).toEqual(stored)
    }
    const renamed = { ...stored, name: `${name}_renamed` }
    for (const data of [
      { name: renamed.name },
      // The stored endpoint sent again is no new endpoint.
      { host: stored.host, port: stored.port },
    ]) {
      const response = await page.request.patch(path, { headers, data })
      expect(response.status(), await response.text()).toBe(200)
      expect(await response.json()).toEqual(renamed)
    }
    // No other field needs a secret (is_active: the cleanup); PATCH never
    // contacts the target.
    const others = {
      dbname: `${stored.dbname}_other`,
      username: `${stored.username}_other`,
      sslmode: 'require',
      default_budget: { row_cap: 100 },
      max_concurrency: 2,
    }
    const changed = await page.request.patch(path, { headers, data: others })
    expect(changed.status(), await changed.text()).toBe(200)
    expect(await changed.json()).toEqual({
      ...renamed,
      ...others,
      grant_audit: {},
    })
    const moved = await page.request.patch(path, {
      headers,
      data: { host, port, secret_provider: 'env', secret: { env_var: SECRET } },
    })
    expect(moved.status(), await moved.text()).toBe(200)
    expect(await read()).toEqual({
      ...renamed,
      ...others,
      host,
      port,
      grant_audit: {},
    })
  } finally {
    await deactivate(page, name)
  }
})

test('API: an env secret names only a SQLPLUS_TARGET_PASSWORD_ variable', async ({
  page,
}) => {
  await login(page, 'acc_admin')
  const name = unique('s12_env_name')
  try {
    const target = await source(page)
    const headers = await csrf(page)
    const post = (env_var: string) =>
      page.request.post('/api/v1/admin/connections', {
        headers,
        data: write(target, name, env_var),
      })
    for (const env_var of [...REFUSED, ...REFUSED_BY_API]) {
      const response = await post(env_var)
      // The answer of any other invalid body; the name is not echoed.
      await refused(response, 'request.invalid')
      expect(await response.text()).not.toContain(env_var)
    }
    const listed = await page.request.get(
      `/api/v1/admin/connections?search=${encodeURIComponent(name)}`,
    )
    expect((await listed.json()).items).toEqual([])

    const created = await post(SECRET)
    expect(created.status(), await created.text()).toBe(201)
    const path = `/api/v1/admin/connections/${(await created.json()).connection_id}`
    const read = async () => (await page.request.get(path)).json()
    const stored = await read()
    const port = otherPort(stored.port)
    for (const env_var of [...REFUSED, ...REFUSED_BY_API])
      for (const data of [
        { secret_provider: 'env', secret: { env_var } },
        { port, secret_provider: 'env', secret: { env_var } },
      ]) {
        await refused(
          await page.request.patch(path, { headers, data }),
          'request.invalid',
        )
        expect(await read(), JSON.stringify(data)).toEqual(stored)
      }
    // The longest accepted name fills the 128 characters of the form field.
    for (const env_var of [
      `SQLPLUS_TARGET_PASSWORD_${'A'.repeat(104)}`,
      SECRET,
    ]) {
      const response = await page.request.patch(path, {
        headers,
        data: { secret_provider: 'env', secret: { env_var } },
      })
      expect(response.status(), await response.text()).toBe(200)
    }
  } finally {
    await deactivate(page, name)
  }
})
