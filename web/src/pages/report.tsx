import {
  Fragment,
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react'
import { useQueries } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, ChartColumn, Play, Table2 } from 'lucide-react'
import { api, type ReportView } from '@/api/client'
import type { RowLink, Scalar } from '@/api/report-types'
import {
  drillSearch,
  encodeState,
  frameSearch,
  maxDepth,
  paramsValid,
  searchFits,
  wireValid,
  type PathFrame,
  type ReportSearch,
} from '@/lib/report-state'
import { FormError } from '@/lib/messages'
import {
  readRun,
  type DataRow,
  type GridResult,
  type RunResult,
} from '@/lib/report-data'
import { ReportGrid } from '@/components/report-grid'
import { ReportExport } from '@/components/report-export'
import { StatusMessage } from '@/components/status-message'
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@/components/ui/breadcrumb'
import { Button } from '@/components/ui/button'
import {
  ParameterFields,
  displayParameter,
  parameterWire,
} from '@/components/parameter-fields'

const ReportChart = lazy(() =>
  import('@/components/report-chart').then((module) => ({
    default: module.ReportChart,
  })),
)
// A drill asks for what the target grid asks first: its opening block.
const drillPage = 100

function Trail({
  path,
  title,
  userId,
}: {
  path: PathFrame[]
  title: string
  userId: string
}) {
  // The frames carry slugs only; the titles come from the reports the route
  // loader has already read under the same keys.
  const titles = useQueries({
    queries: path.map((frame) => ({
      queryKey: ['report', userId, frame.slug],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api.report(frame.slug, signal),
      staleTime: Infinity,
      select: (view: ReportView) => view.report.title,
    })),
  })
  return (
    <Breadcrumb aria-label="Путь переходов" className="report-trail">
      <BreadcrumbList>
        <BreadcrumbItem>
          <BreadcrumbLink asChild>
            <Link to="/">Каталог</Link>
          </BreadcrumbLink>
        </BreadcrumbItem>
        {path.map((frame, index) => (
          <Fragment key={index}>
            <BreadcrumbSeparator />
            <BreadcrumbItem>
              <BreadcrumbLink asChild>
                <Link
                  to="/r/$slug"
                  params={{ slug: frame.slug }}
                  search={frameSearch(path, index)}
                >
                  {titles[index]?.data ?? frame.slug}
                </Link>
              </BreadcrumbLink>
            </BreadcrumbItem>
          </Fragment>
        ))}
        <BreadcrumbSeparator />
        <BreadcrumbItem>
          <BreadcrumbPage>{title}</BreadcrumbPage>
        </BreadcrumbItem>
      </BreadcrumbList>
    </Breadcrumb>
  )
}

export function ReportPage({
  view,
  search,
  userId,
  onNavigate,
  onDrill,
}: {
  view: ReportView
  search: ReportSearch
  userId: string
  onNavigate: (search: ReportSearch, replace?: boolean) => void
  onDrill: (
    slug: string,
    search: ReportSearch,
    block: RunResult,
  ) => Promise<void>
}) {
  const { report, revision } = view
  const parameters = [...(revision?.parameters ?? [])].sort(
    (a, b) => a.position - b.position,
  )
  const paramsKey = encodeState(search.params ?? {})
  const identity = `${revision?.revision_id}:${paramsKey}:${encodeState(search.sort ?? null)}`
  function fields() {
    return Object.fromEntries(
      parameters.map((parameter) => [
        parameter.name,
        displayParameter(
          parameter,
          Object.hasOwn(search.params ?? {}, parameter.name)
            ? search.params![parameter.name]!
            : parameter.default_value,
        ),
      ]),
    )
  }
  const [draft, setDraft] = useState(fields)
  const [formError, setFormError] = useState<unknown>(null)
  const [runError, setRunError] = useState<unknown>(null)
  const [result, setResult] = useState<GridResult | null>(null)
  const [chartRows, setChartRows] = useState<DataRow[]>([])
  const [showChart, setShowChart] = useState(
    revision?.visualization === 'chart',
  )
  const columns = useMemo(
    () =>
      (revision?.columns ?? [])
        .filter((column) => column.visible)
        .sort((a, b) => a.position - b.position),
    [revision],
  )
  const [execution, setExecution] = useState(0)
  const [drilling, setDrilling] = useState(false)
  const [drillError, setDrillError] = useState<unknown>(null)
  const drillRun = useRef<AbortController | null>(null)
  const depth = search.path?.length ?? 0
  // A drill into the same report with the same state is still another frame.
  const frame = `${identity}:${depth}`
  const [shown, setShown] = useState(frame)
  // What a frame has shown is dropped before the next one renders: the grid
  // of a drill target answers at once, with the page the drill has brought.
  if (shown !== frame) {
    setShown(frame)
    setRunError(null)
    setResult(null)
    setChartRows([])
    setDrilling(false)
    setDrillError(null)
  }
  const current = useRef(search)
  current.current = search
  const leaving = useRef(false)
  // The router builds a location against the one it is loading. Once a drill
  // navigates, a late sort or scroll of the grid that is still on screen
  // would be written into the URL of the target, so the frame is frozen.
  function update(next: ReportSearch, replace?: boolean) {
    if (!leaving.current) onNavigate(next, replace)
  }
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
    setShowChart(revision?.visualization === 'chart')
  }, [report.report_id, depth])
  useEffect(() => {
    setDraft(fields())
    setFormError(null)
  }, [paramsKey, report.report_id])
  // A drill belongs to the frame it was started from.
  useEffect(
    () => () => {
      drillRun.current?.abort()
      drillRun.current = null
      leaving.current = false
    },
    [frame],
  )

  function follow(row: DataRow, link: RowLink) {
    if (!revision || drillRun.current) return
    const params = link.params
    if (depth >= maxDepth) {
      setDrillError(new FormError('report.drill_depth_limit'))
      return
    }
    if (!paramsValid(params)) {
      setDrillError(new FormError('run.invalid_parameter'))
      return
    }
    if (!searchFits(drillSearch(search, report.slug, params))) {
      setDrillError(new FormError('report.drill_state_limit'))
      return
    }
    // The row goes back as the server has disclosed it: sensitive and clipped
    // cells are left out, and no link that is offered depends on them.
    const values: Record<string, unknown> = {}
    columns.forEach((column, index) => {
      if (column.sensitivity === 'none' && !row.truncated_cells.includes(index))
        values[column.name] = row.values[index]
    })
    const controller = new AbortController()
    drillRun.current = controller
    setDrillError(null)
    setDrilling(true)
    void (async () => {
      try {
        const block = await readRun(
          await api.drill(
            report.slug,
            {
              source_revision_id: revision.revision_id,
              link_id: link.revision_link_id,
              values,
              offset: 0,
              page_size: drillPage,
            },
            controller.signal,
          ),
          0,
          drillPage,
          undefined,
          false,
        )
        if (controller.signal.aborted) return
        // The frame is left as it is now: the grid may have been scrolled
        // while the target was running.
        const next = drillSearch(current.current, report.slug, params)
        if (!searchFits(next)) throw new FormError('report.drill_state_limit')
        leaving.current = true
        try {
          await onDrill(link.target_slug, next, block)
        } finally {
          leaving.current = false
        }
      } catch (error) {
        if (controller.signal.aborted) return
        setDrillError(error)
      }
      if (drillRun.current === controller) {
        drillRun.current = null
        setDrilling(false)
      }
    })()
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (leaving.current) return
    const params: Record<string, Scalar> = {}
    for (const parameter of parameters) {
      const value = draft[parameter.name] ?? ''
      const wire = parameterWire(parameter, value)
      if (
        !wireValid(parameter, wire) ||
        (wire !== null &&
          parameter.allowed_values &&
          !parameter.allowed_values.includes(wire))
      ) {
        setFormError(new FormError('run.invalid_parameter', parameter.name))
        return
      }
      if (wire !== parameter.default_value) params[parameter.name] = wire
    }
    setFormError(null)
    setRunError(null)
    setResult(null)
    setChartRows([])
    if (encodeState(params) === paramsKey && !(search.offset ?? 0))
      setExecution((value) => value + 1)
    update({
      ...search,
      params: Object.keys(params).length ? params : undefined,
      offset: undefined,
    })
  }

  const ready = parameters.every(
    (parameter) =>
      !parameter.required ||
      parameter.default_value !== null ||
      Object.hasOwn(search.params ?? {}, parameter.name),
  )
  return (
    <div className="report-page">
      <div className="report-heading">
        <div>
          {search.path?.length ? (
            <Trail path={search.path} title={report.title} userId={userId} />
          ) : (
            <Link to="/" className="report-back">
              <ArrowLeft size={15} aria-hidden="true" />
              Каталог
            </Link>
          )}
          <span className="eyebrow">{report.folder || 'ОТЧЁТ'}</span>
          <h1 ref={heading} tabIndex={-1}>
            {report.title}
          </h1>
          {report.description && <p className="muted">{report.description}</p>}
        </div>
        {revision && (
          <span className="report-revision">
            Ревизия {revision.revision_no}
          </span>
        )}
      </div>
      {!revision ? (
        <div
          role="alert"
          data-message-key="run.denied"
          className="report-feedback"
        >
          Отчёт не опубликован. Запуск доступен после публикации.
        </div>
      ) : (
        <>
          <form
            className="report-parameters"
            onSubmit={submit}
            noValidate
            aria-label="Параметры отчёта"
          >
            <ParameterFields
              parameters={parameters}
              values={draft}
              onChange={(name, value) =>
                setDraft((current) => ({ ...current, [name]: value }))
              }
            />
            <Button type="submit">
              <Play size={15} aria-hidden="true" />
              Выполнить
            </Button>
          </form>
          {formError !== null && <StatusMessage error={formError} />}
          {report.capabilities.can_export && revision.export_allowed && (
            <ReportExport
              key={frame}
              view={view}
              search={search}
              ready={ready}
            />
          )}
          {revision.chart_config && (
            <div
              className="report-view-switch"
              role="group"
              aria-label="Вид отчёта"
            >
              <Button
                type="button"
                variant={showChart ? 'outline' : 'secondary'}
                aria-pressed={!showChart}
                onClick={() => setShowChart(false)}
              >
                <Table2 size={15} aria-hidden="true" />
                Таблица
              </Button>
              <Button
                type="button"
                variant={showChart ? 'secondary' : 'outline'}
                aria-pressed={showChart}
                onClick={() => setShowChart(true)}
              >
                <ChartColumn size={15} aria-hidden="true" />
                График
              </Button>
            </div>
          )}
          {showChart &&
            revision.chart_config &&
            ready &&
            runError === null &&
            result && (
              <Suspense fallback={<p role="status">Подготовка графика…</p>}>
                <ReportChart
                  config={revision.chart_config}
                  columns={columns}
                  rows={chartRows}
                  partial={
                    !result.terminal ||
                    result.completeness === 'truncated' ||
                    (search.offset ?? 0) > 0 ||
                    chartRows.some((row) => row.truncated_cells.length > 0)
                  }
                />
              </Suspense>
            )}
          <div className="report-table-heading">
            <h2>
              <Table2 size={17} aria-hidden="true" />
              Таблица
            </h2>
            <span className="muted">Серверная подгрузка</span>
          </div>
          {drillError !== null && <StatusMessage error={drillError} />}
          {runError !== null ? (
            <div className="report-feedback">
              <StatusMessage error={runError} />
              <Button
                variant="outline"
                onClick={() => {
                  setRunError(null)
                  setResult(null)
                  setChartRows([])
                  setExecution((value) => value + 1)
                }}
              >
                Повторить
              </Button>
            </div>
          ) : !ready ? (
            <p role="status" className="report-feedback">
              Заполните обязательные параметры и нажмите «Выполнить».
            </p>
          ) : (
            <ReportGrid
              key={`${frame}:${execution}`}
              slug={report.slug}
              revision={revision}
              search={search}
              onSort={(sort) => {
                setRunError(null)
                setResult(null)
                setChartRows([])
                update({
                  ...search,
                  sort: sort.length ? sort : undefined,
                  offset: undefined,
                })
              }}
              onOffset={(offset) =>
                update({ ...search, offset: offset || undefined }, true)
              }
              onResult={(value) => {
                if (revision.chart_config)
                  setChartRows((current) => {
                    const loaded = new Map(
                      current.map((row) => [row.index, row]),
                    )
                    for (const row of value.rows) loaded.set(row.index, row)
                    return [...loaded.values()].sort(
                      (a, b) => a.index - b.index,
                    )
                  })
                setResult((current) =>
                  !current || value.end >= current.end
                    ? value
                    : { ...current, loadedCount: value.loadedCount },
                )
              }}
              onError={setRunError}
              onDrill={follow}
            />
          )}
          <div className="report-run-status" role="status" aria-live="polite">
            {drilling && <span>Выполняется переход…</span>}
            {result?.completeness === 'complete_empty' ? (
              <span data-message-key="run.empty">
                Ничего не найдено по заданным параметрам.
              </span>
            ) : result ? (
              <>
                <span>
                  Загружено {result.loadedCount} строк
                  {result.terminal ? '' : ' · Итог ещё неизвестен'}
                </span>
                {result.completeness === 'truncated' ||
                result.reasons.includes('cell_cap') ? (
                  <span data-message-key="run.truncated">
                    {result.reasons.includes('row_cap')
                      ? 'Показана не вся выборка: достигнут лимит строк.'
                      : result.reasons.includes('cell_cap')
                        ? 'Показана не вся выборка: достигнут лимит ячейки.'
                        : 'Загружена часть выборки; продолжение — при прокрутке.'}
                  </span>
                ) : null}
              </>
            ) : ready && runError === null ? (
              <span>Загрузка данных…</span>
            ) : null}
          </div>
          {result && (
            <div className="report-trace">
              <span>{result.duration} мс</span>
              <span>
                Код запроса: <code>{result.traceId}</code>
              </span>
            </div>
          )}
        </>
      )}
    </div>
  )
}
