import type { IDatasource } from 'ag-grid-community'
import { api, ApiError } from '@/api/client'
import type { Column, ColumnFormat, RowLink } from '@/api/report-types'
import { takeDrillBlock } from './drill-block'
import { slugPattern, type ReportSearch } from './report-state'

export type DataRow = {
  index: number
  values: unknown[]
  truncated_cells: number[]
  links: RowLink[]
}
export type RunResult = {
  traceId: string
  rows: DataRow[]
  completeness: 'complete' | 'complete_empty' | 'truncated'
  reasons: string[]
  duration: number
  terminal: boolean
  columns: StreamColumn[]
  warnings: string[]
}
export type StreamColumn = Pick<
  Column,
  'name' | 'label' | 'pg_type' | 'format'
> & { masked: boolean }
export type GridResult = RunResult & {
  start: number
  end: number
  loadedCount: number
}
const reasonOrder = ['page_size', 'row_cap', 'byte_cap', 'cell_cap']

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}
function integer(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}
function connectionError(traceId = '') {
  return new ApiError(502, {
    error_class: 'connection',
    message: '',
    details: { message_key: 'run.connection' },
    trace_id: traceId,
  })
}
function rowLink(value: unknown, names: Set<string>): value is RowLink {
  return (
    object(value) &&
    Object.keys(value).length === 5 &&
    typeof value.revision_link_id === 'string' &&
    /^[1-9][0-9]{0,18}$/.test(value.revision_link_id) &&
    typeof value.trigger_column === 'string' &&
    names.has(value.trigger_column) &&
    typeof value.label === 'string' &&
    typeof value.target_slug === 'string' &&
    slugPattern.test(value.target_slug) &&
    object(value.params)
  )
}
function sameColumns(stream: StreamColumn[], columns: Column[]) {
  return (
    stream.length === columns.length &&
    stream.every(
      (column, index) =>
        column.name === columns[index]!.name &&
        column.pg_type === columns[index]!.pg_type,
    )
  )
}

// Without `columns` the header is taken as it comes: a preview names its own
// columns and adds warnings, a drill answers with the columns of the target.
export async function readRun(
  response: Response,
  offset: number,
  size: number,
  columns?: Column[],
  preview = !columns,
): Promise<RunResult> {
  if (
    !response.body ||
    !response.headers.get('content-type')?.startsWith('application/x-ndjson')
  )
    throw connectionError()
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  const rows: DataRow[] = []
  let traceId = ''
  let buffer = ''
  let header = false
  let streamColumns: StreamColumn[] = []
  let names = new Set<string>()
  let warnings: string[] = []
  let effectiveSize = size
  let result: RunResult | ApiError | undefined
  function record(value: unknown) {
    if (!object(value) || result) throw connectionError(traceId)
    if (!header) {
      if (
        value.type !== 'header' ||
        typeof value.trace_id !== 'string' ||
        !/^[0-9a-f-]{36}$/i.test(value.trace_id) ||
        !object(value.page) ||
        value.page.offset !== offset ||
        !integer(value.page.size) ||
        value.page.size === 0 ||
        value.page.size > size ||
        !Array.isArray(value.columns) ||
        (columns && value.columns.length !== columns.length) ||
        !value.columns.every(
          (column, index) =>
            object(column) &&
            typeof column.name === 'string' &&
            typeof column.pg_type === 'string' &&
            (!columns ||
              (column.name === columns[index]!.name &&
                column.pg_type === columns[index]!.pg_type)) &&
            typeof column.wire_type === 'string' &&
            typeof column.masked === 'boolean',
        ) ||
        (preview &&
          (!Array.isArray(value.warnings) ||
            !value.warnings.every((warning) => typeof warning === 'string')))
      )
        throw connectionError(traceId)
      traceId = value.trace_id
      streamColumns = value.columns.map((column) => ({
        name: column.name,
        pg_type: column.pg_type,
        label: typeof column.label === 'string' ? column.label : column.name,
        format: (column.format ?? null) as ColumnFormat | null,
        masked: column.masked,
      }))
      names = new Set(streamColumns.map((column) => column.name))
      warnings = preview ? (value.warnings as string[]) : []
      effectiveSize = value.page.size
      header = true
      return
    }
    if (value.type === 'row') {
      if (
        rows.length >= effectiveSize ||
        value.index !== offset + rows.length ||
        !Array.isArray(value.values) ||
        value.values.length !== streamColumns.length ||
        !Array.isArray(value.links) ||
        !value.links.every((item) => rowLink(item, names)) ||
        !Array.isArray(value.truncated_cells) ||
        !value.truncated_cells.every(
          (index, position, list) =>
            integer(index) &&
            index < streamColumns.length &&
            (position === 0 || index > list[position - 1]),
        )
      )
        throw connectionError(traceId)
      rows.push({
        index: value.index as number,
        values: value.values.map((cell, index) =>
          streamColumns[index]!.masked ? '***' : cell,
        ),
        truncated_cells: value.truncated_cells,
        links: value.links,
      })
      return
    }
    if (
      value.type !== 'trailer' ||
      !object(value.stats) ||
      value.stats.row_count !== rows.length ||
      !integer(value.stats.duration_ms) ||
      !integer(value.stats.byte_count) ||
      !Array.isArray(value.truncation_reasons)
    )
      throw connectionError(traceId)
    if (
      object(value.error) &&
      typeof value.error.error_class === 'string' &&
      typeof value.error.message_key === 'string'
    ) {
      const status =
        value.error.error_class === 'denied'
          ? 403
          : value.error.error_class === 'invalid_parameter'
            ? 400
            : 502
      result = new ApiError(status, {
        error_class: value.error.error_class,
        message: '',
        details: { message_key: value.error.message_key },
        trace_id: traceId,
      })
      return
    }
    const completeness = value.completeness
    const reasons = value.truncation_reasons
    if (
      value.error !== null ||
      !['complete', 'complete_empty', 'truncated'].includes(
        String(completeness),
      ) ||
      !reasons.every(
        (reason) => typeof reason === 'string' && reasonOrder.includes(reason),
      ) ||
      new Set(reasons).size !== reasons.length ||
      (completeness === 'complete_empty' && rows.length !== 0) ||
      (completeness !== 'truncated' && reasons.length !== 0) ||
      (completeness === 'truncated' &&
        (rows.length === 0 || reasons.length === 0))
    )
      throw connectionError(traceId)
    result = {
      traceId,
      rows,
      completeness: completeness as RunResult['completeness'],
      reasons,
      duration: value.stats.duration_ms,
      terminal:
        completeness !== 'truncated' ||
        reasons.includes('row_cap') ||
        (!reasons.includes('page_size') && !reasons.includes('byte_cap')),
      columns: streamColumns,
      warnings,
    }
  }
  try {
    while (true) {
      const chunk = await reader.read()
      buffer += decoder.decode(chunk.value, { stream: !chunk.done })
      let newline: number
      while ((newline = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, newline)
        if (!line || line.length > 2 * 1024 * 1024)
          throw connectionError(traceId)
        record(JSON.parse(line))
        buffer = buffer.slice(newline + 1)
      }
      if (buffer.length > 2 * 1024 * 1024) throw connectionError(traceId)
      if (chunk.done) break
    }
    if (buffer || !result) throw connectionError(traceId)
    if (result instanceof ApiError) throw result
    return result
  } catch (error) {
    if (
      error instanceof ApiError ||
      (error instanceof DOMException && error.name === 'AbortError')
    )
      throw error
    throw connectionError(traceId)
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export function reportDatasource(options: {
  slug: string
  search: ReportSearch
  columns: Column[]
  rowCap: number
  baseOffset: number
  onResult: (value: GridResult) => void
  onError: (error: unknown) => void
}): IDatasource {
  const controllers = new Map<AbortController, () => void>()
  const loadedRows = new Set<number>()
  let destroyed = false
  let terminalEnd: number | undefined
  let opened = false
  return {
    getRows(params) {
      if (destroyed) {
        params.failCallback()
        return
      }
      const start = options.baseOffset + params.startRow
      const end = Math.min(
        options.baseOffset + params.endRow,
        options.rowCap,
        terminalEnd ?? Infinity,
      )
      // The answer to the drill that opened this grid is its first page: the
      // target is not run again for the rows it has just returned.
      let kept = opened
        ? undefined
        : takeDrillBlock(options.slug, options.search.params ?? {})
      opened = true
      if (
        kept &&
        (start !== 0 ||
          options.search.sort !== undefined ||
          kept.rows.length > end ||
          !sameColumns(kept.columns, options.columns))
      )
        kept = undefined
      if (start >= end) {
        params.successCallback([], end - options.baseOffset)
        return
      }
      const controller = new AbortController()
      controllers.set(controller, params.failCallback)
      void (async () => {
        const rows: DataRow[] = []
        const reasons = new Set<string>()
        let next = start
        let last: RunResult | undefined
        try {
          while (next < end) {
            const size = end - next
            const page =
              kept ??
              (await readRun(
                await api.run(
                  options.slug,
                  {
                    parameters: options.search.params ?? {},
                    ...(options.search.sort !== undefined
                      ? { sort: options.search.sort }
                      : {}),
                    offset: next,
                    page_size: size,
                  },
                  controller.signal,
                ),
                next,
                size,
                options.columns,
              ))
            kept = undefined
            if (destroyed || controller.signal.aborted) return
            rows.push(...page.rows)
            for (const reason of page.reasons) reasons.add(reason)
            next += page.rows.length
            last = page
            if (page.terminal) {
              terminalEnd = next
              break
            }
          }
          if (destroyed || controller.signal.aborted || !last) return
          controllers.delete(controller)
          for (const row of rows) loadedRows.add(row.index)
          options.onResult({
            ...last,
            rows,
            reasons: reasonOrder.filter((reason) => reasons.has(reason)),
            start,
            end: next,
            loadedCount: loadedRows.size,
          })
          params.successCallback(
            rows,
            terminalEnd === undefined
              ? undefined
              : terminalEnd - options.baseOffset,
          )
        } catch (error) {
          if (destroyed || controller.signal.aborted) return
          controllers.delete(controller)
          params.failCallback()
          options.onError(error)
        } finally {
          controllers.delete(controller)
        }
      })()
    },
    destroy() {
      destroyed = true
      for (const [controller, fail] of controllers) {
        controller.abort()
        fail()
      }
      controllers.clear()
    },
  }
}
