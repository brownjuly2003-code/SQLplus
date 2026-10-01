import { useEffect, useId, useMemo, useRef } from 'react'
import { ChartColumn } from 'lucide-react'
import { init, use, type ComposeOption } from 'echarts/core'
import {
  BarChart,
  LineChart,
  type BarSeriesOption,
  type LineSeriesOption,
} from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
  type GridComponentOption,
  type LegendComponentOption,
  type TooltipComponentOption,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { ChartConfig, Column } from '@/api/report-types'
import type { DataRow } from '@/lib/report-data'
import { chartData } from '@/lib/report-presentation'

use([
  BarChart,
  LineChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  CanvasRenderer,
])
type Option = ComposeOption<
  | BarSeriesOption
  | LineSeriesOption
  | GridComponentOption
  | LegendComponentOption
  | TooltipComponentOption
>

export function ReportChart({
  config,
  columns,
  rows,
  partial,
}: {
  config: ChartConfig
  columns: Column[]
  rows: DataRow[]
  partial: boolean
}) {
  const host = useRef<HTMLDivElement>(null)
  const description = useId()
  const data = useMemo(
    () => chartData(config, columns, rows),
    [config, columns, rows],
  )
  const xLabel =
    columns.find((column) => column.name === config.x)?.label ?? config.x
  const yLabel =
    columns.find((column) => column.name === config.y)?.label ?? config.y
  useEffect(() => {
    if (!host.current || 'error' in data || rows.length === 0) return
    const values = data
    const plot = init(host.current, undefined, { renderer: 'canvas' })
    function draw() {
      const dark = document.documentElement.classList.contains('dark')
      const text = dark ? '#e6ece9' : '#27352e'
      const border = dark ? '#485c53' : '#d5ded8'
      const option: Option = {
        animation: false,
        color: dark
          ? [
              '#70cfad',
              '#86b6f3',
              '#eac16a',
              '#de9cbd',
              '#b3b0f1',
              '#82c5cf',
              '#b5ce8f',
              '#e5a187',
            ]
          : [
              '#246b57',
              '#376ba0',
              '#9b701e',
              '#995375',
              '#6f61a6',
              '#357c86',
              '#617b38',
              '#a45e40',
            ],
        textStyle: { fontFamily: 'Golos Text Variable', color: text },
        grid: { left: 20, right: 24, top: 62, bottom: 35, containLabel: true },
        legend: {
          type: 'scroll',
          top: 0,
          selectedMode: false,
          textStyle: { color: text },
        },
        tooltip: {
          trigger: 'axis',
          renderMode: 'richText',
          confine: true,
          backgroundColor: dark ? '#25312c' : '#ffffff',
          borderColor: border,
          textStyle: { color: text },
        },
        xAxis: {
          type: 'category',
          data: values.categories,
          name: xLabel,
          nameLocation: 'middle',
          nameGap: 28,
          axisLabel: { color: text, hideOverlap: true },
          axisLine: { lineStyle: { color: border } },
          axisTick: { show: false },
        },
        yAxis: {
          type: 'value',
          name: yLabel,
          nameTextStyle: { color: text },
          axisLabel: { color: text },
          splitLine: { lineStyle: { color: border } },
        },
        series: values.series.map((series) => ({
          type: config.type,
          name: series.name,
          stack: config.stacked ? 'report-values' : undefined,
          dimensions: [
            { name: 'category', type: 'ordinal' },
            { name: 'value', type: 'float' },
            { name: 'wire', type: 'ordinal' },
          ],
          encode: { x: 0, y: 1, tooltip: 2 },
          data: series.data,
          connectNulls: false,
        })),
      }
      plot.setOption(option, { notMerge: true })
      host.current
        ?.querySelectorAll('canvas')
        .forEach((canvas) => canvas.setAttribute('aria-hidden', 'true'))
    }
    draw()
    const size = new ResizeObserver(() => plot.resize())
    size.observe(host.current)
    const theme = new MutationObserver(draw)
    theme.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class'],
    })
    return () => {
      size.disconnect()
      theme.disconnect()
      plot.dispose()
    }
  }, [config, data, rows.length, xLabel, yLabel])
  return (
    <section className="report-chart" aria-label="График отчёта">
      <div className="report-chart-heading">
        <h2>
          <ChartColumn size={17} aria-hidden="true" />
          {yLabel}
        </h2>
        <span>{rows.length} загруженных строк</span>
      </div>
      <p id={description} className="report-chart-description">
        {partial ? 'Показана часть выборки. ' : ''}График по загруженным
        строкам; все значения доступны в таблице ниже.
      </p>
      {'error' in data ? (
        <p role="status" className="report-chart-error">
          {data.error}
        </p>
      ) : rows.length === 0 ? (
        <p role="status">Нет данных для графика.</p>
      ) : (
        <div
          ref={host}
          className="report-chart-canvas"
          role="img"
          aria-label={yLabel + ' по ' + xLabel}
          aria-describedby={description}
        />
      )}
    </section>
  )
}
