import {
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, ChartColumn, Play, Table2 } from 'lucide-react'
import type { ReportView } from '@/api/client'
import type { Parameter, Scalar } from '@/api/report-types'
import { encodeState, wireValid, type ReportSearch } from '@/lib/report-state'
import { FormError } from '@/lib/messages'
import type { DataRow, GridResult } from '@/lib/report-data'
import { ReportGrid } from '@/components/report-grid'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const ReportChart = lazy(() =>
  import('@/components/report-chart').then((module) => ({
    default: module.ReportChart,
  })),
)

function display(parameter: Parameter, value: Scalar) {
  return value === null
    ? ''
    : parameter.allowed_values
      ? JSON.stringify(value)
      : String(value)
}

export function ReportPage({
  view,
  search,
  onNavigate,
}: {
  view: ReportView
  search: ReportSearch
  onNavigate: (search: ReportSearch, replace?: boolean) => void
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
        display(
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
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
    setShowChart(revision?.visualization === 'chart')
  }, [report.report_id])
  useEffect(() => {
    setDraft(fields())
    setFormError(null)
  }, [paramsKey, report.report_id])
  useEffect(() => {
    setRunError(null)
    setResult(null)
    setChartRows([])
  }, [identity])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const params: Record<string, Scalar> = {}
    for (const parameter of parameters) {
      const value = draft[parameter.name] ?? ''
      let wire: Scalar
      if (value === '' && !parameter.required) wire = null
      else if (parameter.allowed_values)
        wire = value === '' ? null : (JSON.parse(value) as Scalar)
      else if (parameter.pg_type === 'boolean')
        wire = value === 'true' ? true : value === 'false' ? false : null
      else if (
        parameter.pg_type === 'smallint' ||
        parameter.pg_type === 'integer'
      )
        wire = value === '' ? null : Number(value)
      else wire = value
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
    onNavigate({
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
          <Link to="/" className="report-back">
            <ArrowLeft size={15} aria-hidden="true" />
            Каталог
          </Link>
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
            <div className="report-fields">
              {parameters.map((parameter) => {
                const id = `parameter-${parameter.name}`
                const common = {
                  id,
                  name: parameter.name,
                  value: draft[parameter.name] ?? '',
                  'aria-required': parameter.required,
                  onChange: (
                    event: React.ChangeEvent<
                      HTMLInputElement | HTMLSelectElement
                    >,
                  ) =>
                    setDraft((current) => ({
                      ...current,
                      [parameter.name]: event.target.value,
                    })),
                }
                return (
                  <div className="report-field" key={parameter.name}>
                    <Label htmlFor={id}>{parameter.name}</Label>
                    {parameter.allowed_values ? (
                      <select {...common}>
                        <option value="">Не задано</option>
                        {parameter.allowed_values
                          .filter((value) => value !== null)
                          .map((value) => (
                            <option
                              key={JSON.stringify(value)}
                              value={JSON.stringify(value)}
                            >
                              {String(value)}
                            </option>
                          ))}
                      </select>
                    ) : parameter.pg_type === 'boolean' ? (
                      <select {...common}>
                        <option value="">Не задано</option>
                        <option value="true">Да</option>
                        <option value="false">Нет</option>
                      </select>
                    ) : (
                      <Input
                        {...common}
                        type={
                          parameter.ui_type === 'date'
                            ? 'date'
                            : parameter.pg_type === 'integer' ||
                                parameter.pg_type === 'smallint'
                              ? 'number'
                              : 'text'
                        }
                        inputMode={
                          parameter.pg_type === 'numeric' ||
                          parameter.pg_type === 'bigint'
                            ? 'decimal'
                            : undefined
                        }
                        placeholder={
                          parameter.ui_type === 'datetime'
                            ? '2026-09-30T12:00:00Z'
                            : undefined
                        }
                      />
                    )}
                  </div>
                )
              })}
              {!parameters.length && (
                <p className="muted">Отчёт без параметров</p>
              )}
            </div>
            <Button type="submit">
              <Play size={15} aria-hidden="true" />
              Выполнить
            </Button>
          </form>
          {formError !== null && <StatusMessage error={formError} />}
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
              key={`${identity}:${execution}`}
              slug={report.slug}
              revision={revision}
              search={search}
              onSort={(sort) => {
                setRunError(null)
                setResult(null)
                setChartRows([])
                onNavigate({
                  ...search,
                  sort: sort.length ? sort : undefined,
                  offset: undefined,
                })
              }}
              onOffset={(offset) =>
                onNavigate({ ...search, offset: offset || undefined }, true)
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
            />
          )}
          <div className="report-run-status" role="status" aria-live="polite">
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
