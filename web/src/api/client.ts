import type { components, paths } from './generated'
import type {
  DrillBody,
  Parameter,
  Revision,
  RunBody,
  Scalar,
} from './report-types'

export type User = components['schemas']['UserSelf']
export type AdminUser = components['schemas']['AdminUser']
export type AdminExtension = components['schemas']['ExtensionAdmin']
export type ExtensionFilters = { enabled?: boolean; cursor?: string }
export type CreateExtensionBody =
  paths['/api/v1/admin/extensions']['post']['requestBody']['content']['application/json']
export type PatchExtensionBody =
  paths['/api/v1/admin/extensions/{extension_id}']['patch']['requestBody']['content']['application/json']
export type AdminUserPage = components['schemas']['AdminUserPage']
export type CreateUserBody =
  paths['/api/v1/admin/users']['post']['requestBody']['content']['application/json']
export type PatchUserBody =
  paths['/api/v1/admin/users/{user_id}']['patch']['requestBody']['content']['application/json']
export type ResetLink = components['schemas']['ResetLink']
export type UserFilters = {
  role?: User['role']
  is_active?: boolean
  search?: string
  cursor?: string
}
// S2c responses use untyped OpenAPI bodies; these are the documented safe DTOs.
export type ConnectionFilters = {
  is_active?: boolean
  search?: string
  cursor?: string
  connection_id?: string
}
export type GrantAudit = {
  checked_at: string
  server_version: string
  current_user: string
  superuser: boolean
  createdb: boolean
  can_temp: boolean
  write_capability_warning: boolean
  schemas: { name: string; privileges: string[] }[]
  tables: { name: string; privileges: string[] }[]
  functions: { name: string; privileges: string[] }[]
}
export type ConnectionFields = {
  name: string
  host: string
  port: number
  dbname: string
  username: string
  sslmode:
    | 'disable'
    | 'allow'
    | 'prefer'
    | 'require'
    | 'verify-ca'
    | 'verify-full'
  default_budget: Record<string, number>
  max_concurrency: number
  is_active: boolean
}
export type ConnectionWrite = ConnectionFields & {
  secret_provider: 'local_aead' | 'env'
  secret: { password: string } | { env_var: string }
}
export type AdminConnection = ConnectionFields & {
  connection_id: string
  secret_provider: ConnectionWrite['secret_provider']
  secret_configured: boolean
  grant_audit: Partial<GrantAudit>
}
export type ConnectionAclEntry = {
  role: User['role'] | null
  user_id: string | null
  can_use: boolean
}
export type ConnectionAcl = {
  connection_id: string
  entries: ConnectionAclEntry[]
}
export type AdminRun = components['schemas']['AdminRun']
export type AdminRunPage = components['schemas']['AdminRunPage']
export type PurgeRequest =
  paths['/api/v1/admin/retention/purge']['post']['requestBody']['content']['application/json']
export type PurgeResult = components['schemas']['PurgeResult']
// GET /runs/{trace_id} is untyped in OpenAPI; its body is AdminRun without names.
export type RunStatusBody = Omit<
  AdminRun,
  'user_login' | 'report_id' | 'report_slug' | 'connection_name'
>
export type RunFilters = {
  user_id?: string
  report_id?: string
  connection_id?: string
  status?: AdminRun['status']
  error_class?: NonNullable<AdminRun['error_class']>
  completeness?: NonNullable<AdminRun['completeness']>
  trace_id?: string
  started_from?: string
  started_to?: string
  cursor?: string
}
export type ReportCard = components['schemas']['ReportCard']
export type ReportView = Omit<
  components['schemas']['ReportView'],
  'revision'
> & {
  revision:
    | (Revision & {
        param_contract_hash: string
        export_allowed: boolean
        export_budget: { byte_cap?: number }
      })
    | null
}
export type ReportPage = components['schemas']['ReportPage']
export type ReportFilters = {
  folder?: string
  status?: ReportCard['status']
  search?: string
  cursor?: string
  limit?: number
}
type Envelope = components['schemas']['ErrorEnvelope']
type LoginBody =
  paths['/api/v1/auth/login']['post']['requestBody']['content']['application/json']
type ResetBody =
  paths['/api/v1/auth/password/reset']['post']['requestBody']['content']['application/json']
export type PutDraftBody =
  paths['/api/v1/reports/{slug}/draft']['put']['requestBody']['content']['application/json']
// The response is untyped in OpenAPI; the editor uses its generated writable projection.
export type EditorDraft = Omit<PutDraftBody, 'parameters'> & {
  parameters: Parameter[]
  schema_fingerprint: string | null
  last_preview_at: string | null
}
export type CreateReportBody = Pick<
  ReportCard,
  'slug' | 'title' | 'description' | 'folder'
> & {
  connection_id: paths['/api/v1/admin/connections/{connection_id}']['get']['parameters']['path']['connection_id']
}

// These endpoints expose unknown bodies in generated OpenAPI. Keep their
// documented projection alongside the generated draft/report field types.
export type SealedRevision = Pick<Revision, 'revision_id' | 'revision_no'> & {
  source_draft_version: PutDraftBody['version']
}
export type PublicationAction = 'seal' | 'publish' | 'retire'
export type PublicationBody =
  | { version: PutDraftBody['version']; note: string | null }
  | { revision_id: ReportCard['published_revision_id']; note: string | null }
export type PublicationEvent = {
  event_id: string
  action: 'publish' | 'retire'
  actor_id: User['user_id']
  at: string
  note: string | null
}
type RevisionSeal = {
  sql_hash: string
  param_contract_hash: string
  schema_fingerprint: string
  sealed_by: User['user_id']
  sealed_at: string
  note: string | null
}
export type HistoryItem = {
  revision: Pick<Revision, 'revision_id' | 'revision_no'> & RevisionSeal
  publication_events: PublicationEvent[]
}
export type HistoryPage = {
  items: HistoryItem[]
  next_cursor: string | null
}
// The history screen prints a revision as text, so the collections stay
// untyped records: no field of them is trusted to have a shape.
export type RevisionDetail = SealedRevision &
  RevisionSeal & {
    sql_text: PutDraftBody['sql_text']
    visualization: unknown
    chart_config: unknown
    sort_contract: unknown
    budget: unknown
    export_budget: unknown
    export_allowed: unknown
    parameters: Record<string, unknown>[]
    columns: Record<string, unknown>[]
    links: Record<string, unknown>[]
  }
export type RevisionChange = {
  op: 'add' | 'remove' | 'replace'
  path: string
  before: unknown
  after: unknown
}
export type RevisionDiff = {
  from_revision_id: Revision['revision_id']
  to_revision_id: Revision['revision_id']
  sql_unified_diff: string
  changes: Record<
    'parameters' | 'columns' | 'links' | 'settings',
    RevisionChange[]
  >
}
export type RollbackBody = {
  version: PutDraftBody['version']
  revision_id: Revision['revision_id']
}

// ACL endpoints also expose unknown bodies in OpenAPI; reuse generated fields.
export type ReportAclEntry = ReportCard['capabilities'] & {
  role: User['role'] | null
  user_id: User['user_id'] | null
}
export type ReportAcl = {
  report_id: ReportCard['report_id']
  entries: ReportAclEntry[]
}
export type AclPrincipalChoice = Pick<
  User,
  'user_id' | 'login' | 'display_name' | 'role'
>
export type AclPrincipalPage = {
  items: AclPrincipalChoice[]
  next_cursor: string | null
}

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

async function requestResponse(
  path: string,
  options: {
    method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
    body?: unknown
    public?: boolean
    signal?: AbortSignal
    accept?: string
    idempotencyKey?: string
  } = {},
): Promise<Response> {
  const headers = new Headers({ Accept: options.accept ?? 'application/json' })
  if (options.idempotencyKey)
    headers.set('Idempotency-Key', options.idempotencyKey)
  if (options.body !== undefined)
    headers.set('Content-Type', 'application/json')
  if (
    options.method !== undefined &&
    options.method !== 'GET' &&
    !options.public
  )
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
  return response
}

async function request<T>(
  path: string,
  options: Parameters<typeof requestResponse>[1] = {},
): Promise<T> {
  const response = await requestResponse(path, options)
  return response.status === 204
    ? (undefined as T)
    : ((await response.json()) as T)
}

export const api = {
  adminExtensions: (filters: ExtensionFilters, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: '20' })
    for (const [key, value] of Object.entries(filters))
      if (value !== undefined) query.set(key, String(value))
    return request<components['schemas']['ExtensionAdminPage']>(
      `/admin/extensions?${query}`,
      { signal },
    )
  },
  adminExtension: (id: string, signal?: AbortSignal) =>
    request<AdminExtension>(`/admin/extensions/${encodeURIComponent(id)}`, {
      signal,
    }),
  createExtension: (body: CreateExtensionBody) =>
    request<AdminExtension>('/admin/extensions', { method: 'POST', body }),
  patchExtension: (id: string, body: PatchExtensionBody) =>
    request<AdminExtension>(`/admin/extensions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body,
    }),
  deleteExtension: (id: string) =>
    request<void>(`/admin/extensions/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  enabledExtensions: (signal?: AbortSignal) =>
    request<components['schemas']['EnabledExtensionPage']>(
      '/extensions?kind=nl&limit=100',
      { signal },
    ),
  purgeRetention: (body: PurgeRequest) =>
    request<PurgeResult>('/admin/retention/purge', { method: 'POST', body }),
  adminConnections: (filters: ConnectionFilters, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: '20' })
    for (const key of ['is_active', 'search', 'cursor'] as const)
      if (filters[key] !== undefined) query.set(key, String(filters[key]))
    return request<{ items: AdminConnection[]; next_cursor: string | null }>(
      `/admin/connections?${query}`,
      { signal },
    )
  },
  adminConnection: (id: string, signal?: AbortSignal) =>
    request<AdminConnection>(`/admin/connections/${encodeURIComponent(id)}`, {
      signal,
    }),
  createConnection: (body: ConnectionWrite) =>
    request<AdminConnection>('/admin/connections', { method: 'POST', body }),
  patchConnection: (id: string, body: Partial<ConnectionWrite>) =>
    request<AdminConnection>(`/admin/connections/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body,
    }),
  testConnection: (id: string) =>
    request<{ ok: true; latency_ms: number; server_version: string }>(
      `/admin/connections/${encodeURIComponent(id)}/test`,
      { method: 'POST' },
    ),
  auditConnection: (id: string) =>
    request<GrantAudit>(
      `/admin/connections/${encodeURIComponent(id)}/grant-audit`,
      { method: 'POST' },
    ),
  connectionAcl: (id: string, signal?: AbortSignal) =>
    request<ConnectionAcl>(`/admin/connections/${encodeURIComponent(id)}/acl`, {
      signal,
    }),
  putConnectionAcl: (id: string, entries: ConnectionAclEntry[]) =>
    request<ConnectionAcl>(`/admin/connections/${encodeURIComponent(id)}/acl`, {
      method: 'PUT',
      body: { entries },
    }),
  adminRuns: (filters: RunFilters, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: '50' })
    for (const [key, value] of Object.entries(filters))
      if (value !== undefined) query.set(key, value)
    return request<AdminRunPage>(`/admin/runs?${query}`, { signal })
  },
  adminRun: (traceId: string, signal?: AbortSignal) =>
    request<RunStatusBody>(`/runs/${encodeURIComponent(traceId)}`, { signal }),
  users: (filters: UserFilters, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: '20' })
    for (const [key, value] of Object.entries(filters))
      if (value !== undefined) query.set(key, String(value))
    return request<AdminUserPage>(`/admin/users?${query}`, { signal })
  },
  createUser: (body: CreateUserBody) =>
    request<AdminUser>('/admin/users', { method: 'POST', body }),
  patchUser: (id: string, body: PatchUserBody) =>
    request<AdminUser>(`/admin/users/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body,
    }),
  resetLink: (id: string) =>
    request<ResetLink>(`/admin/users/${encodeURIComponent(id)}/reset-link`, {
      method: 'POST',
      body: {},
    }),
  reportAcl: (slug: string, signal?: AbortSignal) =>
    request<ReportAcl>(`/reports/${encodeURIComponent(slug)}/acl`, { signal }),
  saveReportAcl: (
    slug: string,
    entries: ReportAclEntry[],
    expected: ReportAclEntry[],
  ) =>
    request<ReportAcl>(`/reports/${encodeURIComponent(slug)}/acl`, {
      method: 'PUT',
      body: { entries, expected_entries: expected },
    }),
  aclPrincipals: (
    slug: string,
    search: string,
    cursor?: string,
    signal?: AbortSignal,
    limit = 100,
  ) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (search) query.set('search', search)
    if (cursor) query.set('cursor', cursor)
    return request<AclPrincipalPage>(
      `/reports/${encodeURIComponent(slug)}/acl/principals?${query}`,
      { signal },
    )
  },
  history: (slug: string, cursor?: string, signal?: AbortSignal, limit = 100) =>
    request<HistoryPage>(
      `/reports/${encodeURIComponent(slug)}/history?limit=${limit}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`,
      { signal },
    ),
  revision: (slug: string, id: string, signal?: AbortSignal) =>
    request<RevisionDetail>(
      `/reports/${encodeURIComponent(slug)}/revisions/${encodeURIComponent(id)}`,
      { signal },
    ),
  revisionDiff: (
    slug: string,
    id: string,
    against?: string,
    signal?: AbortSignal,
  ) =>
    request<RevisionDiff>(
      `/reports/${encodeURIComponent(slug)}/revisions/${encodeURIComponent(id)}/diff${against ? `?against_revision_id=${encodeURIComponent(against)}` : ''}`,
      { signal },
    ),
  rollback: (slug: string, body: RollbackBody) =>
    request<EditorDraft>(`/reports/${encodeURIComponent(slug)}/rollback`, {
      method: 'POST',
      body,
    }),
  async publication(
    slug: string,
    action: PublicationAction,
    body: PublicationBody,
    key: string,
  ) {
    const path = `/reports/${encodeURIComponent(slug)}/${action}`
    const options = { method: 'POST' as const, body, idempotencyKey: key }
    let response: Response
    try {
      response = await requestResponse(path, options)
    } catch (error) {
      // Only transport failure before a response may replay automatically.
      if (!(error instanceof TypeError)) throw error
      response = await requestResponse(path, options)
    }
    return response.json() as Promise<
      | SealedRevision
      | {
          revision_id: string
          published_revision_id: ReportCard['published_revision_id']
        }
    >
  },
  async connectionChoices(signal?: AbortSignal) {
    const items: { connection_id: string; name: string }[] = []
    let cursor: string | null = null
    do {
      const query = new URLSearchParams({ limit: '100' })
      if (cursor) query.set('cursor', cursor)
      const page = await request<Record<string, unknown>>(
        `/connections?${query}`,
        { signal },
      )
      if (!Array.isArray(page.items))
        throw new Error('Invalid connection choices')
      for (const item of page.items) {
        if (
          typeof item.connection_id !== 'string' ||
          typeof item.name !== 'string'
        )
          throw new Error('Invalid connection choice')
        items.push({ connection_id: item.connection_id, name: item.name })
      }
      cursor = typeof page.next_cursor === 'string' ? page.next_cursor : null
    } while (cursor)
    return items
  },
  createReport: (body: CreateReportBody) =>
    request<EditorDraft & Pick<ReportCard, 'slug'>>('/reports', {
      method: 'POST',
      body,
    }),
  draft: (slug: string, signal?: AbortSignal) =>
    request<EditorDraft>(`/reports/${encodeURIComponent(slug)}/draft`, {
      signal,
    }),
  saveDraft: (slug: string, body: PutDraftBody) =>
    request<EditorDraft>(`/reports/${encodeURIComponent(slug)}/draft`, {
      method: 'PUT',
      body,
    }),
  preview: (
    slug: string,
    body: { version: number; parameters: Record<string, Scalar> },
    signal: AbortSignal,
  ) =>
    requestResponse(`/reports/${encodeURIComponent(slug)}/preview`, {
      method: 'POST',
      body,
      signal,
      accept: 'application/x-ndjson',
    }),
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
  reports: (filters: string | ReportFilters, signal?: AbortSignal) => {
    const values: ReportFilters =
      typeof filters === 'string' ? { search: filters } : filters
    const query = new URLSearchParams({ limit: String(values.limit ?? 20) })
    for (const key of ['folder', 'status', 'search', 'cursor'] as const) {
      const value = values[key]
      if (value !== undefined && (value !== '' || key === 'folder'))
        query.set(key, value)
    }
    return request<ReportPage>(`/reports?${query}`, {
      signal,
    })
  },
  report: (slug: string, signal?: AbortSignal) =>
    request<ReportView>(`/reports/${encodeURIComponent(slug)}`, { signal }),
  run: (slug: string, body: RunBody, signal: AbortSignal) =>
    requestResponse(`/reports/${encodeURIComponent(slug)}/run`, {
      method: 'POST',
      body,
      signal,
      accept: 'application/x-ndjson',
    }),
  export: (
    slug: string,
    body: Pick<RunBody, 'parameters' | 'sort'> & { bom: boolean },
    signal: AbortSignal,
  ) =>
    requestResponse(`/reports/${encodeURIComponent(slug)}/export`, {
      method: 'POST',
      body,
      signal,
      accept: 'text/csv',
    }),
  runStatus: (traceId: string, signal: AbortSignal) =>
    request<unknown>(`/runs/${encodeURIComponent(traceId)}`, { signal }),
  drill: (slug: string, body: DrillBody, signal: AbortSignal) =>
    requestResponse(`/reports/${encodeURIComponent(slug)}/drill`, {
      method: 'POST',
      body,
      signal,
      accept: 'application/x-ndjson',
    }),
}
