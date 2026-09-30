import { useEffect, useState } from 'react'
import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useRouter } from '@tanstack/react-router'
import { AlertTriangle, Folder, Plus, Search, Table2 } from 'lucide-react'
import {
  api,
  type ReportFilters,
  type ReportPage,
  type User,
} from '@/api/client'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { StatusMessage } from '@/components/status-message'

const statuses = {
  published: 'Опубликован',
  draft: 'Черновик',
  retired: 'Снят с публикации',
}

export function HomePage({
  user,
  filters,
}: {
  user: User
  filters: Omit<ReportFilters, 'limit'>
}) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const [search, setSearch] = useState(filters.search ?? '')
  useEffect(() => setSearch(filters.search ?? ''), [filters.search])
  useEffect(() => {
    if (search.trim() === (filters.search ?? '')) return
    const timer = window.setTimeout(() => {
      void router.navigate({
        to: '/',
        search: {
          ...filters,
          search: search.trim() || undefined,
          cursor: undefined,
        },
        replace: true,
      })
    }, 250)
    return () => window.clearTimeout(timer)
  }, [
    search,
    filters.search,
    filters.folder,
    filters.status,
    filters.cursor,
    router,
  ])

  const { cursor, ...selection } = filters
  const key = ['reports', user.user_id, 'catalog', selection] as const
  const result = useQuery({
    queryKey: [...key, cursor ?? null],
    queryFn: ({ signal }) => api.reports(filters, signal),
  })
  const folders = useQuery({
    queryKey: ['reports', user.user_id, 'folders'],
    staleTime: 60_000,
    queryFn: async ({ signal }) => {
      const values = new Map<string, string>()
      let cursor: string | undefined
      do {
        const page = await api.reports({ limit: 100, cursor }, signal)
        for (const report of page.items)
          values.set(report.folder.toLowerCase(), report.folder)
        cursor = page.next_cursor ?? undefined
      } while (cursor)
      return [...values.values()]
    },
  })
  const choices = [
    ...new Set([
      ...(folders.data ?? []),
      ...(filters.folder === undefined ? [] : [filters.folder]),
    ]),
  ]
  let reports = result.data?.items ?? []
  if (cursor && result.data) {
    const cachedPages = queryClient.getQueriesData<ReportPage>({
      queryKey: key,
      predicate: (query) =>
        hashKey(query.queryKey.slice(0, -1)) === hashKey(key),
    })
    let previousCursor: string | null = cursor
    while (previousCursor) {
      const previous = cachedPages.find(
        ([, page]) => page?.next_cursor === previousCursor,
      )
      if (!previous?.[1]) break
      reports = [...previous[1].items, ...reports]
      previousCursor = previous[0][key.length] as string | null
    }
  }
  reports = [
    ...new Map(reports.map((report) => [report.report_id, report])).values(),
  ]
  const loading =
    search.trim() !== (filters.search ?? '') ||
    result.isFetching ||
    result.isPending
  const filtered = Object.values(filters).some((value) => value !== undefined)
  function update(next: Omit<ReportFilters, 'limit'>) {
    void router.navigate({ to: '/', search: { ...next, cursor: undefined } })
  }
  return (
    <div className="home-page">
      <div className="catalog-heading">
        <div className="page-heading">
          <span className="eyebrow">ВАШИ ДАННЫЕ, ПОНЯТНО</span>
          <h1>Каталог отчётов</h1>
          <p className="muted">
            Выберите отчёт и перейдите к работе с данными.
          </p>
        </div>
        {user.role !== 'viewer' && (
          <Button asChild className="catalog-create">
            <Link to="/authoring/new">
              <Plus aria-hidden="true" size={16} />
              Новый отчёт
            </Link>
          </Button>
        )}
      </div>
      <div className="catalog-search">
        <Label htmlFor="catalog-search" className="sr-only">
          Поиск в каталоге
        </Label>
        <Search aria-hidden="true" size={18} />
        <Input
          id="catalog-search"
          placeholder="Название, описание или код отчёта…"
          value={search}
          maxLength={256}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      <div className="catalog-layout">
        <aside className="catalog-folders" aria-label="Папки отчётов">
          <span className="eyebrow">ПАПКИ</span>
          <Label htmlFor="catalog-folder" className="sr-only">
            Папка
          </Label>
          <select
            id="catalog-folder"
            className="catalog-folder-select"
            value={
              filters.folder === undefined ? 'all' : `folder:${filters.folder}`
            }
            onChange={(event) =>
              update({
                ...filters,
                folder:
                  event.target.value === 'all'
                    ? undefined
                    : event.target.value.slice('folder:'.length),
              })
            }
          >
            <option value="all">Все папки</option>
            {choices.map((folder) => (
              <option key={folder} value={`folder:${folder}`}>
                {folder || 'Без папки'}
              </option>
            ))}
          </select>
          <div className="catalog-folder-list">
            <Button
              variant="ghost"
              aria-pressed={filters.folder === undefined}
              onClick={() => update({ ...filters, folder: undefined })}
            >
              <Folder aria-hidden="true" size={16} />
              Все папки
            </Button>
            {choices.map((folder) => (
              <Button
                key={folder}
                variant="ghost"
                aria-pressed={filters.folder === folder}
                onClick={() => update({ ...filters, folder })}
              >
                <Folder aria-hidden="true" size={16} />
                <span>{folder || 'Без папки'}</span>
              </Button>
            ))}
          </div>
          {folders.isPending && (
            <p className="muted" role="status">
              Загрузка папок…
            </p>
          )}
          {folders.error && (
            <>
              <StatusMessage error={folders.error} />
              <Button variant="outline" onClick={() => void folders.refetch()}>
                Повторить папки
              </Button>
            </>
          )}
        </aside>
        <div className="catalog-results">
          <div className="catalog-status-filter">
            <Label htmlFor="catalog-status">Статус</Label>
            <select
              id="catalog-status"
              value={filters.status ?? ''}
              onChange={(event) =>
                update({
                  ...filters,
                  status: event.target.value
                    ? (event.target.value as ReportFilters['status'])
                    : undefined,
                })
              }
            >
              <option value="">Все статусы</option>
              {Object.entries(statuses).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>
          <section
            className="catalog-body"
            aria-label="Результаты каталога"
            aria-busy={loading}
          >
            {loading ? (
              <div
                className="catalog-feedback"
                role="status"
                data-message-key="common.loading"
              >
                <span>Загрузка…</span>
                <Skeleton className="h-8 w-full" />
                <Skeleton className="h-32 w-full" />
              </div>
            ) : result.error ? (
              <div className="catalog-feedback">
                <StatusMessage error={result.error} focus />
                <Button variant="outline" onClick={() => void result.refetch()}>
                  Повторить
                </Button>
              </div>
            ) : reports.length === 0 ? (
              <div className="catalog-empty" role="status">
                <Table2 aria-hidden="true" size={28} />
                <p
                  data-message-key={
                    filtered ? 'catalog.no_matches' : 'catalog.empty'
                  }
                >
                  {filtered
                    ? 'По вашему запросу ничего не найдено.'
                    : 'Доступных отчётов нет.'}
                </p>
                <span className="muted">
                  {filtered
                    ? 'Измените фильтры или попробуйте другой запрос.'
                    : 'Доступ к отчётам определяется вашей учётной записью.'}
                </span>
              </div>
            ) : (
              <>
                <div
                  className="catalog-table-scroll"
                  tabIndex={0}
                  role="region"
                  aria-label="Таблица отчётов"
                >
                  <table
                    className="catalog-table"
                    aria-label="Доступные отчёты"
                  >
                    <thead>
                      <tr>
                        <th scope="col">Название</th>
                        <th scope="col">Папка</th>
                        <th scope="col">Статус</th>
                        <th scope="col">Состояние</th>
                      </tr>
                    </thead>
                    <tbody>
                      {reports.map((report) => (
                        <tr key={report.report_id}>
                          <td>
                            <Link
                              to="/r/$slug"
                              params={{ slug: report.slug }}
                              preload="intent"
                            >
                              {report.title}
                            </Link>
                            <p className="muted">{report.description}</p>
                          </td>
                          <td className="muted">
                            {report.folder || 'Без папки'}
                          </td>
                          <td>
                            <span
                              className="report-status"
                              data-status={report.status}
                            >
                              {statuses[report.status]}
                            </span>
                          </td>
                          <td>
                            {report.schema_drift ? (
                              <span
                                className="report-drift"
                                data-message-key="catalog.schema_drift"
                              >
                                <AlertTriangle aria-hidden="true" size={15} />
                                Схема источника изменилась.
                              </span>
                            ) : (
                              <span className="muted">Готов</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="catalog-pagination">
                  <span className="muted">
                    Показано отчётов: {reports.length}
                  </span>
                  {result.data?.next_cursor && (
                    <Button
                      variant="outline"
                      onClick={() =>
                        void router.navigate({
                          to: '/',
                          search: {
                            ...filters,
                            cursor: result.data!.next_cursor!,
                          },
                        })
                      }
                    >
                      Показать ещё
                    </Button>
                  )}
                </div>
              </>
            )}
            {filtered && (
              <Button
                variant="ghost"
                className="catalog-reset"
                onClick={() => {
                  setSearch('')
                  update({})
                }}
              >
                Сбросить фильтры
              </Button>
            )}
          </section>
        </div>
      </div>
      <div className="workspace-guide">
        <span className="eyebrow">РАБОТА С КЛАВИАТУРЫ</span>
        <div>
          <span>
            <kbd>Ctrl K</kbd> найти отчёт
          </span>
          <span>
            <kbd>Enter</kbd> открыть выбранный
          </span>
        </div>
      </div>
    </div>
  )
}
