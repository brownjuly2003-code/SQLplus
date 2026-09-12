import { useQuery } from "@tanstack/react-query";
import {
  AllCommunityModule,
  ModuleRegistry,
  themeQuartz,
  type ColDef,
} from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import * as echarts from "echarts";
import { useEffect, useMemo, useRef } from "react";

ModuleRegistry.registerModules([AllCommunityModule]);

interface OrderRow {
  customer: string;
  orders: number;
}

const rows: OrderRow[] = [
  { customer: "QUICK-Stop", orders: 28 },
  { customer: "Save-a-lot", orders: 31 },
  { customer: "Ernst Handel", orders: 30 },
];

export function ToolchainShowcase() {
  const chartElement = useRef<HTMLDivElement>(null);
  const columns = useMemo<ColDef<OrderRow>[]>(
    () => [
      { field: "customer", headerName: "Customer", flex: 1 },
      { field: "orders", headerName: "Orders", width: 120 },
    ],
    [],
  );
  const summary = useQuery({
    queryKey: ["toolchain-summary"],
    queryFn: async () => ({ orders: 830, status: "ready" }),
    staleTime: Number.POSITIVE_INFINITY,
  });

  useEffect(() => {
    if (chartElement.current === null) {
      return;
    }

    const chart = echarts.init(chartElement.current, undefined, {
      renderer: "svg",
    });
    chart.setOption({
      grid: { left: 32, right: 16, top: 20, bottom: 28 },
      xAxis: { type: "category", data: rows.map((row) => row.customer) },
      yAxis: { type: "value" },
      series: [
        {
          type: "bar",
          data: rows.map((row) => row.orders),
          itemStyle: { color: "#38bdf8" },
        },
      ],
    });

    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, []);

  return (
    <main className="min-h-screen bg-slate-950 px-6 py-10 text-slate-100">
      <div className="mx-auto grid max-w-5xl gap-6 lg:grid-cols-2">
        <header className="lg:col-span-2">
          <p className="text-sm font-semibold uppercase tracking-widest text-sky-400">
            SQLplus toolchain spike
          </p>
          <h1 className="mt-2 text-3xl font-semibold">Frontend stack is ready</h1>
          <p className="mt-2 text-slate-300">
            TanStack Query status: {summary.data?.status ?? summary.status}; Northwind
            orders: {summary.data?.orders ?? "…"}
          </p>
        </header>

        <section className="overflow-hidden rounded-xl border border-slate-700 bg-slate-900 p-4">
          <h2 className="mb-3 font-medium">AG Grid 36.1</h2>
          <AgGridReact<OrderRow>
            columnDefs={columns}
            domLayout="autoHeight"
            rowData={rows}
            theme={themeQuartz}
          />
        </section>

        <section className="rounded-xl border border-slate-700 bg-slate-900 p-4">
          <h2 className="mb-3 font-medium">ECharts 6.1</h2>
          <div
            ref={chartElement}
            className="h-64 w-full"
            role="img"
            aria-label="Orders by customer"
          />
        </section>
      </div>
    </main>
  );
}
