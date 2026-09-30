import type { components, paths } from './generated'

export type User = components['schemas']['UserSelf']
export type ReportCard = components['schemas']['ReportCard']
export type ReportView = components['schemas']['ReportView']
type Envelope = components['schemas']['ErrorEnvelope']
type LoginBody =
  paths['/api/v1/auth/login']['post']['requestBody']['content']['application/json']
type ResetBody =
  paths['/api/v1/auth/password/reset']['post']['requestBody']['content']['application/json']

export class ApiError extends Error {
  constructor(
    public status: number,
    public envelope: Envelope,
  ) {
    super(envelope.error_class)
  }
}

let csrfToken: string | null = null
let csrfRequest: Promise<string> | null = null
let unauthenticated: (() => void) | undefined

export function onUnauthenticated(handler: () => void) {
  unauthenticated = handler
}

export function clearSession() {
  csrfToken = null
  csrfRequest = null
}

async function csrf(): Promise<string> {
  if (csrfToken) return csrfToken
  csrfRequest ??= request<components['schemas']['CsrfToken']>('/auth/csrf')
    .then((value) => {
      csrfToken = value.csrf_token
      return value.csrf_token
    })
    .finally(() => {
      csrfRequest = null
    })
  return csrfRequest
}

async function request<T>(
  path: string,
  options: {
    method?: 'GET' | 'POST'
    body?: unknown
    public?: boolean
    signal?: AbortSignal
  } = {},
): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' })
  if (options.body !== undefined)
    headers.set('Content-Type', 'application/json')
  if (options.method === 'POST' && !options.public)
    headers.set('X-CSRF-Token', await csrf())
  const response = await fetch(`/api/v1${path}`, {
    method: options.method ?? 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
    headers,
    signal: options.signal,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  })
  if (!response.ok) {
    const value: unknown = await response.json().catch(() => null)
    const envelope: Envelope =
      value &&
      typeof value === 'object' &&
      'error_class' in value &&
      'details' in value &&
      'trace_id' in value
        ? (value as Envelope)
        : {
            error_class: 'service_unavailable',
            message: '',
            details: {},
            trace_id: response.headers.get('X-SQLplus-Trace-Id') ?? '',
          }
    if (response.status === 401 && !options.public) {
      clearSession()
      unauthenticated?.()
    }
    if (response.status === 403 && envelope.error_class === 'csrf')
      csrfToken = null
    throw new ApiError(response.status, envelope)
  }
  return response.status === 204
    ? (undefined as T)
    : ((await response.json()) as T)
}

export const api = {
  me: (signal?: AbortSignal) =>
    request<User>('/auth/me', { public: true, signal }),
  async login(body: LoginBody) {
    const session = await request<components['schemas']['AuthSession']>(
      '/auth/login',
      { method: 'POST', body, public: true },
    )
    csrfToken = session.csrf_token
    return session
  },
  logout: (all: boolean) =>
    request<void>(all ? '/auth/logout-all' : '/auth/logout', {
      method: 'POST',
    }),
  reset: (body: ResetBody) =>
    request<void>('/auth/password/reset', {
      method: 'POST',
      body,
      public: true,
    }),
  reports: (search: string, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: '20' })
    if (search) query.set('search', search)
    return request<components['schemas']['ReportPage']>(`/reports?${query}`, {
      signal,
    })
  },
  report: (slug: string, signal?: AbortSignal) =>
    request<ReportView>(`/reports/${encodeURIComponent(slug)}`, { signal }),
}
