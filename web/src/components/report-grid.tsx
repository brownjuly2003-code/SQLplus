import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AllCommunityModule,
  ModuleRegistry,
  type ColDef,
  type GridApi,
  type ICellRendererParams,
  type SortChangedEvent,
} from 'ag-grid-community'
import { AgGridReact } from 'ag-grid-react'
import 'ag-grid-community/styles/ag-grid.css'
import 'ag-grid-community/styles/ag-theme-quartz-no-font.css'
import type { Revision, RowLink, Sort } from '@/api/report-types'
import {
  reportDatasource,
  type DataRow,
  type GridResult,
} from '@/lib/report-data'
import type { ReportSearch } from '@/lib/report-state'
import { formatCell } from '@/lib/report-presentation'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

ModuleRegistry.registerModules([AllCommunityModule])
const rowHeight = 34

// The cell of a trigger column is the action of its links: one link is
// followed at once, several open a menu. Focus stays with the grid cell, so
// the button is reached by Enter on the cell and not by Tab.
function Cell({
  params,
  index,
  name,
  onDrill,
}: {
  params: ICellRendererParams<DataRow>
  index: number
  name: string
  onDrill: (row: DataRow, link: RowLink) => void
}) {
  const [open, setOpen] = useState(false)
  const outside = useRef(false)
  const row = params.data
  const truncated = row?.truncated_cells.includes(index) ?? false
  const links = row?.links.filter((link) => link.trigger_column === name) ?? []
  const text = `${params.valueFormatted ?? ''}${truncated ? '…' : ''}`
  if (!row || !links.length)
    return (
      <span
        className={truncated ? 'report-cell-truncated' : undefined}
        title={truncated ? 'Значение обрезано' : undefined}
      >
        {text}
      </span>
    )
  const only = links.length === 1 ? links[0]! : null
  const label = only ? only.label : 'Переходы'
  const button = (
    <button
      type="button"
      tabIndex={-1}
      className="report-cell-link"
      title={label}
      onClick={(event) => {
        if (only) onDrill(row, only)
        // The pointer opens the menu by itself, on its way down. Enter on
        // the cell arrives as a click that no pointer has made.
        else if (!event.detail) setOpen(true)
      }}
    >
      {text.trim() ? text : label}
    </button>
  )
  if (only) return button
  // The menu is not modal: a modal one locks the scroll of the page with a
  // style element, which the CSP of the application refuses.
  return (
    <DropdownMenu modal={false} open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>{button}</DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        onInteractOutside={() => {
          outside.current = true
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          // The cell takes the focus back unless the pointer has put it
          // somewhere else.
          if (!outside.current) params.eGridCell.focus()
          outside.current = false
        }}
      >
        {links.map((link) => (
          <DropdownMenuItem
            key={link.revision_link_id}
            // A held Enter that has opened the menu must not pick its item.
            onKeyDown={(event) => {
              if (event.repeat) event.preventDefault()
            }}
            onSelect={() => onDrill(row, link)}
          >
            {link.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function ReportGrid({
  slug,
  revision,
  search,
  onSort,
  onOffset,
  onResult,
  onError,
  onDrill,
}: {
  slug: string
  revision: Revision
  search: ReportSearch
  onSort: (sort: Sort[]) => void
  onOffset: (offset: number) => void
  onResult: (result: GridResult) => void
  onError: (error: unknown) => void
  onDrill: (row: DataRow, link: RowLink) => void
}) {
  const [baseOffset, setBaseOffset] = useState(search.offset ?? 0)
  const reportedOffset = useRef(search.offset ?? 0)
  const apiRef = useRef<GridApi<DataRow> | null>(null)
  const restoring = useRef(true)
  const callbacks = useRef({ onResult, onError, onOffset, onSort, onDrill })
  callbacks.current = { onResult, onError, onOffset, onSort, onDrill }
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
          formatCell(
            params.value,
            params.data?.truncated_cells.includes(index) ? null : column.format,
          ),
        cellRenderer: (params: ICellRendererParams<DataRow>) => (
          <Cell
            params={params}
            index={index}
            name={column.name}
            onDrill={(row, link) => callbacks.current.onDrill(row, link)}
          />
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
        onCellKeyDown={(event) => {
          const key = event.event
          if (
            key instanceof KeyboardEvent &&
            key.key === 'Enter' &&
            !key.repeat &&
            !key.shiftKey &&
            !key.ctrlKey &&
            !key.altKey &&
            !key.metaKey &&
            key.target instanceof HTMLElement &&
            key.target.classList.contains('ag-cell')
          )
            key.target.querySelector<HTMLElement>('.report-cell-link')?.click()
        }}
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
