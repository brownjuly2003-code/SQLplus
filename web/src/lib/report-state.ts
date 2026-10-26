import {
  defaultParseSearch,
  defaultStringifySearch,
} from '@tanstack/react-router'
import type { Parameter, Revision, Scalar, Sort } from '@/api/report-types'
import { InvalidSearch } from './navigation'

export type PathFrame = {
  slug: string
  params: Record<string, Scalar>
  sort: Sort[]
  offset: number
}
export type ReportSearch = {
  params?: Record<string, Scalar>
  sort?: Sort[]
  offset?: number
  path?: PathFrame[]
}
const limit = 64 * 1024
/** The frames a path may hold: no drill goes deeper. */
export const maxDepth = 5
export const slugPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`
  if (value !== null && typeof value === 'object')
    return `{${Object.entries(value)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`)
      .join(',')}}`
  return JSON.stringify(value)
}

export function encodeState(value: unknown): string {
  const bytes = new TextEncoder().encode(canonical(value))
  if (bytes.length > limit) throw new InvalidSearch()
  let binary = ''
  for (const byte of bytes) binary += String.fromCharCode(byte)
  return btoa(binary)
    .replaceAll('+', '-')
    .replaceAll('/', '_')
    .replace(/=+$/, '')
}

function decodeState(value: unknown): unknown {
  if (typeof value !== 'string') return value
  if (
    value.length > Math.ceil((limit * 4) / 3) ||
    !/^[A-Za-z0-9_-]+$/.test(value)
  )
    throw new InvalidSearch()
  try {
    const binary = atob(value.replaceAll('-', '+').replaceAll('_', '/'))
    if (binary.length > limit) throw new InvalidSearch()
    const result: unknown = JSON.parse(
      new TextDecoder('utf-8', { fatal: true }).decode(
        Uint8Array.from(binary, (char) => char.charCodeAt(0)),
      ),
    )
    if (encodeState(result) !== value) throw new InvalidSearch()
    return result
  } catch {
    throw new InvalidSearch()
  }
}

// Ids are decimal strings beyond the safe integer range: the default codec
// would turn them into numbers, so they are read and written as they are.
const idKeys = [
  'connection_id',
  'revision_id',
  'against_revision_id',
  'user_id',
  'report_id',
]
// A report state has one spelling: its keys are written in this order however
// the object was built, so Back and the breadcrumb of a frame share one URL.
const stateKeys = ['params', 'sort', 'offset', 'path']

export function parseSearch(value: string) {
  const parsed = defaultParseSearch(value) as Record<string, unknown>
  const query = new URLSearchParams(value)
  for (const key of ['params', 'sort', 'path', ...idKeys]) {
    if (query.has(key)) {
      const values = query.getAll(key)
      parsed[key] = values.length === 1 ? values[0] : values
    }
  }
  if (query.has('offset')) {
    const offset = query.getAll('offset')
    parsed.offset =
      offset.length === 1 && /^(0|[1-9][0-9]*)$/.test(offset[0]!)
        ? Number(offset[0])
        : offset
  }
  return parsed
}

export function stringifySearch(value: Record<string, unknown>) {
  // A state read from the URL is still its text, and a repeated key the list
  // of its texts: the router writes every location it parsed back through this
  // codec, and that text is the href a 401 hands to the login screen. Only a
  // built state is encoded; a list goes back as it came, after the rest.
  const lists = ['params', 'sort', 'path'].filter((key) => {
    const item = value[key]
    return (
      Array.isArray(item) &&
      item.length > 1 &&
      item.every((text) => typeof text === 'string')
    )
  })
  let search = defaultStringifySearch(
    Object.fromEntries(
      Object.entries(value)
        .filter(([key]) => !idKeys.includes(key) && !lists.includes(key))
        .sort(([a], [b]) => stateKeys.indexOf(a) - stateKeys.indexOf(b))
        .map(([key, item]) => [
          key,
          ['params', 'sort', 'path'].includes(key) &&
          item !== undefined &&
          typeof item !== 'string'
            ? encodeState(item)
            : item,
        ]),
    ),
  )
  for (const key of [...lists, ...idKeys]) {
    const id = value[key]
    if (id === undefined) continue
    // A repeated key is read from the URL as a list and written back as it
    // came: the router asks for the text of every location before the route
    // refuses the search, so this codec must not fail on what it has parsed.
    const ids: unknown[] = Array.isArray(id) ? id : [id]
    for (const item of ids) {
      if (typeof item !== 'string') throw new InvalidSearch()
      search += `${search ? '&' : '?'}${key}=${encodeURIComponent(item)}`
    }
  }
  return search
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}
function scalar(value: unknown): value is Scalar {
  return (
    value === null ||
    typeof value === 'string' ||
    typeof value === 'boolean' ||
    (typeof value === 'number' && Number.isFinite(value))
  )
}
export function paramsValid(value: unknown): value is Record<string, Scalar> {
  return (
    object(value) &&
    Object.entries(value).every(
      ([key, item]) =>
        /^[A-Za-z_][A-Za-z0-9_]{0,127}$/.test(key) &&
        !key.startsWith('__sqlplus_') &&
        scalar(item),
    )
  )
}
function sortValid(value: unknown): value is Sort[] {
  return (
    Array.isArray(value) &&
    value.length <= 1000 &&
    value.every(
      (item) =>
        object(item) &&
        Object.keys(item).length === 3 &&
        typeof item.column === 'string' &&
        item.column.length > 0 &&
        item.column.length <= 128 &&
        (item.direction === 'asc' || item.direction === 'desc') &&
        (item.nulls === 'first' || item.nulls === 'last'),
    ) &&
    new Set(value.map((item) => item.column)).size === value.length
  )
}
function offsetValid(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

export function reportSearch(search: Record<string, unknown>): ReportSearch {
  if (
    Object.keys(search).some(
      (key) => !['params', 'sort', 'offset', 'path'].includes(key),
    )
  )
    throw new InvalidSearch()
  const params =
    search.params === undefined ? undefined : decodeState(search.params)
  const sort = search.sort === undefined ? undefined : decodeState(search.sort)
  const path = search.path === undefined ? undefined : decodeState(search.path)
  if (
    (params !== undefined && !paramsValid(params)) ||
    (sort !== undefined && !sortValid(sort)) ||
    (search.offset !== undefined && !offsetValid(search.offset))
  )
    throw new InvalidSearch()
  if (
    path !== undefined &&
    (!Array.isArray(path) ||
      path.length > maxDepth ||
      !path.every(
        (frame) =>
          object(frame) &&
          Object.keys(frame).length === 4 &&
          typeof frame.slug === 'string' &&
          slugPattern.test(frame.slug) &&
          paramsValid(frame.params) &&
          sortValid(frame.sort) &&
          offsetValid(frame.offset),
      ))
  )
    throw new InvalidSearch()
  const result: ReportSearch = {
    ...(params && Object.keys(params).length
      ? { params: params as Record<string, Scalar> }
      : {}),
    ...(sort !== undefined ? { sort: sort as Sort[] } : {}),
    ...(search.offset ? { offset: search.offset as number } : {}),
    ...(path && (path as PathFrame[]).length
      ? { path: path as PathFrame[] }
      : {}),
  }
  if (!searchFits(result)) throw new InvalidSearch()
  return result
}

/** Whether the URL can carry the search: the codec refuses a longer one. */
export function searchFits(search: ReportSearch): boolean {
  return new TextEncoder().encode(canonical(search)).length <= limit
}

/** The search of a drill target: the state that is left becomes a frame. */
export function drillSearch(
  from: ReportSearch,
  slug: string,
  params: Record<string, Scalar>,
): ReportSearch {
  return {
    ...(Object.keys(params).length ? { params } : {}),
    path: [
      ...(from.path ?? []),
      {
        slug,
        params: from.params ?? {},
        sort: from.sort ?? [],
        offset: from.offset ?? 0,
      },
    ],
  }
}

/** The search a frame was left with: Back and the breadcrumb share its URL. */
export function frameSearch(path: PathFrame[], index: number): ReportSearch {
  const frame = path[index]!
  return {
    ...(Object.keys(frame.params).length ? { params: frame.params } : {}),
    ...(frame.sort.length ? { sort: frame.sort } : {}),
    ...(frame.offset ? { offset: frame.offset } : {}),
    ...(index ? { path: path.slice(0, index) } : {}),
  }
}

export function wireValid(parameter: Parameter, value: Scalar): boolean {
  if (value === null) return !parameter.required
  switch (parameter.pg_type) {
    case 'smallint':
      return (
        typeof value === 'number' &&
        Number.isInteger(value) &&
        value >= -32768 &&
        value <= 32767
      )
    case 'integer':
      return (
        typeof value === 'number' &&
        Number.isInteger(value) &&
        value >= -2147483648 &&
        value <= 2147483647
      )
    case 'bigint': {
      if (
        typeof value !== 'string' ||
        value.length > 20 ||
        !/^(0|-[1-9]\d*|[1-9]\d*)$/.test(value)
      )
        return false
      const integer = BigInt(value)
      return integer >= -9223372036854775808n && integer <= 9223372036854775807n
    }
    case 'numeric':
      return (
        typeof value === 'string' &&
        value.length <= 256 &&
        /^-?(0|[1-9]\d*)(\.\d+)?$/.test(value)
      )
    case 'boolean':
      return typeof value === 'boolean'
    case 'date':
      return (
        typeof value === 'string' &&
        /^\d{4}-\d{2}-\d{2}$/.test(value) &&
        Number(value.slice(0, 4)) >= 1 &&
        !Number.isNaN(Date.parse(value)) &&
        new Date(value).toISOString().slice(0, 10) === value
      )
    case 'timestamptz': {
      if (
        typeof value !== 'string' ||
        !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$/i.test(
          value,
        ) ||
        !wireValid({ ...parameter, pg_type: 'date' }, value.slice(0, 10)) ||
        Number(value.slice(11, 13)) > 23 ||
        Number(value.slice(14, 16)) > 59 ||
        Number(value.slice(17, 19)) > 59 ||
        Number.isNaN(Date.parse(value))
      )
        return false
      const utc = new Date(value)
      return utc.getUTCFullYear() >= 1 && utc.getUTCFullYear() <= 9999
    }
    case 'uuid':
      return (
        typeof value === 'string' &&
        /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(
          value,
        )
      )
    case 'text':
      return (
        typeof value === 'string' &&
        !/[\uD800-\uDFFF]/u.test(value) &&
        new TextEncoder().encode(value.normalize('NFC')).length <= 64 * 1024
      )
  }
}

export function validateRevisionSearch(
  search: ReportSearch,
  revision: Revision,
) {
  for (const [name, value] of Object.entries(search.params ?? {})) {
    const parameter = revision.parameters.find((item) => item.name === name)
    if (
      !parameter ||
      parameter.sensitivity !== 'none' ||
      !wireValid(parameter, value) ||
      (value !== null &&
        parameter.allowed_values &&
        !parameter.allowed_values.includes(value))
    )
      throw new InvalidSearch()
  }
  for (const item of search.sort ?? []) {
    if (
      !revision.columns.some(
        (column) =>
          column.name === item.column && column.visible && column.sortable,
      )
    )
      throw new InvalidSearch()
  }
  if ((search.offset ?? 0) >= Math.min(500, revision.budget.row_cap ?? 500))
    throw new InvalidSearch()
}
