import { useEffect, useRef, useState, type FormEvent } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Activity, RefreshCw, SlidersHorizontal, X } from 'lucide-react'
import { api, type AdminRun, type RunFilters } from '@/api/client'
import {
  duration,
  identityKeys,
  instantKey,
  localInput,
  localTime,
  outcomeKey,
  rowCount,
  runCompleteness,
  runErrors,
  runKinds,
  runStates,
  size,
  tracePattern,
  utcInstant,
} from '@/lib/admin-runs'
import { AdminNavigation } from '@/components/admin-navigation'
import { RetentionDialog } from '@/components/retention-dialog'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'

type Identity = (typeof identityKeys)[number]
const identityLabels: Record<Identity, string> = {
  user_id: 'Пользователь',
  report_id: 'Отчёт',
  connection_id: 'Подключение',
}

function identityName(key: Identity, run: AdminRun) {
  if (key === 'user_id') return run.user_login
  if (key === 'report_id') return run.report_slug
  return run.connection_name
}

function Outcome({
  run,
}: {
  run: Pick<AdminRun, 'status' | 'error_class' | 'completeness'>
}) {
  const detail = run.error_class
    ? runErrors[run.error_class]
    : run.completeness
      ? runCompleteness[run.completeness]
      : null
  return (
    <div className="runs-outcome" data-message-key={outcomeKey(run)}>
      <span className="run-state" data-status={run.status}>
        <span className="run-dot" aria-hidden="true" />
        {runStates[run.status]}
      </span>
      {detail && <span>{detail}</span>}
    </div>
  )
}

function Options({ labels }: { labels: Record<string, string> }) {
  return Object.entries(labels).map(([value, label]) => (
    <option key={value} value={value}>
      {label}
    </option>
  ))
}

function RunFiltersForm({
  filters,
  apply,
  suffix = '',
}: {
  filters: RunFilters
  apply: (next: RunFilters) => void
  suffix?: string
}) {
  const [error, setError] = useState<{ field: string; text: string } | null>(
    null,
  )
  const id = (name: string) => `runs-${name}${suffix}`
  const invalid = (field: string) =>
    error?.field === field
      ? { 'aria-invalid': true, 'aria-describedby': id('error') }
      : {}
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const text = (name: string) => String(data.get(name) ?? '').trim()
    const next: RunFilters = {}
    for (const key of identityKeys) if (filters[key]) next[key] = filters[key]
    const trace = text('trace_id').toLowerCase()
    if (trace && !tracePattern.test(trace)) {
      setError({
        field: 'trace_id',
        text: 'Введите trace ID полностью: 32 шестнадцатеричных символа с дефисами.',
      })
      return
    }
    for (const key of ['started_from', 'started_to'] as const) {
      const control = form.elements.namedItem(key) as HTMLInputElement
      const value = text(key)
      if (control.validity.badInput) {
        setError({ field: key, text: 'Укажите дату и время полностью.' })
        return
      }
      if (!value) continue
      const instant = utcInstant(value)
      if (!instant) {
        setError({ field: key, text: 'Укажите дату и время полностью.' })
        return
      }
      // An untouched control keeps the exact instant the link carried: the
      // control shows whole seconds, the URL may hold microseconds.
      const original = filters[key]
      next[key] =
        original && instant === utcInstant(localInput(original))
          ? original
          : instant
    }
    if (
      next.started_from &&
      next.started_to &&
      instantKey(next.started_from)! > instantKey(next.started_to)!
    ) {
      setError({
        field: 'started_to',
        text: 'Конец периода раньше его начала.',
      })
      return
    }
    setError(null)
    const status = text('status')
    const errorClass = text('error_class')
    const completeness = text('completeness')
    if (status) next.status = status as RunFilters['status']
    if (errorClass) next.error_class = errorClass as RunFilters['error_class']
    if (completeness)
      next.completeness = completeness as RunFilters['completeness']
    if (trace) next.trace_id = trace
    apply(next)
  }
  const filtered = Object.keys(filters).length > 0
  return (
    <form className="users-filters runs-filters" onSubmit={submit} noValidate>
      <div className="field">
        <Label htmlFor={id('status')}>Состояние</Label>
        <select
          id={id('status')}
          name="status"
          defaultValue={filters.status ?? ''}
        >
          <option value="">Все состояния</option>
          <Options labels={runStates} />
        </select>
      </div>
      <div className="field">
        <Label htmlFor={id('error_class')}>Класс ошибки</Label>
        <select
          id={id('error_class')}
          name="error_class"
          defaultValue={filters.error_class ?? ''}
        >
          <option value="">Все классы</option>
          <Options labels={runErrors} />
        </select>
      </div>
      <div className="field">
        <Label htmlFor={id('completeness')}>Полнота результата</Label>
        <select
          id={id('completeness')}
          name="completeness"
          defaultValue={filters.completeness ?? ''}
        >
          <option value="">Любая</option>
          <Options labels={runCompleteness} />
        </select>
      </div>
      <div className="field runs-trace-field">
        <Label htmlFor={id('trace_id')}>Trace ID</Label>
        <Input
          id={id('trace_id')}
          name="trace_id"
          defaultValue={filters.trace_id ?? ''}
          maxLength={36}
          autoComplete="off"
          spellCheck={false}
          placeholder="00000000-0000-0000-0000-000000000000"
          {...invalid('trace_id')}
        />
      </div>
      <div className="field">
        <Label htmlFor={id('started_from')}>Начало с</Label>
        <Input
          id={id('started_from')}
          name="started_from"
          type="datetime-local"
          step={1}
          defaultValue={localInput(filters.started_from)}
          aria-describedby={
            error?.field === 'started_from' ? id('error') : id('time-hint')
          }
          aria-invalid={error?.field === 'started_from' || undefined}
        />
      </div>
      <div className="field">
        <Label htmlFor={id('started_to')}>Начало до</Label>
        <Input
          id={id('started_to')}
          name="started_to"
          type="datetime-local"
          step={1}
          defaultValue={localInput(filters.started_to)}
          aria-describedby={
            error?.field === 'started_to' ? id('error') : id('time-hint')
          }
          aria-invalid={error?.field === 'started_to' || undefined}
        />
      </div>
      <p className="field-hint runs-filters-note" id={id('time-hint')}>
        Время местное. Граница «до» не входит в период.
      </p>
      {error && (
        <p className="runs-filter-error" id={id('error')} role="alert">
          {error.text}
        </p>
      )}
      <div className="runs-filter-actions">
        <Button type="submit" variant="outline">
          Применить фильтры
        </Button>
        {filtered && (
          <Button type="button" variant="ghost" onClick={() => apply({})}>
            Сбросить фильтры
          </Button>
        )}
      </div>
    </form>
  )
}

export function AdminRunsPage({
  userId,
  filters,
  onNavigate,
}: {
  userId: string
  filters: RunFilters
  onNavigate: (next: RunFilters) => void
}) {
  const [selected, setSelected] = useState<AdminRun | null>(null)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const opener = useRef<HTMLElement | null>(null)
  const refreshButton = useRef<HTMLButtonElement>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)
  const focusList = useRef(false)
  const names = useRef(new Map<string, string>())
  const prefix = ['admin', 'runs', userId]
  const result = useQuery({
    queryKey: [...prefix, 'list', filters],
    queryFn: ({ signal }) => api.adminRuns(filters, signal),
    placeholderData: keepPreviousData,
  })
  // A page change or a removed filter takes away the pressed button: the new
  // rows start at their heading.
  useEffect(() => {
    if (!focusList.current || result.isPlaceholderData || !result.data) return
    focusList.current = false
    listHeading.current?.focus()
  }, [result.data, result.isPlaceholderData])
  const { cursor, ...scope } = filters
  const rows = result.data?.items ?? []
  // Names of the filtered objects come from the rows seen in this visit, so a
  // filter keeps its name when a narrower result is empty.
  for (const run of rows)
    for (const key of identityKeys) {
      const name = identityName(key, run)
      if (run[key] && name) names.current.set(`${key}:${run[key]}`, name)
    }
  const chips = identityKeys.flatMap((key) => {
    const value = filters[key]
    if (!value) return []
    const name = names.current.get(`${key}:${value}`) ?? `№ ${value}`
    return [{ key, label: `${identityLabels[key]}: ${name}` }]
  })
  function apply(next: RunFilters, toList = false) {
    focusList.current = toList
    setFiltersOpen(false)
    setSelected(null)
    onNavigate(next)
  }
  function restoreFocus(event: Event) {
    event.preventDefault()
    ;(opener.current?.isConnected
      ? opener.current
      : refreshButton.current
    )?.focus()
  }
  const formKey = JSON.stringify(scope)
  return (
    <div className="users-page runs-page">
      <AdminNavigation />
      <div className="catalog-heading">
        <div className="page-heading">
          <span className="eyebrow">АДМИНИСТРИРОВАНИЕ</span>
          <h1>Журнал запусков</h1>
          <p className="muted">
            Просмотры, предпросмотры, переходы и выгрузки всех пользователей.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <RetentionDialog userId={userId} />
          <Button
            ref={refreshButton}
            variant="outline"
            onClick={() => void result.refetch()}
          >
            <RefreshCw size={16} aria-hidden="true" />
            Обновить журнал
          </Button>
        </div>
      </div>
      <div className="users-filters-wide">
        <RunFiltersForm key={formKey} filters={scope} apply={apply} />
      </div>
      <div className="users-filters-narrow">
        <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
          <SheetTrigger asChild>
            <Button variant="outline">
              <SlidersHorizontal size={16} aria-hidden="true" />
              Фильтры
            </Button>
          </SheetTrigger>
          <SheetContent className="users-filter-sheet">
            <SheetHeader>
              <SheetTitle>Фильтры журнала</SheetTitle>
              <SheetDescription>
                Отберите запуски по состоянию, ошибке, trace ID и времени.
              </SheetDescription>
            </SheetHeader>
            <RunFiltersForm
              key={formKey}
              filters={scope}
              apply={apply}
              suffix="-mobile"
            />
          </SheetContent>
        </Sheet>
      </div>
      {chips.length > 0 && (
        <div className="runs-scope" role="group" aria-label="Отбор по объектам">
          {chips.map(({ key, label }) => (
            <Button
              key={key}
              size="sm"
              variant="secondary"
              aria-label={`Убрать фильтр «${label}»`}
              onClick={() => {
                const next = { ...scope }
                delete next[key]
                apply(next, true)
              }}
            >
              {label}
              <X size={14} aria-hidden="true" />
            </Button>
          ))}
        </div>
      )}
      {result.isPending && <p role="status">Загрузка журнала…</p>}
      {result.error && (
        <div className="users-feedback">
          <StatusMessage error={result.error} />
          <div className="users-pagination">
            <Button variant="outline" onClick={() => void result.refetch()}>
              Повторить загрузку
            </Button>
            {cursor && (
              <Button variant="ghost" onClick={() => apply(scope, true)}>
                В начало списка
              </Button>
            )}
          </div>
        </div>
      )}
      {result.data && !result.error && (
        <>
          <div className="users-list-heading">
            <h2 ref={listHeading} tabIndex={-1} className="runs-list-title">
              <Activity size={17} aria-hidden="true" />
              Запуски
            </h2>
            <span className="muted">На странице: {rows.length}</span>
          </div>
          {rows.length === 0 ? (
            <div
              className="users-empty"
              role="status"
              data-message-key="admin.empty"
            >
              <Activity size={28} aria-hidden="true" />
              <strong>Записей с такими фильтрами нет.</strong>
              <p className="muted">Измените или сбросьте фильтры.</p>
            </div>
          ) : (
            <div
              className="catalog-table-scroll users-table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Журнал запусков с горизонтальной прокруткой"
              aria-busy={result.isFetching}
            >
              <table className="catalog-table runs-table" aria-label="Запуски">
                <thead>
                  <tr>
                    <th scope="col">Запуск</th>
                    <th scope="col">Начало</th>
                    <th scope="col">Пользователь</th>
                    <th scope="col">Отчёт</th>
                    <th scope="col">Подключение</th>
                    <th scope="col">Результат</th>
                    <th scope="col">Объём</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((run) => (
                    <tr key={run.trace_id}>
                      <td>
                        <Button
                          variant="link"
                          className="runs-trace"
                          aria-label={`Подробнее о запуске ${run.trace_id}`}
                          onClick={() => {
                            opener.current =
                              document.activeElement as HTMLElement
                            setSelected(run)
                          }}
                        >
                          <code>{run.trace_id.slice(0, 8)}</code>
                        </Button>
                        <p className="muted">{runKinds[run.kind]}</p>
                      </td>
                      <td>
                        {localTime(run.started_at)}
                        <p className="muted">{duration(run.duration_ms)}</p>
                      </td>
                      <td>{run.user_login ?? `№ ${run.user_id}`}</td>
                      <td>{run.report_slug ?? '—'}</td>
                      <td>{run.connection_name ?? '—'}</td>
                      <td>
                        <Outcome run={run} />
                      </td>
                      <td>
                        {rowCount(run.row_count)}
                        <p className="muted">{size(run.byte_count)}</p>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="users-pagination">
            {cursor && (
              <Button variant="outline" onClick={() => apply(scope, true)}>
                В начало списка
              </Button>
            )}
            {result.data.next_cursor && (
              <Button
                variant="outline"
                onClick={() =>
                  apply({ ...scope, cursor: result.data!.next_cursor! }, true)
                }
              >
                Следующая страница
              </Button>
            )}
          </div>
        </>
      )}
      {selected && (
        <RunDetail
          key={selected.trace_id}
          run={selected}
          prefix={prefix}
          filters={scope}
          close={() => setSelected(null)}
          pivot={(next) => {
            opener.current = null
            apply({ ...scope, ...next }, true)
          }}
          restoreFocus={restoreFocus}
        />
      )}
    </div>
  )
}

function RunDetail({
  run,
  prefix,
  filters,
  close,
  pivot,
  restoreFocus,
}: {
  run: AdminRun
  prefix: string[]
  filters: RunFilters
  close: () => void
  pivot: (next: RunFilters) => void
  restoreFocus: (event: Event) => void
}) {
  const result = useQuery({
    queryKey: [...prefix, 'detail', run.trace_id],
    queryFn: ({ signal }) => api.adminRun(run.trace_id, signal),
  })
  const current = result.data ? { ...run, ...result.data } : null
  const links = current
    ? (
        [
          ['user_id', current.user_id, 'Запуски пользователя'],
          ['report_id', current.report_id, 'Запуски отчёта'],
          ['connection_id', current.connection_id, 'Запуски подключения'],
          ['trace_id', current.trace_id, 'Только этот запуск'],
        ] as const
      ).flatMap(([key, value, label]) =>
        value !== null && filters[key] !== value ? [{ key, value, label }] : [],
      )
    : []
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <SheetContent
        className="connection-sheet runs-sheet"
        onCloseAutoFocus={restoreFocus}
      >
        <SheetHeader>
          <SheetTitle>{`Запуск ${run.trace_id.slice(0, 8)}`}</SheetTitle>
          <SheetDescription>
            {`${runKinds[run.kind]}, начало ${localTime(run.started_at)}`}
          </SheetDescription>
        </SheetHeader>
        <div className="connection-detail-body">
          {result.isPending && <p role="status">Загрузка запуска…</p>}
          {result.error && (
            <>
              <StatusMessage error={result.error} />
              <Button variant="outline" onClick={() => void result.refetch()}>
                Повторить загрузку
              </Button>
            </>
          )}
          {current && !result.error && (
            <>
              <div className="runs-detail-outcome">
                <Outcome run={current} />
                {current.status === 'running' && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => void result.refetch()}
                  >
                    Обновить состояние
                  </Button>
                )}
              </div>
              <dl className="runs-facts">
                <div className="runs-fact-wide">
                  <dt>Trace ID</dt>
                  <dd>
                    <code>{current.trace_id}</code>
                  </dd>
                </div>
                <div>
                  <dt>Вид запуска</dt>
                  <dd>{runKinds[current.kind]}</dd>
                </div>
                <div>
                  <dt>Пользователь</dt>
                  <dd>
                    {current.user_login ?? '—'}
                    <span className="muted">{` № ${current.user_id}`}</span>
                  </dd>
                </div>
                <div>
                  <dt>Отчёт</dt>
                  <dd>{current.report_slug ?? '—'}</dd>
                </div>
                <div>
                  <dt>{current.draft_id ? 'Черновик' : 'Ревизия'}</dt>
                  <dd>
                    {current.draft_id
                      ? `№ ${current.draft_id}`
                      : current.revision_id
                        ? `№ ${current.revision_id}`
                        : '—'}
                  </dd>
                </div>
                <div>
                  <dt>Подключение</dt>
                  <dd>{current.connection_name ?? '—'}</dd>
                </div>
                <div>
                  <dt>Длительность</dt>
                  <dd>{duration(current.duration_ms)}</dd>
                </div>
                <div>
                  <dt>Начало</dt>
                  <dd>
                    {localTime(current.started_at)}
                    <span className="muted runs-utc">
                      {`UTC ${current.started_at}`}
                    </span>
                  </dd>
                </div>
                <div>
                  <dt>Окончание</dt>
                  <dd>
                    {localTime(current.finished_at)}
                    {current.finished_at && (
                      <span className="muted runs-utc">
                        {`UTC ${current.finished_at}`}
                      </span>
                    )}
                  </dd>
                </div>
                <div>
                  <dt>Срок выполнения</dt>
                  <dd>{localTime(current.deadline_at)}</dd>
                </div>
                <div>
                  <dt>Строк и объём</dt>
                  <dd>
                    {`${rowCount(current.row_count)}, ${size(current.byte_count)}`}
                  </dd>
                </div>
                <div className="runs-fact-wide">
                  <dt>Хеш SQL</dt>
                  <dd>
                    <code>{current.sql_hash ?? '—'}</code>
                  </dd>
                </div>
                <div className="runs-fact-wide">
                  <dt>Отпечаток схемы</dt>
                  <dd>
                    <code>{current.schema_fingerprint_seen ?? '—'}</code>
                  </dd>
                </div>
              </dl>
              {links.length > 0 && (
                <section
                  className="connection-section"
                  aria-label="Связанные запуски"
                >
                  <h2>Показать в журнале</h2>
                  <div className="connection-actions">
                    {links.map(({ key, value, label }) => (
                      <Button
                        key={key}
                        variant="outline"
                        onClick={() => {
                          const next: RunFilters = {}
                          next[key] = value
                          pivot(next)
                        }}
                      >
                        {label}
                      </Button>
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}
