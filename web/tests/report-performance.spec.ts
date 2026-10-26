import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import os from 'node:os'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import { expect, test } from '@playwright/test'
import { fixtureControl } from './report-controls'
import { keepStreamBodies, streamText } from './stream-body'

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})

test('S6b M-FIRST: 100k first-page p95 after three warmups', async ({
  page,
  browser,
}, testInfo) => {
  test.setTimeout(120_000)
  const machine = process.platform === 'win32' ? 'windows' : 'imac'
  expect(['win32', 'darwin']).toContain(process.platform)
  const limits =
    machine === 'windows'
      ? { client_ms: 1000, server_ms: 300 }
      : { client_ms: 2000, server_ms: 600 }
  const baseline = await fixtureControl('baseline')
  expect(baseline).toMatchObject({ rows: 101_285, read_only: 'on' })
  expect(baseline.primary_key).toContain('(order_id, product_id)')
  const repository = fileURLToPath(new URL('../../', import.meta.url))
  const { stdout: revision } = await promisify(execFile)(
    'git',
    ['rev-parse', 'HEAD'],
    { cwd: repository, encoding: 'utf8', windowsHide: true },
  )
  const sourceHashes = Object.fromEntries(
    await Promise.all(
      [
        'src/lib/messages.ts',
        'tests/api_fixture.py',
        'tests/report_fixture.py',
        'tests/report_controls.py',
        'tests/report-controls.ts',
        'tests/report-performance.spec.ts',
      ].map(async (file) => [
        `web/${file}`,
        createHash('sha256')
          .update(await readFile(new URL(`../${file}`, import.meta.url)))
          .digest('hex'),
      ]),
    ),
  )

  await page.goto('/login')
  await page.getByLabel('Логин', { exact: true }).fill('acc_viewer')
  await page
    .getByLabel('Пароль', { exact: true })
    .fill('SQLplus-browser-fixture-2026')
  await page.getByRole('button', { name: 'Войти', exact: true }).click()
  await expect(page).toHaveURL('/')
  const metadata = await page.request.get('/api/v1/reports/order_lines_100k')
  expect(metadata.status()).toBe(200)
  const { revision: report } = await metadata.json()
  expect(report.sort_contract).toEqual([
    { column: 'order_id', direction: 'asc', nulls: 'last', tie_breaker: true },
    {
      column: 'product_id',
      direction: 'asc',
      nulls: 'last',
      tie_breaker: true,
    },
  ])
  expect(report.parameters).toEqual([
    expect.objectContaining({ name: 'order_id', default_value: null }),
  ])

  const warmups: Record<string, unknown>[] = []
  const samples: {
    iteration: number
    client_ms: number
    server_ms: number
    trace_id: string
    row_count: number
    active_runs: number
  }[] = []
  expect(await fixtureControl('idle')).toEqual({ active_runs: 0 })
  for (let iteration = 0; iteration < 23; iteration++) {
    const responsePromise = page.waitForResponse((response) => {
      const request = response.request()
      return (
        request.method() === 'POST' &&
        response.url().endsWith('/order_lines_100k/run') &&
        request.postDataJSON().offset === 0
      )
    })
    const start = performance.now()
    await page.goto('/r/order_lines_100k', { waitUntil: 'domcontentloaded' })
    await page.waitForFunction(() => {
      const cell = document.querySelector('[row-id="0"] [col-id="order_id"]')
      return (
        cell !== null &&
        /^\d+$/.test(cell.textContent?.trim() ?? '') &&
        cell.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })
      )
    })
    const clientMs = performance.now() - start
    const response = await responsePromise
    expect(response.status()).toBe(200)
    const request = response.request().postDataJSON()
    expect(request).toMatchObject({ offset: 0, page_size: 100 })
    expect(request.parameters.order_id ?? null).toBeNull()
    expect(request.sort ?? []).toEqual([])
    await expect(page.getByLabel('order_id', { exact: true })).toHaveValue('')
    const records = (await streamText(response))
      .trimEnd()
      .split('\n')
      .map((line) => JSON.parse(line))
    expect(records[0]).toMatchObject({ type: 'header', page: { offset: 0 } })
    expect(records.filter((record) => record.type === 'row')).toHaveLength(100)
    expect(records.at(-1)).toMatchObject({
      type: 'trailer',
      error: null,
      truncation_reasons: ['page_size'],
    })
    const traceId = records[0].trace_id as string
    const status = await page.request.get('/api/v1/runs/' + traceId)
    expect(status.status()).toBe(200)
    const run = await status.json()
    expect(run).toMatchObject({
      trace_id: traceId,
      kind: 'view',
      status: 'succeeded',
      row_count: 100,
      error_class: null,
    })
    expect(Number.isInteger(run.duration_ms)).toBe(true)
    expect(run.duration_ms).toBeGreaterThanOrEqual(0)
    expect(run.finished_at).not.toBeNull()
    const idle = await fixtureControl('idle')
    expect(idle).toEqual({ active_runs: 0 })
    const sample = {
      iteration: iteration < 3 ? iteration + 1 : iteration - 2,
      client_ms: clientMs,
      server_ms: run.duration_ms as number,
      trace_id: traceId,
      row_count: run.row_count as number,
      active_runs: idle.active_runs as number,
    }
    if (iteration < 3) warmups.push(sample)
    else samples.push(sample)
  }
  expect(samples).toHaveLength(20)
  const p95 = {
    client_ms: samples
      .map((sample) => sample.client_ms)
      .sort((a, b) => a - b)[18]!,
    server_ms: samples
      .map((sample) => sample.server_ms)
      .sort((a, b) => a - b)[18]!,
  }
  const evidence = {
    protocol: 'M-FIRST',
    measured_at: new Date().toISOString(),
    source_commit: revision.trim(),
    source_sha256: sourceHashes,
    machine: {
      name: machine,
      platform: process.platform,
      release: os.release(),
      arch: process.arch,
      cpu: os.cpus()[0]?.model,
      logical_cpus: os.cpus().length,
      ram_bytes: os.totalmem(),
    },
    runtime: { node: process.version, chromium: browser.version() },
    baseline,
    url: '/r/order_lines_100k',
    actor: 'acc_viewer',
    parameters: { order_id: null },
    sort_contract: report.sort_contract,
    page_size: 100,
    row_cap: 500,
    client_interval:
      'Node performance.now: page.goto to visible numeric order_id data cell',
    server_interval:
      'GET /api/v1/runs/{trace_id}: terminal view run.duration_ms, offset=0',
    p95_method: 'nearest-rank: ceil(0.95 * 20) = 19; warmups excluded',
    warmups_discarded: warmups,
    samples,
    p95,
    limits,
    passed:
      p95.client_ms <= limits.client_ms && p95.server_ms <= limits.server_ms,
  }
  const text = JSON.stringify(evidence, null, 2) + '\n'
  const artifact = testInfo.outputPath('m-first-100k.json')
  await writeFile(artifact, text)
  await testInfo.attach('M-FIRST 100k', {
    path: artifact,
    contentType: 'application/json',
  })
  if (process.env.SQLPLUS_UPDATE_EVIDENCE === '1') {
    const directory = new URL('../../docs/evidence/', import.meta.url)
    await mkdir(directory, { recursive: true })
    await writeFile(
      new URL(`s6b-m-first-${machine}-100k.json`, directory),
      text,
    )
  }
  console.log(
    JSON.stringify({
      protocol: 'M-FIRST',
      p95,
      limits,
      passed: evidence.passed,
    }),
  )
  expect(await page.pageErrors()).toEqual([])
  expect(p95.client_ms).toBeLessThanOrEqual(limits.client_ms)
  expect(p95.server_ms).toBeLessThanOrEqual(limits.server_ms)
})
