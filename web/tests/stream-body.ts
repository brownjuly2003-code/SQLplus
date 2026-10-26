import type { APIResponse, Page, Response } from '@playwright/test'

type Bodies = {
  bodies: Map<string, Promise<string>>
  waiting: Map<string, (body: Promise<string>) => void>
}
type Watch = {
  chunk(value: Uint8Array): void
  done(): void
  fail(e: unknown): void
}

const ndjson = 'application/x-ndjson'

// Every API answer is `Cache-Control: no-store` (S12-WEB-01), and Chromium
// then keeps no body of a stream that came in more than one chunk:
// `response.text()` on a run fails with "No data found for resource". The
// page records the stream itself, as the app reads it: the reader the app
// takes from `response.body` reports each chunk. Nothing else touches the
// answer — the stream stays the one Chromium gave, and an answer the app
// does not read is not read here either. A clone loses the body when the app
// aborts the fetch after reading, and a clone or a pass-through stream in
// place of the body delayed the grid blocks past the scroll tests.
export async function keepStreamBodies(page: Page) {
  await page.addInitScript((ndjson) => {
    const store: Bodies = { bodies: new Map(), waiting: new Map() }
    const answers = new WeakMap<globalThis.Response, Watch>()
    const watched = new WeakMap<ReadableStream, Watch>()
    const body = Object.getOwnPropertyDescriptor(Response.prototype, 'body')!
    Object.defineProperty(Response.prototype, 'body', {
      ...body,
      get(this: globalThis.Response) {
        const stream = body.get!.call(this) as ReadableStream | null
        const watch = answers.get(this)
        if (stream !== null && watch !== undefined) watched.set(stream, watch)
        return stream
      },
    })
    const proto = ReadableStream.prototype as unknown as {
      getReader(...args: unknown[]): ReadableStreamDefaultReader<Uint8Array>
    }
    const getReader = proto.getReader
    proto.getReader = function (this: ReadableStream, ...args: unknown[]) {
      const reader = getReader.apply(this, args)
      const watch = watched.get(this)
      if (watch === undefined) return reader
      const read = reader.read.bind(reader)
      reader.read = () =>
        read().then(
          (chunk) => {
            if (chunk.done) watch.done()
            else watch.chunk(chunk.value)
            return chunk
          },
          (error: unknown) => {
            watch.fail(error)
            throw error
          },
        )
      return reader
    }
    const original = window.fetch.bind(window)
    window.fetch = async (...args: Parameters<typeof fetch>) => {
      const response = await original(...args)
      const trace = response.headers.get('x-sqlplus-trace-id')
      if (
        trace === null ||
        !response.headers.get('content-type')?.startsWith(ndjson)
      )
        return response
      const decoder = new TextDecoder()
      let text = ''
      let settle: (text: string) => void = () => {}
      let fail: (error: unknown) => void = () => {}
      const record = new Promise<string>((resolve, reject) => {
        settle = resolve
        fail = reject
      })
      // A run the app aborts rejects here; only a reader may fail on it.
      record.catch(() => {})
      answers.set(response, {
        chunk(value) {
          text += decoder.decode(value, { stream: true })
        },
        done() {
          settle(text + decoder.decode())
        },
        fail,
      })
      store.bodies.set(trace, record)
      store.waiting.get(trace)?.(record)
      store.waiting.delete(trace)
      return response
    }
    Object.defineProperty(window, '__sqlplusBodies', { value: store })
  }, ndjson)
}

// The body of a page answer: a stream from the record of keepStreamBodies,
// anything else — and every answer of page.request — directly.
export async function streamText(response: Response | APIResponse) {
  if (
    !('frame' in response) ||
    !response.headers()['content-type']?.startsWith(ndjson)
  )
    return response.text()
  const trace = response.headers()['x-sqlplus-trace-id']
  if (trace === undefined) throw new Error(`no trace id: ${response.url()}`)
  return response.frame().evaluate((trace) => {
    const store = (window as unknown as { __sqlplusBodies?: Bodies })
      .__sqlplusBodies
    if (store === undefined) throw new Error('keepStreamBodies is not set')
    return (
      store.bodies.get(trace) ??
      new Promise<string>((resolve) => store.waiting.set(trace, resolve))
    )
  }, trace)
}

// The request of an answer is over. `finished()` waits only for a request
// that finished: with `no-store` Chromium may report a stream the app has
// already read to the end as failed (ERR_ABORTED), and then it never settles.
export async function settled(response: Response) {
  const request = response.request()
  const failed = response
    .frame()
    .page()
    .waitForEvent('requestfailed', {
      predicate: (item) => item === request,
      timeout: 0,
    })
  failed.catch(() => {})
  if (request.failure() !== null) return
  await Promise.race([response.finished(), failed])
}
