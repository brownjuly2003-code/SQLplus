import type { ChartConfig, ColumnFormat, Column } from '@/api/report-types'
import type { RunResult } from '@/lib/report-data'
import {
  budgetKeys,
  chartColumns,
  chartError,
  emptyChart,
  formatKinds,
  type Presentation,
  type PresentationError,
} from '@/lib/authoring-presentation'
import { ReportChart } from './report-chart'
import { PreviewResult } from './preview-result'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Label } from './ui/label'

type Props = {
  value: Presentation
  onChange: (value: Presentation) => void
  error: PresentationError | null
}
function field(id: string, error: PresentationError | null) {
  return {
    id,
    'aria-invalid': error?.id === id,
    'aria-describedby': error?.id === id ? 'presentation-error' : undefined,
  }
}
export function PresentationFieldError({
  error,
  tab,
}: {
  error: PresentationError | null
  tab: string
}) {
  return error?.tab === tab ? (
    <p id="presentation-error" role="alert" className="text-sm">
      {error.reason}
    </p>
  ) : null
}
const formatLabels: Record<ColumnFormat['kind'], string> = {
  plain: 'Обычный',
  text: 'Текст',
  number: 'Число',
  percent: 'Процент',
  date: 'Дата',
  datetime: 'Дата и время',
  boolean: 'Да / нет',
}
export function ColumnsEditor({
  value,
  onChange,
  error,
  triggers = [],
}: Props & { triggers?: string[] }) {
  const columns = value.columns
  const sort = value.sort_contract ?? []
  function update(
    index: number,
    changes: Partial<Presentation['columns'][number]>,
  ) {
    const next = columns.map((c, n) => (n === index ? { ...c, ...changes } : c))
    onChange({
      ...value,
      columns: next,
      sort_contract:
        value.sort_contract?.map((item) => ({
          ...item,
          tie_breaker:
            item.tie_breaker &&
            !!next.find((c) => c.name === item.column)?.is_key,
        })) ?? null,
    })
  }
  function updateSort(index: number, changes: Partial<(typeof sort)[number]>) {
    onChange({
      ...value,
      sort_contract: sort.map((item, n) =>
        n === index ? { ...item, ...changes } : item,
      ),
    })
  }
  function move(index: number, step: number) {
    const next = [...sort]
    ;[next[index], next[index + step]] = [next[index + step]!, next[index]!]
    onChange({ ...value, sort_contract: next })
  }
  return (
    <div className="space-y-6 min-w-0">
      <h2>Колонки</h2>
      <PresentationFieldError error={error} tab="columns" />
      <p className="muted text-sm">
        Имена, типы и порядок получены из предпросмотра. Триггеры ссылок
        определяются связями во вкладке «Связи».
      </p>
      <div
        className="author-columns-scroll"
        role="region"
        aria-label="Метаданные колонок"
        tabIndex={0}
      >
        <table className="author-columns-table">
          <caption className="sr-only">
            Захваченные колонки в порядке результата SQL
          </caption>
          <thead>
            <tr>
              {[
                'Имя / тип',
                'Подпись',
                'Формат',
                'Видимая',
                'Сортировка',
                'Ключ',
                'Чувствительность',
                'Триггер ссылки',
              ].map((label) => (
                <th key={label} scope="col">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {columns.map((column, index) => {
              const prefix = `column-${index}`
              return (
                <tr key={column.name}>
                  <th scope="row">
                    <code>{column.name}</code>
                    <span className="author-column-type">{column.pg_type}</span>
                  </th>
                  <td>
                    <Label className="sr-only" htmlFor={`${prefix}-label`}>
                      Подпись
                    </Label>
                    <Input
                      {...field(`${prefix}-label`, error)}
                      value={column.label}
                      onChange={(e) => update(index, { label: e.target.value })}
                    />
                  </td>
                  <td>
                    <Label className="sr-only" htmlFor={`${prefix}-format`}>
                      Формат
                    </Label>
                    <select
                      {...field(`${prefix}-format`, error)}
                      className="author-select"
                      value={column.format?.kind ?? ''}
                      onChange={(e) => {
                        const kind = e.target.value as ColumnFormat['kind'] | ''
                        update(index, {
                          format:
                            kind === ''
                              ? null
                              : kind === 'number' || kind === 'percent'
                                ? { kind, decimals: 2 }
                                : { kind },
                        })
                      }}
                    >
                      <option value="">Нет</option>
                      {formatKinds(column.pg_type).map((kind) => (
                        <option key={kind} value={kind}>
                          {formatLabels[kind]}
                        </option>
                      ))}
                    </select>
                    {(column.format?.kind === 'number' ||
                      column.format?.kind === 'percent') && (
                      <div className="mt-2">
                        <Label
                          htmlFor={`${prefix}-decimals`}
                          className="text-xs"
                        >
                          Десятичные знаки
                        </Label>
                        <select
                          {...field(`${prefix}-decimals`, error)}
                          className="author-select"
                          value={column.format.decimals}
                          onChange={(e) =>
                            update(index, {
                              format: {
                                kind: column.format!.kind as
                                  | 'number'
                                  | 'percent',
                                decimals: Number(e.target.value),
                              },
                            })
                          }
                        >
                          {[0, 1, 2, 3, 4, 5, 6].map((decimals) => (
                            <option key={decimals} value={decimals}>
                              {decimals}
                            </option>
                          ))}
                        </select>
                      </div>
                    )}
                  </td>
                  {(
                    [
                      ['visible', 'Видимая'],
                      ['sortable', 'Сортировка'],
                      ['is_key', 'Ключ'],
                    ] as const
                  ).map(([key, label]) => (
                    <td key={key} className="author-column-check">
                      <label>
                        <span className="sr-only">{label}</span>
                        <input
                          id={`${prefix}-${key}`}
                          type="checkbox"
                          checked={column[key]}
                          onChange={(e) =>
                            update(index, { [key]: e.target.checked })
                          }
                        />
                      </label>
                    </td>
                  ))}
                  <td>
                    <Label
                      className="sr-only"
                      htmlFor={`${prefix}-sensitivity`}
                    >
                      Чувствительность
                    </Label>
                    <select
                      {...field(`${prefix}-sensitivity`, error)}
                      className="author-select"
                      value={column.sensitivity}
                      onChange={(e) =>
                        update(index, { sensitivity: e.target.value })
                      }
                    >
                      <option value="none">Нет</option>
                      <option value="pii">Персональные (pii)</option>
                      <option value="secret">Секретные (secret)</option>
                    </select>
                  </td>
                  <td className="author-column-check">
                    <label>
                      <span className="sr-only">Триггер ссылки</span>
                      <input
                        type="checkbox"
                        checked={triggers.includes(column.name)}
                        disabled
                        readOnly
                      />
                    </label>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <section aria-label="Контракт сортировки" className="space-y-4">
        <div className="flex flex-wrap justify-between items-center gap-3">
          <h2>Контракт сортировки</h2>
          <Button
            id="sort-add"
            variant="outline"
            disabled={
              !columns.some(
                (c) =>
                  c.sortable && !sort.some((item) => item.column === c.name),
              )
            }
            onClick={() => {
              const column = columns.find(
                (c) =>
                  c.sortable && !sort.some((item) => item.column === c.name),
              )
              if (column)
                onChange({
                  ...value,
                  sort_contract: [
                    ...sort,
                    {
                      column: column.name,
                      direction: 'asc',
                      nulls: 'last',
                      tie_breaker: false,
                    },
                  ],
                })
            }}
          >
            Добавить сортировку
          </Button>
        </div>
        {!sort.some((item) => item.tie_breaker) && (
          <p
            role="note"
            className="rounded-md border bg-secondary p-3 text-secondary-foreground"
          >
            без tie-breaker отчёт нельзя запечатать
          </p>
        )}
        {sort.map((item, index) => (
          <fieldset
            key={index}
            className="rounded-md border bg-card p-3 space-y-3"
          >
            <legend className="px-1 text-sm font-medium">
              Сортировка {index + 1}
            </legend>
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <Label htmlFor={`sort-${index}-column`}>Колонка</Label>
                <select
                  {...field(`sort-${index}-column`, error)}
                  className="author-select"
                  value={item.column}
                  onChange={(e) =>
                    updateSort(index, {
                      column: e.target.value,
                      tie_breaker:
                        item.tie_breaker &&
                        !!columns.find((c) => c.name === e.target.value)
                          ?.is_key,
                    })
                  }
                >
                  {columns
                    .filter(
                      (c) =>
                        c.name === item.column ||
                        (c.sortable && !sort.some((s) => s.column === c.name)),
                    )
                    .map((c) => (
                      <option key={c.name} value={c.name}>
                        {c.name}
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <Label htmlFor={`sort-${index}-direction`}>Направление</Label>
                <select
                  id={`sort-${index}-direction`}
                  className="author-select"
                  value={item.direction}
                  onChange={(e) =>
                    updateSort(index, { direction: e.target.value })
                  }
                >
                  <option value="asc">По возрастанию</option>
                  <option value="desc">По убыванию</option>
                </select>
              </div>
              <div>
                <Label htmlFor={`sort-${index}-nulls`}>NULL</Label>
                <select
                  id={`sort-${index}-nulls`}
                  className="author-select"
                  value={item.nulls}
                  onChange={(e) => updateSort(index, { nulls: e.target.value })}
                >
                  <option value="last">В конце</option>
                  <option value="first">В начале</option>
                </select>
              </div>
            </div>
            <label className="flex items-center gap-2">
              <input
                id={`sort-${index}-tie_breaker`}
                type="checkbox"
                checked={item.tie_breaker}
                disabled={!columns.find((c) => c.name === item.column)?.is_key}
                onChange={(e) =>
                  updateSort(index, { tie_breaker: e.target.checked })
                }
              />
              Tie-breaker
            </label>
            <div className="flex flex-wrap gap-2">
              <Button
                variant="outline"
                disabled={index === 0}
                onClick={() => move(index, -1)}
              >
                Выше
              </Button>
              <Button
                variant="outline"
                disabled={index === sort.length - 1}
                onClick={() => move(index, 1)}
              >
                Ниже
              </Button>
              <Button
                variant="outline"
                onClick={() =>
                  onChange({
                    ...value,
                    sort_contract: sort.filter((_, n) => n !== index),
                  })
                }
              >
                Удалить
              </Button>
            </div>
          </fieldset>
        ))}
      </section>
    </div>
  )
}

export function VisualizationEditor({
  value,
  onChange,
  error,
  result,
  onInvalid,
}: Props & {
  result: RunResult | null
  onInvalid: (error: PresentationError) => void
}) {
  const config = value.chart_config ?? emptyChart
  function update(changes: Partial<ChartConfig>) {
    onChange({ ...value, chart_config: { ...config, ...changes } })
  }
  const valid = value.chart_config && !chartError(value)
  const visibleIndices =
    result?.columns.flatMap((column, index) =>
      value.columns.find((c) => c.name === column.name)?.visible ? [index] : [],
    ) ?? []
  const previewColumns: Column[] = visibleIndices.map((index) => {
    const column = value.columns.find(
      (c) => c.name === result!.columns[index]!.name,
    )!
    return {
      ...column,
      sensitivity: column.sensitivity as Column['sensitivity'],
    }
  })
  const previewResult: RunResult | null = result && {
    ...result,
    columns: previewColumns.map((column, i) => ({
      ...column,
      masked:
        result.columns[visibleIndices[i]!]!.masked ||
        column.sensitivity !== 'none',
    })),
    rows: result.rows.map((row) => ({
      ...row,
      values: visibleIndices.map((index, i) =>
        previewColumns[i]!.sensitivity === 'none' ? row.values[index] : '***',
      ),
      truncated_cells: visibleIndices.flatMap((index, i) =>
        row.truncated_cells.includes(index) ? [i] : [],
      ),
    })),
  }
  return (
    <div className="space-y-5 min-w-0">
      <h2>Визуализация</h2>
      <fieldset className="space-y-2">
        <legend className="font-medium">Вид отчёта</legend>
        <div className="flex flex-wrap gap-5">
          {(
            [
              ['table', 'Таблица'],
              ['chart', 'График'],
            ] as const
          ).map(([kind, label]) => (
            <label key={kind} className="flex items-center gap-2">
              <input
                id={`visualization-${kind}`}
                type="radio"
                name="visualization"
                checked={value.visualization === kind}
                onChange={() => {
                  const next = { ...value, visualization: kind }
                  onChange(next)
                  const issue = chartError(next)
                  if (kind === 'chart' && issue) onInvalid(issue)
                }}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <PresentationFieldError error={error} tab="visualization" />
      <fieldset className="rounded-md border bg-card p-4 space-y-4">
        <legend className="px-1 font-medium">Настройки графика</legend>
        <p className="muted text-sm">
          Только видимые колонки без чувствительных данных. Настройки
          сохраняются и для вида «Таблица».
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <Label htmlFor="chart-type">Тип графика</Label>
            <select
              id="chart-type"
              className="author-select"
              value={config.type}
              onChange={(e) =>
                update({ type: e.target.value as ChartConfig['type'] })
              }
            >
              <option value="bar">Столбцы</option>
              <option value="line">Линия</option>
            </select>
          </div>
          {(
            [
              ['x', 'Ось X'],
              ['y', 'Ось Y'],
              ['series', 'Серия'],
            ] as const
          ).map(([axis, label]) => (
            <div key={axis}>
              <Label htmlFor={`chart-${axis}`}>{label}</Label>
              <select
                {...field(`chart-${axis}`, error)}
                className="author-select"
                value={
                  chartColumns(value.columns, axis).some(
                    (c) => c.name === config[axis],
                  )
                    ? config[axis]!
                    : ''
                }
                onChange={(e) =>
                  update(
                    axis === 'series'
                      ? {
                          series: e.target.value || null,
                          stacked: e.target.value ? config.stacked : false,
                        }
                      : { [axis]: e.target.value },
                  )
                }
              >
                <option value="">
                  {axis === 'series' ? 'Нет' : 'Выберите колонку'}
                </option>
                {chartColumns(value.columns, axis).map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.label} ({c.name})
                  </option>
                ))}
              </select>
            </div>
          ))}
        </div>
        <label className="flex items-center gap-2">
          <input
            id="chart-stacked"
            type="checkbox"
            checked={config.stacked}
            disabled={
              !config.series ||
              !chartColumns(value.columns, 'series').some(
                (c) => c.name === config.series,
              )
            }
            onChange={(e) => update({ stacked: e.target.checked })}
          />
          Накопление
        </label>
        <Button
          variant="outline"
          disabled={!value.chart_config}
          onClick={() => onChange({ ...value, chart_config: null })}
        >
          Очистить настройки графика
        </Button>
      </fieldset>
      {!previewResult?.rows.length ? (
        <p role="note">
          Нет строк последнего успешного предпросмотра. Выполните предпросмотр
          на вкладке «Дизайн».
        </p>
      ) : (
        <>
          {valid && (
            <ReportChart
              config={value.chart_config!}
              columns={previewColumns}
              rows={previewResult.rows}
              partial={previewResult.completeness === 'truncated'}
            />
          )}
          {!valid && (
            <p role="note">
              Заполните настройки графика для его предпросмотра.
            </p>
          )}
          <PreviewResult result={previewResult} />
        </>
      )}
    </div>
  )
}

export function BudgetEditor({ value, onChange, error }: Props) {
  return (
    <section aria-label="Бюджеты и экспорт" className="space-y-4">
      <h2>Бюджеты и экспорт</h2>
      <p className="muted text-sm">
        Лимиты могут только ужесточать значения профиля. Пустое поле — значение
        профиля; заполненное — положительное целое число.
      </p>
      <PresentationFieldError error={error} tab="design" />
      {(
        [
          ['budget', 'Бюджет отчёта'],
          ['export_budget', 'Бюджет экспорта'],
        ] as const
      ).map(([kind, label]) => (
        <fieldset key={kind} className="rounded-md border bg-card p-3">
          <legend className="px-1 text-sm font-medium">{label}</legend>
          <div className="grid gap-3 sm:grid-cols-2">
            {budgetKeys.map((key) => (
              <div key={key}>
                <Label htmlFor={`${kind}-${key}`}>{key}</Label>
                <Input
                  {...field(`${kind}-${key}`, error)}
                  inputMode="numeric"
                  value={value[kind][key]}
                  placeholder="По профилю"
                  onChange={(e) =>
                    onChange({
                      ...value,
                      [kind]: { ...value[kind], [key]: e.target.value },
                    })
                  }
                />
              </div>
            ))}
          </div>
        </fieldset>
      ))}
      <label className="flex items-center gap-2">
        <input
          id="export-allowed"
          type="checkbox"
          checked={value.export_allowed}
          onChange={(e) =>
            onChange({ ...value, export_allowed: e.target.checked })
          }
        />
        Разрешить экспорт
      </label>
    </section>
  )
}
