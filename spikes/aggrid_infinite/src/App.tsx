import {
  AllCommunityModule,
  ModuleRegistry,
  themeQuartz,
  type BodyScrollEndEvent,
  type CellFocusedEvent,
  type ColDef,
  type GridApi,
  type GridReadyEvent,
  type IDatasource,
  type IGetRowsParams,
  type SortChangedEvent,
  type SortModelItem,
} from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { useCallback, useMemo, useRef, useState } from 'react';

ModuleRegistry.registerModules([AllCommunityModule]);

const ROW_HEIGHT = 34;

type RowData = { id: number; name: string; value: number };
type SortEntry = { colId: string; sort: 'asc' | 'desc' };
type LoggedRequest = {
  generation: number;
  limit: number;
  offset: number;
  sort: SortEntry[];
};
type SpikeConfig = {
  cap: number | null;
  datasetSize: 100 | 1000;
  initialOffset: number;
  initialSort: SortEntry | null;
  latencyMs: number;
};
type HeaderRecord = {
  type: 'header';
  page: { offset: number; size: number };
};
type RowRecord = {
  type: 'row';
  index: number;
  values: [number, string, number];
  links: unknown[];
  truncated_cells: number[];
};
type TrailerRecord = {
  type: 'trailer';
  completeness: 'complete' | 'complete_empty' | 'truncated' | null;
  stats: { row_count: number };
  truncation_reasons: string[];
  error: unknown;
};

function readConfig(): SpikeConfig {
  const search = new URLSearchParams(window.location.search);
  const datasetSize = search.get('dataset') === '100' ? 100 : 1000;
  const parsedCap = Number.parseInt(search.get('cap') ?? '', 10);
  const cap = Number.isInteger(parsedCap) && parsedCap > 0 ? parsedCap : null;
  const parsedLatency = Number.parseInt(search.get('latency_ms') ?? '0', 10);
  const latencyMs = Number.isInteger(parsedLatency) && parsedLatency >= 0 ? parsedLatency : 0;
  const parsedOffset = Number.parseInt(search.get('offset') ?? '0', 10);
  const initialOffset =
    Number.isInteger(parsedOffset) && parsedOffset >= 0
      ? Math.min(parsedOffset, datasetSize - 1)
      : 0;
  const sortMatch = /^(id|name|value):(asc|desc)$/.exec(search.get('sort') ?? '');
  const initialSort = sortMatch
    ? ({ colId: sortMatch[1], sort: sortMatch[2] } as SortEntry)
    : null;
  return { cap, datasetSize, initialOffset, initialSort, latencyMs };
}

function writeUrl(sort: SortEntry[], offset: number): void {
  const url = new URL(window.location.href);
  if (sort.length === 0) {
    url.searchParams.delete('sort');
  } else {
    url.searchParams.set('sort', `${sort[0].colId}:${sort[0].sort}`);
  }
  url.searchParams.set('offset', String(Math.max(0, offset)));
  window.history.replaceState(null, '', url);
}

function normalizeSort(sortModel: SortModelItem[]): SortEntry[] {
  return sortModel.map((entry) => ({
    colId: entry.colId,
    sort: entry.sort,
  }));
}

async function readNdjson(
  response: Response,
  expectedOffset: number,
  expectedSize: number,
): Promise<{ rows: RowData[]; trailer: TrailerRecord }> {
  if (!response.ok) {
    throw new Error(`row request failed with HTTP ${response.status}`);
  }
  if (response.headers.get('content-type') !== 'application/x-ndjson; charset=utf-8') {
    throw new Error('unexpected content type');
  }
  if (response.body === null) {
    throw new Error('NDJSON response has no body');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  const records: unknown[] = [];
  let buffer = '';
  while (true) {
    const chunk = await reader.read();
    buffer += decoder.decode(chunk.value, { stream: !chunk.done });
    let newlineIndex = buffer.indexOf('\n');
    while (newlineIndex >= 0) {
      const line = buffer.slice(0, newlineIndex);
      if (line.length === 0) {
        throw new Error('empty NDJSON record');
      }
      records.push(JSON.parse(line));
      buffer = buffer.slice(newlineIndex + 1);
      newlineIndex = buffer.indexOf('\n');
    }
    if (chunk.done) {
      break;
    }
  }
  if (buffer.length !== 0) {
    throw new Error('NDJSON response ended without LF');
  }
  if (records.length < 2) {
    throw new Error('NDJSON response is missing header or trailer');
  }

  const header = records[0] as HeaderRecord;
  const trailer = records.at(-1) as TrailerRecord;
  if (
    header.type !== 'header' ||
    header.page.offset !== expectedOffset ||
    header.page.size !== expectedSize
  ) {
    throw new Error('invalid NDJSON header');
  }
  if (trailer.type !== 'trailer' || trailer.error !== null || trailer.completeness === null) {
    throw new Error('invalid NDJSON trailer');
  }
  const rowRecords = records.slice(1, -1) as RowRecord[];
  if (
    rowRecords.some(
      (record, index) =>
        record.type !== 'row' ||
        record.index !== expectedOffset + index ||
        record.values.length !== 3 ||
        !Array.isArray(record.links) ||
        !Array.isArray(record.truncated_cells),
    ) ||
    trailer.stats.row_count !== rowRecords.length
  ) {
    throw new Error('invalid NDJSON rows');
  }
  return {
    rows: rowRecords.map((record) => ({
      id: record.values[0],
      name: record.values[1],
      value: record.values[2],
    })),
    trailer,
  };
}

export function App() {
  const config = useMemo(readConfig, []);
  const [lastRow, setLastRow] = useState(-1);
  const [truncatedAt, setTruncatedAt] = useState<number | null>(null);
  const [requests, setRequests] = useState<LoggedRequest[]>([]);
  const [abortedRequests, setAbortedRequests] = useState(0);
  const [ignoredCompletions, setIgnoredCompletions] = useState(0);
  const [focusedCell, setFocusedCell] = useState('none');
  const [firstVisibleRow, setFirstVisibleRow] = useState(config.initialOffset);
  const generation = useRef(0);
  const controllers = useRef(new Map<string, AbortController>());
  const restoringSort = useRef(false);
  const apiRef = useRef<GridApi<RowData> | null>(null);

  const columns = useMemo<ColDef<RowData>[]>(
    () => [
      { field: 'id', headerName: 'ID', width: 110, sortable: true },
      { field: 'name', headerName: 'Name', flex: 1, minWidth: 180, sortable: true },
      { field: 'value', headerName: 'Value', width: 150, sortable: true },
    ],
    [],
  );

  const abortOutstanding = useCallback(() => {
    for (const controller of controllers.current.values()) {
      controller.abort();
    }
    controllers.current.clear();
  }, []);

  const datasource = useMemo<IDatasource>(
    () => ({
      getRows(params: IGetRowsParams<RowData>) {
        const requestGeneration = generation.current;
        const offset = params.startRow;
        const limit = params.endRow - params.startRow;
        const sort = normalizeSort(params.sortModel);
        const requestKey = `${offset}:${limit}`;
        controllers.current.get(requestKey)?.abort();
        const controller = new AbortController();
        controllers.current.set(requestKey, controller);
        setRequests((current) => [
          ...current,
          { generation: requestGeneration, limit, offset, sort },
        ]);

        const query = new URLSearchParams({
          dataset: String(config.datasetSize),
          latency_ms: String(config.latencyMs),
        });
        if (config.cap !== null) {
          query.set('cap', String(config.cap));
        }

        void (async () => {
          try {
            const response = await fetch(`/api/rows?${query}`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ offset, limit, sort }),
              signal: controller.signal,
            });
            const result = await readNdjson(response, offset, limit);
            if (controller.signal.aborted || requestGeneration !== generation.current) {
              setIgnoredCompletions((count) => count + 1);
              return;
            }

            const pageEnd = offset + result.rows.length;
            const rowCapReached = result.trailer.truncation_reasons.includes('row_cap');
            if (
              result.trailer.completeness === 'complete' ||
              result.trailer.completeness === 'complete_empty' ||
              rowCapReached
            ) {
              setLastRow(pageEnd);
              if (rowCapReached) {
                setTruncatedAt(pageEnd);
              }
              params.successCallback(result.rows, pageEnd);
            } else {
              setLastRow(-1);
              params.successCallback(result.rows, -1);
            }
          } catch (error) {
            if (controller.signal.aborted) {
              setAbortedRequests((count) => count + 1);
              if (requestGeneration !== generation.current) {
                setIgnoredCompletions((count) => count + 1);
              }
              params.failCallback();
              return;
            }
            if (requestGeneration !== generation.current) {
              setIgnoredCompletions((count) => count + 1);
              return;
            }
            console.error(error);
            params.failCallback();
          } finally {
            if (controllers.current.get(requestKey) === controller) {
              controllers.current.delete(requestKey);
            }
          }
        })();
      },
      destroy() {
        abortOutstanding();
      },
    }),
    [abortOutstanding, config],
  );

  const syncScrollOffset = useCallback((api: GridApi<RowData>) => {
    const offset = Math.max(0, Math.floor(api.getVerticalPixelRange().top / ROW_HEIGHT));
    setFirstVisibleRow(offset);
    const sort = api
      .getColumnState()
      .filter((column) => column.sort === 'asc' || column.sort === 'desc')
      .map((column) => ({ colId: column.colId, sort: column.sort as 'asc' | 'desc' }));
    writeUrl(sort, offset);
  }, []);

  const onGridReady = useCallback(
    (event: GridReadyEvent<RowData>) => {
      apiRef.current = event.api;
      restoringSort.current = true;
      if (config.initialSort !== null) {
        event.api.applyColumnState({
          state: [
            {
              colId: config.initialSort.colId,
              sort: config.initialSort.sort,
              sortIndex: 0,
            },
          ],
          defaultState: { sort: null },
        });
      }
      restoringSort.current = false;
      event.api.setGridOption('datasource', datasource);

      window.__agGridSpike = {
        ensureIndexVisible(rowIndex, position = 'top') {
          event.api.ensureIndexVisible(rowIndex, position);
          window.requestAnimationFrame(() => syncScrollOffset(event.api));
        },
      };
      if (config.initialOffset > 0) {
        window.requestAnimationFrame(() => {
          event.api.ensureIndexVisible(config.initialOffset, 'top');
          window.requestAnimationFrame(() => syncScrollOffset(event.api));
        });
      }
    },
    [config, datasource, syncScrollOffset],
  );

  const onSortChanged = useCallback(
    (event: SortChangedEvent<RowData>) => {
      if (restoringSort.current) {
        return;
      }
      generation.current += 1;
      abortOutstanding();
      setLastRow(-1);
      setTruncatedAt(null);
      const sort = event.api
        .getColumnState()
        .filter((column) => column.sort === 'asc' || column.sort === 'desc')
        .map((column) => ({
          colId: column.colId,
          sort: column.sort as 'asc' | 'desc',
        }));
      writeUrl(sort, 0);
      setFirstVisibleRow(0);
      event.api.ensureIndexVisible(0, 'top');
    },
    [abortOutstanding],
  );

  const onBodyScrollEnd = useCallback(
    (event: BodyScrollEndEvent<RowData>) => syncScrollOffset(event.api),
    [syncScrollOffset],
  );

  const onCellFocused = useCallback((event: CellFocusedEvent<RowData>) => {
    if (event.rowIndex === null || event.column === null) {
      setFocusedCell('none');
      return;
    }
    const columnId =
      typeof event.column === 'string' ? event.column : event.column.getColId();
    setFocusedCell(`${event.rowIndex}:${columnId}`);
  }, []);

  return (
    <main>
      <header className="page-header">
        <p className="eyebrow">S1b5 runtime probe</p>
        <h1>AG Grid Infinite Row Model</h1>
        <p>NDJSON blocks, cancellation, row caps and URL state.</p>
      </header>

      {truncatedAt !== null && (
        <div className="truncation-banner" role="alert">
          Показана не вся выборка: обрезано на {truncatedAt} строках.
        </div>
      )}

      <section className="grid-shell" aria-label="Infinite dataset">
        <AgGridReact<RowData>
          cacheBlockSize={100}
          columnDefs={columns}
          infiniteInitialRowCount={1001}
          maxBlocksInCache={4}
          maxConcurrentDatasourceRequests={1}
          onBodyScrollEnd={onBodyScrollEnd}
          onCellFocused={onCellFocused}
          onGridReady={onGridReady}
          onSortChanged={onSortChanged}
          rowHeight={ROW_HEIGHT}
          rowModelType="infinite"
          theme={themeQuartz}
        />
      </section>

      <section className="diagnostics" aria-label="Spike diagnostics">
        <h2>Diagnostics</h2>
        <dl>
          <div>
            <dt>lastRow</dt>
            <dd data-testid="last-row">{lastRow}</dd>
          </div>
          <div>
            <dt>first visible row</dt>
            <dd data-testid="first-visible-row">{firstVisibleRow}</dd>
          </div>
          <div>
            <dt>focused cell</dt>
            <dd data-testid="focused-cell">{focusedCell}</dd>
          </div>
          <div>
            <dt>aborted requests</dt>
            <dd data-testid="aborted-requests">{abortedRequests}</dd>
          </div>
          <div>
            <dt>ignored completions</dt>
            <dd data-testid="ignored-completions">{ignoredCompletions}</dd>
          </div>
        </dl>
        <output data-testid="request-log">{JSON.stringify(requests)}</output>
      </section>
    </main>
  );
}

declare global {
  interface Window {
    __agGridSpike?: {
      ensureIndexVisible(rowIndex: number, position?: 'top' | 'middle' | 'bottom'): void;
    };
  }
}
