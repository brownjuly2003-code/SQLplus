import {
  AllCommunityModule,
  ModuleRegistry,
  type ColDef,
} from 'ag-grid-community'
import { AgGridReact } from 'ag-grid-react'
import 'ag-grid-community/styles/ag-grid.css'
import 'ag-grid-community/styles/ag-theme-quartz-no-font.css'
import type { DataRow, RunResult } from '@/lib/report-data'
import { formatCell } from '@/lib/report-presentation'

ModuleRegistry.registerModules([AllCommunityModule])

export function PreviewResult({ result }: { result: RunResult }) {
  const columns: ColDef<DataRow>[] = result.columns.map((column, index) => ({
    colId: column.name,
    headerName: column.label,
    minWidth: 125,
    width: 160,
    sortable: false,
    resizable: true,
    suppressHeaderMenuButton: true,
    valueGetter: (params) => params.data?.values[index],
    valueFormatter: (params) =>
      formatCell(
        params.value,
        params.data?.truncated_cells.includes(index) ? null : column.format,
      ),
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
  }))
  return (
    <div className="space-y-3">
      <div role="status" aria-live="polite">
        {result.completeness === 'complete_empty' ? (
          <p data-message-key="run.empty">По заданным параметрам строк нет.</p>
        ) : (
          <p>Предпросмотр: {result.rows.length} строк</p>
        )}
        {result.completeness === 'truncated' && (
          <p data-message-key="run.truncated">
            Показана часть выборки: достигнут лимит предпросмотра.
          </p>
        )}
        {result.warnings.map((warning) => (
          <p key={warning} data-message-key={warning}>
            {warning === 'preview.key_columns_not_unique'
              ? 'В предпросмотре есть повторяющиеся значения ключевых колонок.'
              : 'Источник вернул предупреждение предпросмотра.'}
          </p>
        ))}
      </div>
      <section
        className="report-grid ag-theme-quartz"
        aria-label="Предпросмотр данных"
      >
        <AgGridReact<DataRow>
          theme="legacy"
          rowData={result.rows}
          columnDefs={columns}
          rowHeight={34}
          headerHeight={42}
          getRowId={(params) => String(params.data.index)}
          onGridReady={(event) =>
            event.api.setGridAriaProperty('label', 'Данные предпросмотра')
          }
          localeText={{ noRowsToShow: 'Нет строк' }}
        />
      </section>
      <p className="report-trace">
        {result.duration} мс · Код запроса: {result.traceId}
      </p>
    </div>
  )
}
