import { randomUUID } from 'node:crypto'
import { expect, test, type APIRequestContext } from '@playwright/test'
import { login } from './authoring-helpers'

// Report authoring is setup; this acceptance exercises admin creation and viewing.
async function publish(
  api: APIRequestContext,
  headers: Record<string, string>,
  slug: string,
  connectionId: string,
  userId: string,
) {
  const path = `/api/v1/reports/${slug}`
  const created = await api.post('/api/v1/reports', {
    headers,
    data: { slug, title: slug, connection_id: connectionId },
  })
  expect(created.status(), await created.text()).toBe(201)
  const draft = await (await api.get(`${path}/draft`)).json()
  const body: Record<string, unknown> = {
    version: draft.version,
    sql_text: 'SELECT 42::integer AS answer',
    parameters: [],
    visualization: 'table',
    chart_config: null,
    budget: {},
    export_budget: {},
    export_allowed: false,
    columns: [],
    links: [],
    sort_contract: null,
  }
  const saved = await api.put(`${path}/draft`, { headers, data: body })
  expect(saved.status(), await saved.text()).toBe(200)
  const preview = await api.post(`${path}/preview`, {
    headers,
    data: {
      version: (await saved.json()).version,
      parameters: {},
    },
  })
  expect(preview.status(), await preview.text()).toBe(200)
  expect(
    JSON.parse((await preview.text()).trim().split('\n').at(-1)!).error,
  ).toBeNull()
  const captured = await (await api.get(`${path}/draft`)).json()
  Object.assign(body, {
    version: captured.version,
    columns: captured.columns.map((column: Record<string, unknown>) => ({
      ...column,
      sortable: true,
      is_key: true,
    })),
    sort_contract: [
      { column: 'answer', direction: 'asc', nulls: 'last', tie_breaker: true },
    ],
  })
  const ready = await api.put(`${path}/draft`, { headers, data: body })
  expect(ready.status(), await ready.text()).toBe(200)
  const sealed = await api.post(`${path}/seal`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { version: (await ready.json()).version },
  })
  expect(sealed.status(), await sealed.text()).toBe(201)
  const revisionId = (await sealed.json()).revision_id
  const published = await api.post(`${path}/publish`, {
    headers: { ...headers, 'Idempotency-Key': randomUUID() },
    data: { revision_id: revisionId },
  })
  expect(published.status(), await published.text()).toBe(200)
  const entries = (await (await api.get(`${path}/acl`)).json()).entries
  entries.push({
    role: null,
    user_id: userId,
    can_view: true,
    can_export: false,
    can_view_pii: false,
    can_edit: false,
    can_publish: false,
    can_manage_acl: false,
  })
  expect(
    (await api.put(`${path}/acl`, { headers, data: { entries } })).status(),
  ).toBe(200)
}

test('S10: new viewer runs on a new connection after extension refusal; admin sees the first run', async ({
  page,
  browser,
}) => {
  const name = `s10_accept_${randomUUID().replaceAll('-', '').slice(0, 8)}`
  const password = 'S10-temporary-password-2026'
  let userId: string | undefined
  let connectionId: string | undefined
  let extensionId: string | undefined
  await login(page, 'acc_admin')
  const viewerContext = await browser.newContext({
    baseURL: new URL(page.url()).origin,
  })
  try {
    await page.goto('/admin/users')
    await page
      .getByRole('button', { name: 'Создать пользователя', exact: true })
      .click()
    let dialog = page.getByRole('dialog')
    await dialog.getByLabel('Логин', { exact: true }).fill(name)
    await dialog.getByLabel('Имя', { exact: true }).fill(name)
    await dialog.getByLabel('Временный пароль', { exact: true }).fill(password)
    const userCreated = page.waitForResponse(
      (r) =>
        r.url().endsWith('/admin/users') && r.request().method() === 'POST',
    )
    await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
    const userResponse = await userCreated
    expect(userResponse.status()).toBe(201)
    const user = await userResponse.json()
    userId = user.user_id
    expect(user.role).toBe('viewer')

    await page.goto('/admin/connections')
    const target = (
      await (
        await page.request.get('/api/v1/admin/connections?search=northwind')
      ).json()
    ).items.find((item: { name: string }) => item.name === 'northwind')
    await page
      .getByRole('button', { name: 'Создать подключение', exact: true })
      .click()
    dialog = page.getByRole('dialog')
    for (const [label, value] of Object.entries({
      Название: name,
      Хост: target.host,
      Порт: String(target.port),
      'База данных': target.dbname,
      'Пользователь БД': target.username,
    }))
      await dialog.getByLabel(label, { exact: true }).fill(value as string)
    await dialog.getByLabel('Хранение секрета').selectOption('env')
    await dialog
      .getByLabel('Переменная окружения', { exact: true })
      .fill('SQLPLUS_TARGET_PASSWORD_E2E')
    const connectionCreated = page.waitForResponse(
      (r) =>
        r.url().endsWith('/admin/connections') &&
        r.request().method() === 'POST',
    )
    await dialog.getByRole('button', { name: 'Создать', exact: true }).click()
    const connectionResponse = await connectionCreated
    expect(connectionResponse.status()).toBe(201)
    connectionId = (await connectionResponse.json()).connection_id

    // From here setup writes use the API; no stale CSRF token is reused by UI mutations.
    const headers = {
      'X-CSRF-Token': (
        await (await page.request.get('/api/v1/auth/csrf')).json()
      ).csrf_token,
    }
    expect(
      (
        await page.request.put(
          `/api/v1/admin/connections/${connectionId}/acl`,
          {
            headers,
            data: {
              entries: [
                { role: 'admin', user_id: null, can_use: true },
                { role: null, user_id: userId, can_use: true },
              ],
            },
          },
        )
      ).status(),
    ).toBe(200)
    await publish(page.request, headers, name, connectionId!, userId!)
    const extension = await page.request.post('/api/v1/admin/extensions', {
      headers,
      data: { name, kind: 'nl', enabled: true, base_url: 'http://127.0.0.1:1' },
    })
    expect(extension.status()).toBe(201)
    extensionId = (await extension.json()).extension_id
    // X1 has no question form yet: exercise the actual core HTTP guard explicitly.
    const refused = await page.request.post('/api/ext/nl/v1/ask', {
      headers,
      data: {
        extension_name: name,
        question: 'Show sales',
        connection_id: connectionId,
      },
    })
    expect(refused.status()).toBe(503)
    expect(await refused.json()).toMatchObject({
      error_class: 'extension_unavailable',
      details: {
        reason: 'unreachable',
        message_key: 'extension.adapter_unavailable',
      },
    })

    const viewer = await viewerContext.newPage()
    await viewer.goto('/login')
    await viewer.getByLabel('Логин', { exact: true }).fill(name)
    await viewer.getByLabel('Пароль', { exact: true }).fill(password)
    await viewer.getByRole('button', { name: 'Войти', exact: true }).click()
    await expect(viewer).toHaveURL('/')
    const before = await page.request.get(
      `/api/v1/admin/runs?user_id=${userId}`,
    )
    expect((await before.json()).items).toEqual([])
    const running = viewer.waitForResponse(`**/api/v1/reports/${name}/run`)
    await viewer.goto(`/r/${name}`)
    const run = await running
    expect(run.status()).toBe(200)
    await expect(
      viewer.getByRole('grid', { name: 'Данные отчёта' }),
    ).toBeVisible()
    await expect(
      viewer.getByRole('gridcell').filter({ hasText: /^42$/ }).first(),
    ).toBeVisible()
    const trace = run.headers()['x-sqlplus-trace-id']!
    expect(trace).toBeTruthy()
    const status = await (
      await viewer.request.get(`/api/v1/runs/${trace}`)
    ).json()
    expect(status).toMatchObject({
      status: 'succeeded',
      completeness: 'complete',
    })
    expect(status.row_count).toBeGreaterThan(0)
    await page.goto(`/admin/runs?trace_id=${trace}`)
    const row = page.getByRole('table', { name: 'Запуски' }).locator('tbody tr')
    await expect(row).toHaveCount(1)
    await expect(row).toContainText('Успешно')
    // Separate columns must identify user, report and connection, even with equal names.
    for (const index of [2, 3, 4])
      await expect(row.getByRole('cell').nth(index)).toHaveText(name)
    await row
      .getByRole('button', { name: `Подробнее о запуске ${trace}` })
      .click()
    const detail = page.getByRole('dialog', {
      name: `Запуск ${trace.slice(0, 8)}`,
    })
    await expect(detail.getByText(trace, { exact: true })).toBeVisible()
    await expect(detail).toContainText('Полный результат')
    expect(await viewer.pageErrors()).toEqual([])
    expect(await page.pageErrors()).toEqual([])
  } finally {
    await viewerContext.close()
    const headers = {
      'X-CSRF-Token': (
        await (await page.request.get('/api/v1/auth/csrf')).json()
      ).csrf_token,
    }
    const report = await page.request.get(`/api/v1/reports/${name}`)
    if (report.ok()) {
      const revision = (await report.json()).report.published_revision_id
      if (revision)
        expect(
          (
            await page.request.post(`/api/v1/reports/${name}/retire`, {
              headers: { ...headers, 'Idempotency-Key': randomUUID() },
              data: { revision_id: revision },
            })
          ).status(),
        ).toBe(200)
    }
    if (extensionId) {
      expect(
        (
          await page.request.patch(`/api/v1/admin/extensions/${extensionId}`, {
            headers,
            data: { enabled: false },
          })
        ).status(),
      ).toBe(200)
      expect(
        (
          await page.request.delete(`/api/v1/admin/extensions/${extensionId}`, {
            headers,
          })
        ).status(),
      ).toBe(204)
    }
    if (connectionId)
      expect(
        (
          await page.request.patch(
            `/api/v1/admin/connections/${connectionId}`,
            { headers, data: { is_active: false } },
          )
        ).status(),
      ).toBe(200)
    if (userId)
      expect(
        (
          await page.request.patch(`/api/v1/admin/users/${userId}`, {
            headers,
            data: { is_active: false },
          })
        ).status(),
      ).toBe(200)
  }
})
