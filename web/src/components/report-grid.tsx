import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AllCommunityModule,
  ModuleRegistry,
  type ColDef,
  type GridApi,
  type SortChangedEvent,
} from 'ag-grid-community'
import { AgGridReact } from 'ag-grid-react'
import 'ag-grid-community/styles/ag-grid.css'
import 'ag-grid-community/styles/ag-theme-quartz-no-font.css'
import type { Revision, Sort } from '@/api/report-types'
import {
  reportDatasource,
  type DataRow,
  type GridResult,
} from '@/lib/report-data'
import type { ReportSearch } from '@/lib/report-state'

ModuleRegistry.registerModules([AllCommunityModule])
const rowHeight = 34

export function ReportGrid({
  slug,
  revision,
  search,
  onSort,
  onOffset,
  onResult,
  onError,
}: {
  slug: string
  revision: Revision
  search: ReportSearch
  onSort: (sort: Sort[]) => void
  onOffset: (offset: number) => void
  onResult: (result: GridResult) => void
  onError: (error: unknown) => void
}) {
  const [baseOffset, setBaseOffset] = useState(search.offset ?? 0)
  const reportedOffset = useRef(search.offset ?? 0)
  const apiRef = useRef<GridApi<DataRow> | null>(null)
  const restoring = useRef(true)
  const callbacks = useRef({ onResult, onError, onOffset, onSort })
  callbacks.current = { onResult, onError, onOffset, onSort }
  const visible = useMemo(
    () =>
      revision.columns
        .filter((column) => column.visible)
        .sort((a, b) => a.position - b.position),
    [revision],
  )
  const sort =
    search.sort ??
    revision.sort_contract.filter((item) =>
      visible.some((column) => column.name === item.column && column.sortable),
    )
  const datasource = useMemo(
    () =>
      reportDatasource({
        slug,
        search,
        columns: visible,
        baseOffset,
        rowCap: Math.min(500, revision.budget.row_cap ?? 500),
        onResult: (result) => callbacks.current.onResult(result),
        onError: (error) => callbacks.current.onError(error),
      }),
    [slug, revision, visible, baseOffset],
  )
  const columns = useMemo<ColDef<DataRow>[]>(
    () =>
      visible.map((column, index) => ({
        colId: column.name,
        headerName: column.label,
        sortable: column.sortable,
        minWidth: 125,
        width:
          column.pg_type === 'text' || column.pg_type === 'varchar' ? 200 : 150,
        valueGetter: (params) => params.data?.values[index],
        valueFormatter: (params) =>
          params.value === null || params.value === undefined
            ? '—'
            : typeof params.value === 'object'
              ? JSON.stringify(params.value)
              : String(params.value),
        cellRenderer: (params: { data?: DataRow; valueFormatted?: string }) => (
          <span
            className={
              params.data?.truncated_cells.includes(index)
                ? 'report-cell-truncated'
                : undefined
            }
            title={
              params.data?.truncated_cells.includes(index)
                ? 'Значение обрезано'
                : undefined
            }
          >
            {params.valueFormatted}
            {params.data?.truncated_cells.includes(index) ? '…' : ''}
          </span>
        ),
      })),
    [visible],
  )

  useEffect(() => {
    if ((search.offset ?? 0) !== reportedOffset.current) {
      reportedOffset.current = search.offset ?? 0
      setBaseOffset(search.offset ?? 0)
      apiRef.current?.ensureIndexVisible(0, 'top')
    }
  }, [search.offset])

  function sortChanged(event: SortChangedEvent<DataRow>) {
    if (restoring.current) return
    const selected = event.api
      .getColumnState()
      .filter((column) => column.sort === 'asc' || column.sort === 'desc')
      .sort((a, b) => (a.sortIndex ?? 0) - (b.sortIndex ?? 0))
      .map((column) => ({
        column: column.colId,
        direction: column.sort as 'asc' | 'desc',
        nulls:
          sort.find((item) => item.column === column.colId)?.nulls ??
          ('last' as const),
      }))
    if (
      selected.length === sort.length &&
      selected.every(
        (item, index) =>
          item.column === sort[index]!.column &&
          item.direction === sort[index]!.direction &&
          item.nulls === sort[index]!.nulls,
      )
    )
      return
    datasource.destroy?.()
    callbacks.current.onSort(selected)
  }

  return (
    <section
      className="report-grid ag-theme-quartz"
      aria-label="Таблица отчёта"
    >
      <AgGridReact<DataRow>
        theme="legacy"
        rowModelType="infinite"
        datasource={datasource}
        initialState={{
          sort: {
            sortModel: sort.map((item) => ({
              colId: item.column,
              sort: item.direction,
            })),
          },
        }}
        columnDefs={columns}
        defaultColDef={{ resizable: true, suppressHeaderMenuButton: true }}
        rowHeight={rowHeight}
        headerHeight={42}
        cacheBlockSize={100}
        maxBlocksInCache={4}
        maxConcurrentDatasourceRequests={1}
        getRowId={(params) => String(params.data.index)}
        onGridReady={(event) => {
          apiRef.current = event.api
          event.api.setGridAriaProperty('label', 'Данные отчёта')
          restoring.current = false
        }}
        onSortChanged={sortChanged}
        onBodyScrollEnd={(event) => {
          const offset =
            baseOffset +
            Math.max(
              0,
              Math.floor(event.api.getVerticalPixelRange().top / rowHeight),
            )
          if (reportedOffset.current !== offset) {
            reportedOffset.current = offset
            callbacks.current.onOffset(offset)
          }
        }}
        localeText={{
          loadingOoo: 'Загрузка…',
          noRowsToShow: 'Нет строк',
          ariaRowSelect: 'Выбрать строку',
          ariaSortableColumn: 'Сортируемый столбец',
          ariaSortAscending: 'По возрастанию',
          ariaSortDescending: 'По убыванию',
          ariaSortNone: 'Без сортировки',
        }}
      />
    </section>
  )
}
