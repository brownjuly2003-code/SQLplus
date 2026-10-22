import { api, ApiError } from '@/api/client'
import type { RunBody } from '@/api/report-types'
import { FormError } from './messages'

export type ExportFile = {
  blob: Blob
  completeness: 'complete' | 'complete_empty' | 'truncated'
  rows: number
}

function invalid(): never {
  throw new FormError('export.invalid_file')
}

function pause(signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted()
    const abort = () => {
      clearTimeout(timer)
      reject(signal.reason)
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, 300)
    signal.addEventListener('abort', abort, { once: true })
  })
}

/** Keep the bytes private until EOF and the run agree on the exported file. */
export async function exportReport(
  slug: string,
  revisionId: string,
  body: Pick<RunBody, 'parameters' | 'sort'> & { bom: boolean },
  byteCap: number | undefined,
  cancelled: AbortSignal,
  verifying: () => void,
): Promise<ExportFile> {
  // The server's default overall export budget is 120 s; leave 30 s for
  // terminal persistence, with a bound even if a status request never replies.
  const deadline = AbortSignal.timeout(150_000)
  const signal = AbortSignal.any([cancelled, deadline])
  try {
    const response = await api.export(slug, body, signal)
    const reader = response.body?.getReader()
    if (!reader) invalid()
    const trace = response.headers.get('X-SQLplus-Trace-Id') ?? ''
    const chunks: BlobPart[] = []
    let bytes = 0
    let ended = false
    try {
      if (
        !/^text\/csv(?:;|$)/i.test(
          response.headers.get('Content-Type') ?? '',
        ) ||
        !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(trace)
      )
        invalid()
      const limit = Math.min(byteCap ?? 64 * 1024 * 1024, 64 * 1024 * 1024)
      while (true) {
        signal.throwIfAborted()
        const chunk = await reader.read()
        if (chunk.done) {
          ended = true
          break
        }
        bytes += chunk.value.byteLength
        if (bytes > limit) invalid()
        chunks.push(chunk.value)
      }
    } finally {
      if (!ended) await reader.cancel().catch(() => undefined)
      reader.releaseLock()
    }
    signal.throwIfAborted()
    verifying()
    while (true) {
      const value = await api.runStatus(trace, signal)
      signal.throwIfAborted()
      if (!value || typeof value !== 'object' || Array.isArray(value)) invalid()
      const status = value as Record<string, unknown>
      if (status.trace_id !== trace || status.kind !== 'export') invalid()
      if (status.revision_id !== revisionId)
        throw new FormError('export.revision_changed')
      if (status.status === 'running') {
        await pause(signal)
        continue
      }
      if (['failed', 'cancelled', 'aborted'].includes(String(status.status))) {
        throw new ApiError(502, {
          error_class:
            typeof status.error_class === 'string'
              ? status.error_class
              : 'connection',
          message: '',
          details: {},
          trace_id: trace,
        })
      }
      if (
        status.status !== 'succeeded' ||
        status.error_class !== null ||
        status.byte_count !== bytes ||
        bytes === 0 ||
        typeof status.row_count !== 'number' ||
        !Number.isSafeInteger(status.row_count) ||
        status.row_count < 0 ||
        !['complete', 'complete_empty', 'truncated'].includes(
          String(status.completeness),
        ) ||
        (status.completeness === 'complete_empty' && status.row_count !== 0)
      )
        invalid()
      return {
        blob: new Blob(chunks, { type: 'text/csv;charset=utf-8' }),
        completeness: status.completeness as ExportFile['completeness'],
        rows: status.row_count,
      }
    }
  } catch (error) {
    if (deadline.aborted && !cancelled.aborted)
      throw new ApiError(504, {
        error_class: 'timeout',
        message: '',
        details: {},
        trace_id: '',
      })
    throw error
  }
}
