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
