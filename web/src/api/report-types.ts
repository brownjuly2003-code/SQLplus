export type Scalar = string | number | boolean | null
export type Sort = {
  column: string
  direction: 'asc' | 'desc'
  nulls: 'first' | 'last'
}
export type Parameter = {
  name: string
  pg_type:
    | 'text'
    | 'smallint'
    | 'integer'
    | 'bigint'
    | 'numeric'
    | 'boolean'
    | 'date'
    | 'timestamptz'
    | 'uuid'
  ui_type: 'text' | 'number' | 'boolean' | 'date' | 'datetime'
  required: boolean
  default_value: Scalar
  allowed_values: Scalar[] | null
  sensitivity: 'none'
  position: number
}
export type Column = {
  name: string
  pg_type: string
  label: string
  format: ColumnFormat | null
  visible: boolean
  sortable: boolean
  is_key: boolean
  sensitivity: 'none' | 'pii' | 'secret'
  position: number
}
export type Revision = {
  revision_id: string
  revision_no: number
  visualization: 'table' | 'chart'
  chart_config: ChartConfig | null
  parameters: Parameter[]
  columns: Column[]
  sort_contract: (Sort & { tie_breaker: boolean })[]
  budget: { row_cap?: number; byte_cap?: number; cell_cap?: number }
}
export type RunBody = {
  parameters: Record<string, Scalar>
  sort?: Sort[]
  offset: number
  page_size: number
}
export type RowLink = {
  revision_link_id: string
  trigger_column: string
  label: string
  target_slug: string
  params: Record<string, unknown>
}
export type DrillBody = {
  source_revision_id: string
  link_id: string
  values: Record<string, unknown>
  offset: number
  page_size: number
}
import type { components } from './generated'

export type ChartConfig = components['schemas']['ChartConfig']
export type ColumnFormat =
  | components['schemas']['PlainFormat']
  | components['schemas']['NumericFormat']
