import { expect, type Page } from '@playwright/test'

// S7a1–S7a4 UI helpers, shared here without changing the original specs.
export async function login(page: Page, user = 'acc_author') {
  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill(user)
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
}

export async function create(
  page: Page,
  slug: string,
  title: string,
  folder = 'Northwind',
) {
  await page.goto('/authoring/new')
  await page
    .getByLabel('Источник данных', { exact: true })
    .selectOption({ label: 'northwind' })
  await page.getByLabel('Slug', { exact: true }).fill(slug)
  await page.getByLabel('Название', { exact: true }).fill(title)
  await page.getByLabel('Папка (необязательно)', { exact: true }).fill(folder)
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith('/api/v1/reports') && r.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Создать отчёт', exact: true }).click()
  const response = await pending
  expect(response.status()).toBe(201)
  return response.json()
}

export async function sql(page: Page, value: string) {
  await page
    .getByRole('textbox', { name: 'SQL запроса', exact: true })
    .fill(value)
}

export async function save(page: Page, slug: string) {
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/draft`) &&
      r.request().method() === 'PUT',
  )
  await page.getByRole('button', { name: 'Сохранить', exact: true }).click()
  return pending
}

export async function preview(page: Page, slug: string) {
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/preview`) &&
      r.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Предпросмотр', exact: true }).click()
  return pending
}

export async function parameter(
  page: Page,
  name: string,
  type: string,
  required: boolean,
  value: string | null,
) {
  await page
    .getByRole('button', { name: 'Добавить параметр', exact: true })
    .click()
  const row = page.getByRole('group', { name: /Параметр \d+/ }).last()
  await row.getByLabel('Имя', { exact: true }).fill(name)
  await row.getByLabel('Тип PostgreSQL', { exact: true }).selectOption(type)
  await row.getByLabel('Обязательный', { exact: true }).setChecked(required)
  await row
    .getByLabel('Без значения по умолчанию', { exact: true })
    .setChecked(value === null)
  if (value !== null)
    await row.getByLabel('По умолчанию', { exact: true }).fill(value)
}

export async function tab(page: Page, name: string) {
  await page.getByRole('tab', { name, exact: true }).click()
  await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  )
}

export function column(page: Page, name: string) {
  return page.getByRole('row', { name: new RegExp(`^${name} `) })
}

export async function confirm(page: Page, name: string) {
  await page.getByRole('button', { name: 'Seal ▾', exact: true }).click()
  await page.getByRole('menuitem', { name, exact: true }).click()
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Подтвердить', exact: true })
    .click()
}

export async function action(
  page: Page,
  slug: string,
  name: 'Seal' | 'Publish' | 'Retire',
) {
  const pending = page.waitForResponse(
    (r) =>
      r.url().endsWith(`/reports/${slug}/${name.toLowerCase()}`) &&
      r.request().method() === 'POST',
  )
  await confirm(page, name)
  const response = await pending
  await expect(page.getByRole('dialog')).toHaveCount(0)
  return response
}

export async function history(page: Page, slug: string) {
  const response = await page.request.get(`/api/v1/reports/${slug}/history`)
  expect(response.status()).toBe(200)
  return response.json()
}
