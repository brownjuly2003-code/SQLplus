import { execFile } from 'node:child_process'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import os from 'node:os'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'
import {
  expect,
  test,
  type Browser,
  type Page,
  type TestInfo,
} from '@playwright/test'
import { fixtureControl } from './report-controls'
import { keepStreamBodies, streamText } from './stream-body'

test.beforeEach(async ({ page }) => {
  await keepStreamBodies(page)
})

const machine = process.platform === 'win32' ? 'windows' : 'imac'
const limits =
  machine === 'windows'
    ? { client_ms: 1000, server_ms: 300 }
    : { client_ms: 2000, server_ms: 600 }
const evidenceDirectory = new URL('../../docs/evidence/', import.meta.url)
const updateEvidence = process.env.SQLPLUS_UPDATE_EVIDENCE === '1'
// The limits belong to the protocol machines of ACCEPTANCE §6, Windows and
// the iMac. Elsewhere (the Linux container of CI) the regular suite skips the
// M-FIRST series; an evidence run there fails on the platform check.
const protocolMachine = ['win32', 'darwin'].includes(process.platform)
const skipReason = 'M-FIRST limits are set for Windows and the iMac only'

type Sample = {
  iteration: number
  client_ms: number
  server_ms: number
  trace_id: string
  row_count: number
  active_runs: number
}
type P95 = { client_ms: number; server_ms: number }

async function provenance(browser: Browser) {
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
  return {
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
  }
}

const protocol = {
  actor: 'acc_viewer',
  parameters: { order_id: null },
  page_size: 100,
  row_cap: 500,
  client_interval:
    'Node performance.now: page.goto to visible numeric order_id data cell',
  server_interval:
    'GET /api/v1/runs/{trace_id}: terminal view run.duration_ms, offset=0',
  p95_method: 'nearest-rank: ceil(0.95 * 20) = 19; warmups excluded',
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

// ACCEPTANCE §7.6: three warm-ups and twenty first pages of REF-3, each
// from page.goto to the first visible data cell, with the server interval of
// the same run.
async function firstPages(page: Page, slug: string) {
  const metadata = await page.request.get(`/api/v1/reports/${slug}`)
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

  const warmups: Sample[] = []
  const samples: Sample[] = []
  expect(await fixtureControl('idle')).toEqual({ active_runs: 0 })
  for (let iteration = 0; iteration < 23; iteration++) {
    const responsePromise = page.waitForResponse((response) => {
      const request = response.request()
      return (
        request.method() === 'POST' &&
        response.url().endsWith(`/${slug}/run`) &&
        request.postDataJSON().offset === 0
      )
    })
    const start = performance.now()
    await page.goto(`/r/${slug}`, { waitUntil: 'domcontentloaded' })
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
  const p95: P95 = {
    client_ms: samples
      .map((sample) => sample.client_ms)
      .sort((a, b) => a - b)[18]!,
    server_ms: samples
      .map((sample) => sample.server_ms)
      .sort((a, b) => a - b)[18]!,
  }
  return {
    url: `/r/${slug}`,
    sort_contract: report.sort_contract,
    warmups_discarded: warmups,
    samples,
    p95,
  }
}

function withinLimits(p95: P95) {
  return p95.client_ms <= limits.client_ms && p95.server_ms <= limits.server_ms
}

async function record(testInfo: TestInfo, name: string, text: string) {
  const artifact = testInfo.outputPath(`${name}.json`)
  await writeFile(artifact, text)
  await testInfo.attach(name, {
    path: artifact,
    contentType: 'application/json',
  })
}

test('S6b M-FIRST: 100k first-page p95 after three warmups', async ({
  page,
  browser,
}, testInfo) => {
  test.skip(!protocolMachine && !updateEvidence, skipReason)
  test.setTimeout(120_000)
  expect(['win32', 'darwin']).toContain(process.platform)
  const baseline = await fixtureControl('baseline')
  expect(baseline).toMatchObject({ rows: 101_285, read_only: 'on' })
  expect(baseline.primary_key).toContain('(order_id, product_id)')
  await login(page)
  const series = await firstPages(page, 'order_lines_100k')
  const origin = await provenance(browser)
  const evidence = {
    protocol: 'M-FIRST',
    ...origin,
    baseline,
    url: series.url,
    actor: protocol.actor,
    parameters: protocol.parameters,
    sort_contract: series.sort_contract,
    page_size: protocol.page_size,
    row_cap: protocol.row_cap,
    client_interval: protocol.client_interval,
    server_interval: protocol.server_interval,
    p95_method: protocol.p95_method,
    warmups_discarded: series.warmups_discarded,
    samples: series.samples,
    p95: series.p95,
    limits,
    passed: withinLimits(series.p95),
  }
  const text = JSON.stringify(evidence, null, 2) + '\n'
  await record(testInfo, 'M-FIRST 100k', text)
  if (updateEvidence) {
    await mkdir(evidenceDirectory, { recursive: true })
    await writeFile(
      new URL(`s6b-m-first-${machine}-100k.json`, evidenceDirectory),
      text,
    )
  }
  console.log(
    JSON.stringify({
      protocol: 'M-FIRST',
      p95: series.p95,
      limits,
      passed: evidence.passed,
    }),
  )
  expect(await page.pageErrors()).toEqual([])
  expect(series.p95.client_ms).toBeLessThanOrEqual(limits.client_ms)
  expect(series.p95.server_ms).toBeLessThanOrEqual(limits.server_ms)
})

// UI-7 in S13 (ACCEPTANCE §7.6): the ×1M series and the ×100k series of the
// same machine in one run, for the scale rule; the ×100k client p95 repeats
// the S6b record of this machine within ±15 %. The server ±15 % is the A/B
// of S6b code and HEAD in one window, web/tests/mfirst_ab.py (owner decision
// 2026-11-07); its change to the record is only written. The evidence run
// writes docs/evidence/s13-m-first-<machine>-1m.json and holds every time
// bound; the regular suite holds the scale rule, which compares two series of
// one run.
test('S13 M-FIRST: 1M first page keeps the limits and the scale rule', async ({
  page,
  browser,
}, testInfo) => {
  test.skip(!protocolMachine && !updateEvidence, skipReason)
  test.setTimeout(600_000)
  expect(['win32', 'darwin']).toContain(process.platform)
  const baseline100k = await fixtureControl('baseline')
  expect(baseline100k).toMatchObject({ rows: 101_285, read_only: 'on' })
  expect(baseline100k.primary_key).toContain('(order_id, product_id)')
  const baseline1m = await fixtureControl('baseline-1m')
  expect(baseline1m).toMatchObject({ rows: 1_002_075, read_only: 'on' })
  expect(baseline1m.primary_key).toContain('(order_id, product_id)')
  await login(page)
  const series100k = await firstPages(page, 'order_lines_100k')
  const series1m = await firstPages(page, 'order_lines_1m')
  const origin = await provenance(browser)

  const reference = series100k.p95.server_ms
  const bound = Math.max(2 * reference, reference + 50)
  const scale = {
    rule: 'p95_server(1M) <= max(2 * p95_server(100k), p95_server(100k) + 50 ms)',
    p95_server_100k_ms: reference,
    p95_server_1m_ms: series1m.p95.server_ms,
    bound_ms: bound,
    passed: series1m.p95.server_ms <= bound,
  }
  // Same machine, same volume: the S6b record of this machine, if it has one.
  const recordName = `s6b-m-first-${machine}-100k.json`
  const previous = await readFile(
    new URL(recordName, evidenceDirectory),
    'utf8',
  )
    .then((text) => JSON.parse(text) as { p95: P95; measured_at: string })
    .catch(() => null)
  const change = (key: keyof P95) =>
    previous &&
    Math.abs(series100k.p95[key] - previous.p95[key]) / previous.p95[key]
  const variance = previous && {
    record: `docs/evidence/${recordName}`,
    record_measured_at: previous.measured_at,
    record_p95: previous.p95,
    p95: series100k.p95,
    change: { client: change('client_ms'), server: change('server_ms') },
    limit: 0.15,
    server_variance: 'A/B in one window: web/tests/mfirst_ab.py',
    passed: change('client_ms')! <= 0.15,
  }
  const passed =
    withinLimits(series100k.p95) &&
    withinLimits(series1m.p95) &&
    scale.passed &&
    (variance?.passed ?? true)
  const evidence = {
    protocol: 'M-FIRST',
    slice: 'S13',
    ...origin,
    ...protocol,
    limits,
    series: {
      '100k': { baseline: baseline100k, ...series100k },
      '1m': { baseline: baseline1m, ...series1m },
    },
    scale,
    variance,
    passed,
  }
  const text = JSON.stringify(evidence, null, 2) + '\n'
  await record(testInfo, 'M-FIRST 1m', text)
  if (updateEvidence) {
    await mkdir(evidenceDirectory, { recursive: true })
    await writeFile(
      new URL(`s13-m-first-${machine}-1m.json`, evidenceDirectory),
      text,
    )
  }
  console.log(
    JSON.stringify({
      protocol: 'M-FIRST',
      slice: 'S13',
      p95_100k: series100k.p95,
      p95_1m: series1m.p95,
      scale,
      variance: variance && variance.change,
      passed,
    }),
  )
  expect(await page.pageErrors()).toEqual([])
  expect(series1m.p95.server_ms).toBeLessThanOrEqual(bound)
  if (updateEvidence) {
    for (const p95 of [series100k.p95, series1m.p95]) {
      expect(p95.client_ms).toBeLessThanOrEqual(limits.client_ms)
      expect(p95.server_ms).toBeLessThanOrEqual(limits.server_ms)
    }
    if (variance) {
      expect(variance.change.client).toBeLessThanOrEqual(0.15)
    }
  }
})
