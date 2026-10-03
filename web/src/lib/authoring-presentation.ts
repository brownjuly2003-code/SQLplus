import type { EditorDraft, PutDraftBody } from '@/api/client'
import type { ChartConfig, ColumnFormat } from '@/api/report-types'
import type { AuthorTab } from './authoring-state'

export const budgetKeys = [
  'row_cap',
  'byte_cap',
  'cell_cap',
  'timeout_ms',
  'overall_timeout_ms',
] as const
export type BudgetText = Record<(typeof budgetKeys)[number], string>
export type Presentation = Pick<
  PutDraftBody,
  | 'columns'
  | 'sort_contract'
  | 'visualization'
  | 'chart_config'
  | 'export_allowed'
> & {
  budget: BudgetText
  export_budget: BudgetText
}
export type PresentationError = { tab: AuthorTab; id: string; reason: string }
export const numericTypes = [
  'smallint',
  'integer',
  'bigint',
  'numeric',
  'real',
  'double precision',
]
const categoryTypes = [
  ...numericTypes,
  'text',
  'varchar',
  'uuid',
  'boolean',
  'date',
  'timestamp',
  'timestamptz',
]
export function chartColumns(
  columns: Presentation['columns'],
  axis: 'x' | 'y' | 'series',
) {
  return columns.filter(
    (c) =>
      c.visible &&
      c.sensitivity === 'none' &&
      (axis === 'y' ? numericTypes : categoryTypes).includes(c.pg_type),
  )
}
export function formatKinds(pgType: string): ColumnFormat['kind'][] {
  return [
    'plain',
    ...(['text', 'varchar', 'uuid'].includes(pgType)
      ? (['text'] as const)
      : []),
    ...(numericTypes.includes(pgType) ? (['number', 'percent'] as const) : []),
    ...(pgType === 'date' ? (['date'] as const) : []),
    ...(['timestamp', 'timestamptz'].includes(pgType)
      ? (['datetime'] as const)
      : []),
    ...(pgType === 'boolean' ? (['boolean'] as const) : []),
  ]
}
export function presentationFrom(draft: EditorDraft): Presentation {
  function text(budget: PutDraftBody['budget']): BudgetText {
    return Object.fromEntries(
      budgetKeys.map((key) => [
        key,
        budget[key] === undefined ? '' : String(budget[key]),
      ]),
    ) as BudgetText
  }
  return {
    columns: draft.columns,
    sort_contract: draft.sort_contract,
    visualization: draft.visualization,
    chart_config: draft.chart_config,
    export_allowed: draft.export_allowed,
    budget: text(draft.budget),
    export_budget: text(draft.export_budget),
  }
}
export function chartError(
  presentation: Presentation,
): PresentationError | null {
  const config = presentation.chart_config
  if (!config && presentation.visualization === 'table') return null
  for (const axis of ['x', 'y', 'series'] as const) {
    if (axis === 'series' && config?.series === null) continue
    const name = config?.[axis]
    if (!chartColumns(presentation.columns, axis).some((c) => c.name === name))
      return {
        tab: 'visualization',
        id: `chart-${axis}`,
        reason:
          axis === 'y'
            ? 'Выберите видимую числовую колонку без чувствительных данных для оси Y.'
            : 'Выберите видимую категорию без чувствительных данных.',
      }
  }
  if (config?.stacked && config.series === null)
    return {
      tab: 'visualization',
      id: 'chart-series',
      reason: 'Для накопления выберите серию.',
    }
  return null
}
export function presentationError(
  presentation: Presentation,
): PresentationError | null {
  for (const [index, column] of presentation.columns.entries()) {
    if ([...column.label].length < 1 || [...column.label].length > 256)
      return {
        tab: 'columns',
        id: `column-${index}-label`,
        reason: 'Подпись должна содержать от 1 до 256 символов.',
      }
    if (
      column.format &&
      !formatKinds(column.pg_type).includes(column.format.kind)
    )
      return {
        tab: 'columns',
        id: `column-${index}-format`,
        reason: 'Формат несовместим с типом колонки.',
      }
    if (column.format?.kind === 'number' || column.format?.kind === 'percent') {
      const decimals = column.format.decimals
      if (!Number.isInteger(decimals) || decimals < 0 || decimals > 6)
        return {
          tab: 'columns',
          id: `column-${index}-decimals`,
          reason: 'Число десятичных знаков: целое от 0 до 6.',
        }
    }
  }
  const used = new Set<string>()
  for (const [index, item] of (presentation.sort_contract ?? []).entries()) {
    const column = presentation.columns.find((c) => c.name === item.column)
    if (!column || !column.sortable || used.has(item.column))
      return {
        tab: 'columns',
        id: `sort-${index}-column`,
        reason:
          'Выберите колонку с разрешённой сортировкой, которая ещё не используется в контракте.',
      }
    if (item.tie_breaker && !column.is_key)
      return {
        tab: 'columns',
        id: `sort-${index}-column`,
        reason: 'Tie-breaker требует ключевую колонку.',
      }
    used.add(item.column)
  }
  const chart = chartError(presentation)
  if (chart) return chart
  for (const kind of ['budget', 'export_budget'] as const)
    for (const key of budgetKeys) {
      const value = presentation[kind][key]
      if (
        value !== '' &&
        (!/^\d+$/.test(value) ||
          !Number.isInteger(Number(value)) ||
          Number(value) <= 0)
      )
        return {
          tab: 'design',
          id: `${kind}-${key}`,
          reason:
            'Укажите положительное целое число или оставьте поле пустым для значения профиля.',
        }
    }
  return null
}
export function presentationBody(
  presentation: Presentation,
): Pick<PutDraftBody, keyof Presentation> {
  const budget = (text: BudgetText) =>
    Object.fromEntries(
      budgetKeys
        .filter((key) => text[key] !== '')
        .map((key) => [key, Number(text[key])]),
    )
  return {
    ...presentation,
    budget: budget(presentation.budget),
    export_budget: budget(presentation.export_budget),
  }
}
export const emptyChart: ChartConfig = {
  type: 'bar',
  x: '',
  y: '',
  series: null,
  stacked: false,
}
