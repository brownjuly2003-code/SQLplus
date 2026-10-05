import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import {
  api,
  ApiError,
  type HistoryItem,
  type HistoryPage as HistoryPageData,
  type ReportCard,
  type RevisionChange,
  type RevisionDetail,
} from '@/api/client'
import {
  historyKey,
  historyPageSize,
  type HistorySearch,
} from '@/lib/authoring-state'
import { announceRollback } from '@/lib/rollback-notice'
import { SqlView } from '@/components/sql-view'
import { StatusMessage } from '@/components/status-message'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@/components/ui/breadcrumb'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

type Kind = 'parameters' | 'columns' | 'links' | 'settings'
const kinds: [Kind, string, string][] = [
  ['parameters', 'Параметры', 'В ревизии нет параметров.'],
  ['columns', 'Колонки', 'В ревизии нет колонок.'],
  ['links', 'Связи', 'В ревизии нет связей.'],
  ['settings', 'Настройки', ''],
]
const settings = [
  'visualization',
  'chart_config',
  'sort_contract',
  'budget',
  'export_budget',
  'export_allowed',
] as const
// Field names come from the API; an unknown one is shown as it is.
const fieldLabels = new Map([
  ['name', 'Имя'],
  ['pg_type', 'Тип PostgreSQL'],
  ['ui_type', 'Поле ввода'],
  ['required', 'Обязательный'],
  ['default_value', 'По умолчанию'],
  ['allowed_values', 'Допустимые значения'],
  ['sensitivity', 'Чувствительность'],
  ['position', 'Позиция'],
  ['label', 'Подпись'],
  ['format', 'Формат'],
  ['visible', 'Видимая'],
  ['sortable', 'Сортировка'],
  ['is_key', 'Ключ'],
  ['is_link_trigger', 'Триггер ссылки'],
  ['link_id', 'id связи'],
  ['trigger_column', 'Колонка-триггер'],
  ['target_report_id', 'id целевого отчёта'],
  ['target_param_contract_hash', 'Хэш контракта параметров цели'],
  ['mapping', 'Параметры цели'],
  ['mode', 'Режим'],
  ['visualization', 'Вид отчёта'],
  ['chart_config', 'Настройки графика'],
  ['sort_contract', 'Контракт сортировки'],
  ['budget', 'Бюджет отчёта'],
  ['export_budget', 'Бюджет экспорта'],
  ['export_allowed', 'Экспорт разрешён'],
])
const operations = new Map([
  ['add', 'Добавлено'],
  ['remove', 'Удалено'],
  ['replace', 'Изменено'],
])
const badges = { published: 'Опубликована', retired: 'Снята с публикации' }
const dateFormat = new Intl.DateTimeFormat('ru-RU', {
  dateStyle: 'medium',
  timeStyle: 'short',
})

function when(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : dateFormat.format(date)
}
function denied(error: unknown) {
  return (
    error instanceof ApiError &&
    error.status === 403 &&
    error.envelope.error_class === 'denied'
  )
}
function missing(error: unknown) {
  return error instanceof ApiError && error.status === 404
}
// Everything a revision holds is printed as text, never as markup.
function show(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value === '' ? '(пусто)' : value
  if (typeof value === 'boolean') return value ? 'да' : 'нет'
  if (typeof value === 'number') return String(value)
  return JSON.stringify(value)
}
function publication(item: HistoryItem, published: string | null) {
  if (item.revision.revision_id === published) return 'published'
  return item.publication_events.at(-1)?.action === 'retire' ? 'retired' : null
}
function Badge({ state }: { state: keyof typeof badges | null }) {
  return state ? (
    <span className="report-status" data-status={state}>
      {badges[state]}
    </span>
  ) : null
}
function Loading({ tall = false }: { tall?: boolean }) {
  return (
    <div className="space-y-3">
      <p role="status" data-message-key="common.loading">
        Загрузка…
      </p>
      <Skeleton className={tall ? 'h-40 w-full' : 'h-8 w-full'} />
    </div>
  )
}
function Failure({
  messageKey,
  text,
  error,
  onRetry,
}: {
  messageKey: string
  text: string
  error: unknown
  onRetry: () => void
}) {
  return (
    <div role="alert" className="space-y-3">
      <p data-message-key={messageKey}>{text}</p>
      <StatusMessage error={error} />
      <Button variant="outline" onClick={onRetry}>
        Повторить
      </Button>
    </div>
  )
}
function Fields({ record }: { record: Record<string, unknown> }) {
  return (
    <dl className="history-fields">
      {Object.entries(record).map(([key, value]) => (
        <div key={key}>
          <dt>{fieldLabels.get(key) ?? key}</dt>
          <dd>{show(value)}</dd>
        </div>
      ))}
    </dl>
  )
}
// The server path points into the selected revision, or into the removed
// element itself: name that element next to the pointer.
function subject(kind: Kind, change: RevisionChange, detail: RevisionDetail) {
  const [, , index, field] = change.path.split('/')
  if (kind === 'settings') return fieldLabels.get(index ?? '') ?? null
  const element =
    change.op === 'remove' && field === undefined
      ? change.before
      : detail[kind][Number(index)]
  if (!element || typeof element !== 'object') return null
  const name = (element as Record<string, unknown>)[
    kind === 'links' ? 'label' : 'name'
  ]
  if (typeof name !== 'string') return null
  const label = field === undefined ? undefined : fieldLabels.get(field)
  return label ? `${name} · ${label}` : name
}
function Changes({
  kind,
  title,
  changes,
  detail,
}: {
  kind: Kind
  title: string
  changes: RevisionChange[]
  detail: RevisionDetail
}) {
  if (!changes.length)
    return <p data-message-key="history.no_changes">Отличий нет.</p>
  return (
    <table className="history-table">
      <caption className="sr-only">{title}</caption>
      <thead>
        <tr>
          {['Операция', 'Путь', 'Было', 'Стало'].map((label) => (
            <th key={label} scope="col">
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {changes.map((change, index) => {
          const name = subject(kind, change, detail)
          return (
            <tr key={index}>
              <td>{operations.get(change.op) ?? change.op}</td>
              <td>
                {change.path}
                {name !== null && <span className="muted">{name}</span>}
              </td>
              <td>{show(change.before)}</td>
              <td>{show(change.after)}</td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

export function HistoryPage({
  slug,
  report,
  userId,
  search,
  onNavigate,
}: {
  slug: string
  report: ReportCard
  userId: string
  search: HistorySearch
  onNavigate: (search: HistorySearch, replace?: boolean) => void
}) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const key = historyKey(userId, slug)
  const {
    cursor,
    revision_id: revisionId,
    against_revision_id: against,
  } = search
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
  }, [])

  const page = useQuery({
    queryKey: [...key, 'page', cursor ?? null],
    queryFn: ({ signal }) => api.history(slug, cursor, signal, historyPageSize),
    staleTime: Infinity,
  })
  // «Показать ещё» moves the cursor in the URL; the pages before it are the
  // ones whose next_cursor leads here, as in the catalog.
  const pages: HistoryPageData[] = page.data ? [page.data] : []
  let earlier = cursor ?? null
  if (earlier) {
    const cached = queryClient.getQueriesData<HistoryPageData>({
      queryKey: [...key, 'page'],
    })
    for (let step = 0; earlier && step < cached.length; step++) {
      const found = cached.find(([, data]) => data?.next_cursor === earlier)
      if (!found?.[1]) break
      pages.unshift(found[1])
      earlier = found[0].at(-1) as string | null
    }
  }
  const items = pages.flatMap((item) => item.items)
  const more = page.data?.next_cursor ?? null
  const index = items.findIndex(
    (item) => item.revision.revision_id === revisionId,
  )
  const selected = index === -1 ? undefined : items[index]
  // The loaded rows are one unbroken run, newest first: the row after the
  // selected one is the previous revision, the last row of the last page has
  // none.
  const neighbour =
    index !== -1 && index < items.length - 1
      ? items[index + 1]!.revision.revision_id
      : index !== -1 && page.data && more === null
        ? null
        : undefined
  // The default side is not written to the URL: a link that names it is read
  // as the default comparison and brought to the same form.
  const defaultNamed = against !== undefined && against === neighbour
  const explicit = defaultNamed ? undefined : against
  useEffect(() => {
    if (defaultNamed)
      onNavigate(
        { ...(cursor ? { cursor } : {}), revision_id: revisionId },
        true,
      )
  }, [defaultNamed])

  const detail = useQuery({
    queryKey: [...key, 'revision', revisionId],
    queryFn: ({ signal }) => api.revision(slug, revisionId!, signal),
    enabled: revisionId !== undefined,
    staleTime: Infinity,
  })
  const diff = useQuery({
    queryKey: [...key, 'diff', revisionId, explicit ?? null],
    queryFn: ({ signal }) =>
      api.revisionDiff(slug, revisionId!, explicit, signal),
    enabled: revisionId !== undefined,
    staleTime: Infinity,
  })
  const lost = [page.error, detail.error, diff.error].some(denied)
  useEffect(() => {
    if (lost) void navigate({ to: '/403', replace: true })
  }, [lost, navigate])

  // A 404 of the default comparison of an existing revision means that it is
  // the first one; with an explicit side it means that side is not here.
  const noSide = detail.isSuccess && missing(diff.error)
  // Past the loaded rows only the server's answer tells which revision is
  // the previous one.
  const previous =
    neighbour !== undefined
      ? neighbour
      : explicit
        ? undefined
        : diff.data
          ? diff.data.from_revision_id
          : noSide
            ? null
            : undefined

  const [active, setActive] = useState<string | null>(null)
  const activeId = items.some((item) => item.revision.revision_id === active)
    ? active
    : (selected ?? items[0])?.revision.revision_id
  const rows = useRef<HTMLUListElement>(null)
  const picker = useRef<HTMLSelectElement>(null)
  const focusFrom = useRef<number | null>(null)
  function row(id: string) {
    return rows.current?.querySelector<HTMLElement>(
      `[data-revision="${CSS.escape(id)}"]`,
    )
  }
  useEffect(() => {
    // The new page has arrived: «Показать ещё» may be gone, so the focus goes
    // to the first row it brought.
    const from = focusFrom.current
    if (from === null || items.length <= from) return
    focusFrom.current = null
    const id = items[from]!.revision.revision_id
    setActive(id)
    if (rows.current?.offsetParent) row(id)?.focus()
    else picker.current?.focus()
  }, [items.length])
  function choose(id: string) {
    setActive(id)
    if (id !== revisionId || against !== undefined)
      onNavigate({ ...(cursor ? { cursor } : {}), revision_id: id })
  }
  function listKey(event: KeyboardEvent<HTMLUListElement>) {
    const at = items.findIndex((item) => item.revision.revision_id === activeId)
    let next: number
    switch (event.key) {
      case 'ArrowDown':
        next = at + 1
        break
      case 'ArrowUp':
        next = at - 1
        break
      case 'Home':
        next = 0
        break
      case 'End':
        next = items.length - 1
        break
      case 'Enter':
      case ' ':
        event.preventDefault()
        if (activeId) choose(activeId)
        return
      default:
        return
    }
    event.preventDefault()
    const target = items[Math.max(0, Math.min(items.length - 1, next))]
    if (!target) return
    setActive(target.revision.revision_id)
    row(target.revision.revision_id)?.focus()
  }
  function name(id: string) {
    const item = items.find((entry) => entry.revision.revision_id === id)
    return item ? `r${item.revision.revision_no}` : `id ${id}`
  }

  const others = items.filter(
    (item) => item.revision.revision_id !== revisionId,
  )
  const loaded = new Set(others.map((item) => item.revision.revision_id))
  const side = explicit ?? previous ?? ''
  const sides: [string, string][] = []
  if (previous === null) sides.push(['', 'нет предыдущей ревизии'])
  else if (previous === undefined) sides.push(['', 'предыдущая ревизия'])
  else if (!loaded.has(previous))
    sides.push([previous, `предыдущая ревизия (id ${previous})`])
  if (explicit !== undefined && !loaded.has(explicit))
    sides.push([explicit, `ревизия (id ${explicit})`])
  for (const item of others)
    sides.push([
      item.revision.revision_id,
      `r${item.revision.revision_no}${item.revision.revision_id === previous ? ' — предыдущая' : ''}`,
    ])
  function compare(value: string) {
    const next = value === '' || value === previous ? undefined : value
    if (next !== against)
      onNavigate({
        ...(cursor ? { cursor } : {}),
        revision_id: revisionId,
        ...(next ? { against_revision_id: next } : {}),
      })
  }

  const [tab, setTab] = useState('sql')
  const [confirm, setConfirm] = useState<{
    revision_id: string
    revision_no: number
    version: number
  } | null>(null)
  const [open, setOpen] = useState(false)
  const [opening, setOpening] = useState(false)
  const [pending, setPending] = useState(false)
  const [refusal, setRefusal] = useState<unknown>(null)
  const busy = useRef(false)
  const trigger = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    setRefusal(null)
  }, [revisionId])
  async function refuse(error: unknown) {
    if (denied(error)) {
      // The history needs can_edit alone, a rollback also needs the source:
      // the draft tells a lost report right from a missing source right.
      try {
        await api.draft(slug)
      } catch (again) {
        if (denied(again)) {
          void navigate({ to: '/403', replace: true })
          return
        }
      }
    }
    setRefusal(error)
  }
  async function prepare() {
    if (!detail.data || busy.current) return
    const { revision_id, revision_no } = detail.data
    busy.current = true
    setOpening(true)
    setRefusal(null)
    try {
      // The version is read before the question is asked: a draft saved by
      // another session after that is refused by the server, not replaced.
      const draft = await api.draft(slug)
      setConfirm({ revision_id, revision_no, version: draft.version })
      setOpen(true)
    } catch (error) {
      await refuse(error)
    } finally {
      busy.current = false
      setOpening(false)
    }
  }
  async function rollback() {
    if (!confirm || busy.current) return
    busy.current = true
    setPending(true)
    try {
      await api.rollback(slug, {
        version: confirm.version,
        revision_id: confirm.revision_id,
      })
      announceRollback(slug, confirm.revision_no)
      await navigate({
        to: '/authoring/$slug',
        params: { slug },
        search: {},
        replace: true,
      })
    } catch (error) {
      setOpen(false)
      await refuse(error)
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  const shown = detail.data
  const title = shown ? `r${shown.revision_no}` : ''
  const from = diff.data ? name(diff.data.from_revision_id) : ''
  return (
    <section className="history-page space-y-5">
      <Breadcrumb aria-label="Раздел автора">
        <BreadcrumbList>
          <BreadcrumbItem>Автор</BreadcrumbItem>
          <BreadcrumbSeparator />
          <BreadcrumbItem>
            <BreadcrumbLink asChild>
              <Link to="/authoring/$slug" params={{ slug }} search={{}}>
                {report.title}
              </Link>
            </BreadcrumbLink>
          </BreadcrumbItem>
          <BreadcrumbSeparator />
          <BreadcrumbItem>
            <BreadcrumbPage>История</BreadcrumbPage>
          </BreadcrumbItem>
        </BreadcrumbList>
      </Breadcrumb>
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">История ревизий</p>
          <h1 ref={heading} tabIndex={-1}>
            {report.title}
          </h1>
          <p className="muted break-all">{slug}</p>
        </div>
        <Button asChild variant="outline">
          <Link to="/authoring/$slug" params={{ slug }} search={{}}>
            К редактору
          </Link>
        </Button>
      </header>
      <div className="history-layout">
        <section className="history-list" aria-labelledby="history-list-title">
          <h2 id="history-list-title">Ревизии</h2>
          {earlier !== null && (
            <Button
              variant="outline"
              onClick={() =>
                onNavigate({
                  ...(revisionId ? { revision_id: revisionId } : {}),
                  ...(against ? { against_revision_id: against } : {}),
                })
              }
            >
              С начала списка
            </Button>
          )}
          {items.length > 0 && (
            <>
              <select
                ref={picker}
                className="author-select history-select"
                aria-label="Ревизия"
                value={revisionId ?? ''}
                onChange={(event) => {
                  if (event.target.value) choose(event.target.value)
                }}
              >
                {revisionId === undefined && (
                  <option value="">выберите ревизию</option>
                )}
                {revisionId !== undefined && !selected && (
                  <option value={revisionId}>
                    {shown ? title : `id ${revisionId}`}
                  </option>
                )}
                {items.map((item) => {
                  const state = publication(item, report.published_revision_id)
                  return (
                    <option
                      key={item.revision.revision_id}
                      value={item.revision.revision_id}
                    >
                      r{item.revision.revision_no}
                      {state ? ` · ${badges[state]}` : ''} ·{' '}
                      {when(item.revision.sealed_at)}
                    </option>
                  )
                })}
              </select>
              <ul
                ref={rows}
                className="history-rows"
                role="listbox"
                aria-label="Ревизии отчёта"
                onKeyDown={listKey}
              >
                {items.map((item) => {
                  const id = item.revision.revision_id
                  return (
                    <li
                      key={id}
                      role="option"
                      data-revision={id}
                      aria-selected={id === revisionId}
                      tabIndex={id === activeId ? 0 : -1}
                      onClick={() => choose(id)}
                      onFocus={() => setActive(id)}
                    >
                      <span className="history-row-title">
                        r{item.revision.revision_no}{' '}
                        <Badge
                          state={publication(
                            item,
                            report.published_revision_id,
                          )}
                        />
                      </span>
                      <time
                        className="muted"
                        dateTime={item.revision.sealed_at}
                      >
                        {when(item.revision.sealed_at)}
                      </time>
                      {item.revision.note !== null && (
                        <span>{item.revision.note}</span>
                      )}
                    </li>
                  )
                })}
              </ul>
            </>
          )}
          {page.isPending && <Loading />}
          {page.isError && !lost && (
            <Failure
              messageKey="history.list_failed"
              text="Не удалось загрузить список ревизий."
              error={page.error}
              onRetry={() => void page.refetch()}
            />
          )}
          {page.data && items.length === 0 && (
            <p data-message-key="history.empty">У отчёта пока нет ревизий.</p>
          )}
          {more !== null && (
            <Button
              variant="outline"
              onClick={() => {
                focusFrom.current = items.length
                onNavigate({ ...search, cursor: more })
              }}
            >
              Показать ещё
            </Button>
          )}
          {items.length > 0 && (
            <p className="muted text-sm">Показано ревизий: {items.length}</p>
          )}
        </section>
        <section
          className="history-detail"
          aria-labelledby="history-detail-title"
        >
          <div className="history-row-title">
            <h2 id="history-detail-title">
              {shown ? `Ревизия ${title}` : 'Содержимое ревизии'}
            </h2>
            {shown && selected && (
              <Badge
                state={publication(selected, report.published_revision_id)}
              />
            )}
          </div>
          {revisionId === undefined ? (
            items.length > 0 && (
              <p className="muted" data-message-key="history.select_hint">
                Выберите ревизию в списке, чтобы увидеть её содержимое и отличия
                от предыдущей.
              </p>
            )
          ) : detail.isPending ? (
            <Loading tall />
          ) : detail.isError ? (
            missing(detail.error) ? (
              <p role="alert" data-message-key="history.revision_not_found">
                Ревизия не найдена в этом отчёте.
              </p>
            ) : (
              !lost && (
                <Failure
                  messageKey="history.detail_failed"
                  text="Не удалось загрузить ревизию."
                  error={detail.error}
                  onRetry={() => void detail.refetch()}
                />
              )
            )
          ) : (
            <>
              <dl className="history-meta">
                <div>
                  <dt>Запечатана</dt>
                  <dd>
                    <time dateTime={detail.data.sealed_at}>
                      {when(detail.data.sealed_at)}
                    </time>
                  </dd>
                </div>
                <div>
                  <dt>Кем</dt>
                  <dd>Пользователь #{detail.data.sealed_by}</dd>
                </div>
                <div>
                  <dt>Из версии черновика</dt>
                  <dd>{detail.data.source_draft_version}</dd>
                </div>
                <div>
                  <dt>Примечание</dt>
                  <dd>{show(detail.data.note)}</dd>
                </div>
              </dl>
              {selected && selected.publication_events.length > 0 && (
                <div className="space-y-2">
                  <h3 id="history-events-title">Публикации</h3>
                  <ul
                    className="history-events"
                    aria-labelledby="history-events-title"
                  >
                    {selected.publication_events.map((event) => (
                      <li key={event.event_id}>
                        {event.action === 'retire'
                          ? 'Снята с публикации'
                          : 'Опубликована'}{' '}
                        · <time dateTime={event.at}>{when(event.at)}</time> ·
                        Пользователь #{event.actor_id}
                        {event.note !== null && ` · ${event.note}`}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <div className="grid gap-2">
                <Label htmlFor="history-against">Сравнить с</Label>
                <select
                  id="history-against"
                  className="author-select"
                  value={side}
                  onChange={(event) => compare(event.target.value)}
                >
                  {sides.map(([value, text]) => (
                    <option key={value} value={value}>
                      {text}
                    </option>
                  ))}
                </select>
              </div>
              {diff.isPending ? (
                <Loading />
              ) : diff.isError ? (
                noSide ? (
                  explicit === undefined ? (
                    <p data-message-key="history.no_previous">
                      Предыдущей ревизии нет: показано полное содержимое
                      ревизии.
                    </p>
                  ) : (
                    <p
                      role="alert"
                      data-message-key="history.against_not_found"
                    >
                      Ревизия для сравнения не найдена в этом отчёте. Выберите
                      другую.
                    </p>
                  )
                ) : (
                  !lost && (
                    <Failure
                      messageKey="history.diff_failed"
                      text="Не удалось загрузить сравнение ревизий."
                      error={diff.error}
                      onRetry={() => void diff.refetch()}
                    />
                  )
                )
              ) : (
                <p className="muted">
                  Сравнение: {from} → {title}.
                </p>
              )}
              <Tabs value={tab} onValueChange={setTab} className="space-y-4">
                <TabsList aria-label="Разделы ревизии">
                  <TabsTrigger value="sql">SQL</TabsTrigger>
                  {kinds.map(([kind, label]) => (
                    <TabsTrigger key={kind} value={kind}>
                      {label}
                    </TabsTrigger>
                  ))}
                </TabsList>
                <TabsContent value="sql" className="space-y-4">
                  {diff.data && (
                    <>
                      <h3>
                        Отличия SQL: {from} → {title}
                      </h3>
                      {diff.data.sql_unified_diff ? (
                        <SqlView
                          diff
                          label={`Отличия SQL: ${from} → ${title}`}
                          value={diff.data.sql_unified_diff.replace(/\n$/, '')}
                        />
                      ) : (
                        <p data-message-key="history.sql_unchanged">
                          Текст SQL не отличается.
                        </p>
                      )}
                    </>
                  )}
                  <h3>SQL ревизии {title}</h3>
                  <SqlView
                    label={`SQL ревизии ${title}`}
                    value={detail.data.sql_text}
                  />
                </TabsContent>
                {kinds.map(([kind, label, none]) => (
                  <TabsContent key={kind} value={kind} className="space-y-4">
                    {diff.data && (
                      <>
                        <h3>
                          {label}: отличия {from} → {title}
                        </h3>
                        <Changes
                          kind={kind}
                          title={`${label}: отличия ${from} → ${title}`}
                          changes={diff.data.changes[kind]}
                          detail={detail.data}
                        />
                      </>
                    )}
                    <h3 id={`history-${kind}-title`}>
                      {label} ревизии {title}
                    </h3>
                    {kind === 'settings' ? (
                      <Fields
                        record={Object.fromEntries(
                          settings.map((field) => [field, detail.data[field]]),
                        )}
                      />
                    ) : detail.data[kind].length ? (
                      <ul
                        className="history-records"
                        aria-labelledby={`history-${kind}-title`}
                      >
                        {detail.data[kind].map((record, at) => (
                          <li key={at}>
                            <Fields record={record} />
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted">{none}</p>
                    )}
                  </TabsContent>
                ))}
              </Tabs>
              {refusal !== null &&
                (denied(refusal) ? (
                  <p role="alert" data-message-key="run.denied">
                    Недостаточно прав для этого действия.
                  </p>
                ) : (
                  <div role="alert" className="space-y-2">
                    <StatusMessage error={refusal} />
                    {refusal instanceof ApiError && refusal.status === 409 && (
                      <p data-message-key="history.rollback_refused">
                        Черновик не заменён: его изменили в другой сессии после
                        открытия подтверждения. Повторите действие, чтобы
                        прочитать его версию заново.
                      </p>
                    )}
                  </div>
                ))}
              <div className="history-rollback">
                <Button
                  ref={trigger}
                  aria-disabled={opening || pending}
                  onClick={() => void prepare()}
                >
                  {opening
                    ? 'Проверка черновика…'
                    : `Создать черновик из ${title}`}
                </Button>
              </div>
            </>
          )}
        </section>
      </div>
      <AlertDialog
        open={open}
        onOpenChange={(next) => {
          if (!next && !busy.current) setOpen(false)
        }}
      >
        <AlertDialogContent
          onEscapeKeyDown={(event) => {
            if (busy.current) event.preventDefault()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            trigger.current?.focus()
          }}
        >
          <AlertDialogTitle>
            Создать черновик из r{confirm?.revision_no}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Текущий черновик (версия {confirm?.version}) будет заменён
            содержимым ревизии r{confirm?.revision_no}: SQL, параметры, колонки,
            связи и настройки. Публикация не изменится: читатели видят
            опубликованную ревизию, пока вы не опубликуете другую.
          </AlertDialogDescription>
          <AlertDialogFooter>
            <AlertDialogCancel
              disabled={pending}
              onClick={() => setOpen(false)}
            >
              Отмена
            </AlertDialogCancel>
            <Button disabled={pending} onClick={() => void rollback()}>
              {pending ? 'Создание…' : 'Подтвердить'}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  )
}
