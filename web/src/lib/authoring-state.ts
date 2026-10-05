import { InvalidSearch } from './navigation'
import { reportSearch, type ReportSearch } from './report-state'

export type AuthorTab = 'design' | 'columns' | 'visualization' | 'links' | 'acl'
export type AuthorSearch = { tab?: AuthorTab; params?: ReportSearch['params'] }

export function newAuthorSearch(search: Record<string, unknown>) {
  if (
    Object.keys(search).some((key) => key !== 'connection_id') ||
    (search.connection_id !== undefined &&
      (typeof search.connection_id !== 'string' ||
        !/^[0-9]+$/.test(search.connection_id)))
  )
    throw new InvalidSearch()
  return search.connection_id === undefined
    ? {}
    : { connection_id: search.connection_id as string }
}

export type HistorySearch = {
  cursor?: string
  revision_id?: string
  against_revision_id?: string
}

export const historyPageSize = 20
// The route loader and the screen share one cache of history requests.
export function historyKey(userId: string, slug: string) {
  return ['history', userId, slug] as const
}

// The API takes a positive bigint as a decimal string.
function revisionId(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    /^[1-9][0-9]{0,18}$/.test(value) &&
    BigInt(value) <= 9223372036854775807n
  )
}

export function historySearch(search: Record<string, unknown>): HistorySearch {
  const { cursor, revision_id, against_revision_id } = search
  if (
    Object.keys(search).some(
      (key) => !['cursor', 'revision_id', 'against_revision_id'].includes(key),
    ) ||
    (cursor !== undefined && (typeof cursor !== 'string' || !cursor)) ||
    (revision_id !== undefined && !revisionId(revision_id)) ||
    (against_revision_id !== undefined &&
      (!revisionId(against_revision_id) ||
        revision_id === undefined ||
        against_revision_id === revision_id))
  )
    throw new InvalidSearch()
  return {
    ...(cursor !== undefined ? { cursor: cursor as string } : {}),
    ...(revision_id !== undefined
      ? { revision_id: revision_id as string }
      : {}),
    ...(against_revision_id !== undefined
      ? { against_revision_id: against_revision_id as string }
      : {}),
  }
}

export function authorSearch(search: Record<string, unknown>): AuthorSearch {
  if (
    Object.keys(search).some((key) => !['tab', 'params'].includes(key)) ||
    (search.tab !== undefined &&
      (typeof search.tab !== 'string' ||
        !['design', 'columns', 'visualization', 'links', 'acl'].includes(
          search.tab,
        )))
  )
    throw new InvalidSearch()
  const { params } = reportSearch(
    search.params === undefined ? {} : { params: search.params },
  )
  return {
    ...(search.tab && search.tab !== 'design'
      ? { tab: search.tab as AuthorTab }
      : {}),
    ...(params ? { params } : {}),
  }
}
