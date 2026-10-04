import { useEffect, useRef, useState } from 'react'
import {
  api,
  ApiError,
  type PutDraftBody,
  type ReportCard,
  type ReportView,
} from '@/api/client'

export type AuthorLink = PutDraftBody['links'][number]
export type LinkTarget = ReportView & {
  revision: NonNullable<ReportView['revision']>
}
export const linkMessages = {
  'links.unavailable': 'Цель не опубликована или недоступна этому автору.',
  'links.contract_changed':
    'Контракт параметров цели изменился. Обновите контракт связи.',
  'links.mapping_invalid':
    'Проверьте параметры цели: имя параметра неизвестно или обязательный параметр не связан с колонкой.',
  invalid_link_source: 'Проверьте колонки, используемые в связях.',
  'links.source_invalid':
    'Колонка-триггер или колонка-источник параметра отсутствует, скрыта или содержит чувствительные данные.',
  'links.check_failed':
    'Не удалось проверить контракты связей. Повторите проверку.',
  'links.catalog_failed':
    'Не удалось загрузить опубликованные цели. Повторите проверку.',
  'links.checking': 'Проверка контрактов связей…',
  'links.checked': 'Контракты связей проверены.',
  'links.trigger_required':
    'Выберите видимую колонку без чувствительных данных.',
  'links.target_required': 'Выберите опубликованную цель.',
  'links.required_mapping':
    'Обязательный параметр без значения по умолчанию нужно связать с колонкой.',
  'links.mapping_required': 'Свяжите хотя бы один параметр цели с колонкой.',
  'links.label_invalid': 'Введите подпись связи длиной от 1 до 256 символов.',
  'links.duplicate': 'Связь с этой колонкой, целью и подписью уже существует.',
  'links.empty': 'Связей пока нет. Добавьте переход к опубликованному отчёту.',
} as const
export type LinkIssue = { index: number; key: keyof typeof linkMessages }
export function eligibleSources(columns: PutDraftBody['columns']) {
  return columns.filter((c) => c.visible && c.sensitivity === 'none')
}
export function linkIssues(
  links: AuthorLink[],
  columns: PutDraftBody['columns'],
  targets: Record<string, LinkTarget>,
  checked: boolean,
  failed: boolean,
): LinkIssue[] {
  const sources = new Set(eligibleSources(columns).map((c) => c.name))
  return links.flatMap((link, index): LinkIssue[] => {
    if (
      !sources.has(link.trigger_column) ||
      Object.values(link.mapping).some((source) => !sources.has(source))
    )
      return [{ index, key: 'links.source_invalid' }]
    if (failed) return [{ index, key: 'links.check_failed' }]
    if (!checked) return [{ index, key: 'links.checking' }]
    const target = targets[link.target_report_id]
    if (!target) return [{ index, key: 'links.unavailable' }]
    if (link.target_param_contract_hash !== target.revision.param_contract_hash)
      return [{ index, key: 'links.contract_changed' }]
    const parameters = target.revision.parameters
    if (
      !Object.keys(link.mapping).length ||
      Object.keys(link.mapping).some(
        (name) => !parameters.some((p) => p.name === name),
      ) ||
      parameters.some(
        (p) =>
          p.required &&
          p.default_value == null &&
          (!Object.hasOwn(link.mapping, p.name) || !link.mapping[p.name]),
      )
    )
      return [{ index, key: 'links.mapping_invalid' }]
    return []
  })
}

export function useLinkContracts(
  links: AuthorLink[],
  columns: PutDraftBody['columns'],
  active: boolean,
  version: number,
) {
  const [targets, setTargets] = useState<Record<string, LinkTarget>>({})
  const [catalog, setCatalog] = useState<ReportCard[]>([])
  const [catalogLoaded, setCatalogLoaded] = useState(false)
  const [catalogFailed, setCatalogFailed] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const [checked, setChecked] = useState(false)
  const [failed, setFailed] = useState(false)
  const [pending, setPending] = useState(false)
  const generation = useRef(0)
  const mounted = useRef(true)
  const ids = [...new Set(links.map((l) => l.target_report_id))]
    .sort()
    .join(',')
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      generation.current++
    }
  }, [])

  async function check(currentLinks = links, currentColumns = columns) {
    const token = ++generation.current
    setPending(true)
    setChecked(false)
    setFailed(false)
    setCatalogLoaded(false)
    setCatalogFailed(false)
    let firstPageLoaded = false
    try {
      const wanted = new Set(currentLinks.map((l) => l.target_report_id))
      const found = new Map<string, ReportCard>()
      let next: string | undefined
      for (let pageIndex = 0; pageIndex < 10; pageIndex++) {
        const page = await api.reports({
          status: 'published',
          limit: 100,
          cursor: next,
        })
        if (token !== generation.current || !mounted.current) return null
        if (pageIndex === 0) {
          setCatalog(page.items)
          setCursor(page.next_cursor)
          firstPageLoaded = true
          setCatalogLoaded(true)
        }
        for (const report of page.items)
          if (wanted.has(report.report_id)) found.set(report.report_id, report)
        if (found.size === wanted.size || !page.next_cursor) break
        next = page.next_cursor
      }
      const resolved: Record<string, LinkTarget> = {}
      await Promise.all(
        [...found.values()].map(async (report) => {
          try {
            const view = await api.report(report.slug)
            if (view.report.status === 'published' && view.revision)
              resolved[report.report_id] = { ...view, revision: view.revision }
          } catch (error) {
            if (
              !(error instanceof ApiError) ||
              ![403, 404].includes(error.status)
            )
              throw error
          }
        }),
      )
      if (token !== generation.current || !mounted.current) return null
      setTargets(resolved)
      setChecked(true)
      return linkIssues(currentLinks, currentColumns, resolved, true, false)
    } catch {
      if (token !== generation.current || !mounted.current) return null
      setFailed(true)
      setCatalogFailed(!firstPageLoaded)
      return linkIssues(currentLinks, currentColumns, {}, false, true)
    } finally {
      if (token === generation.current && mounted.current) setPending(false)
    }
  }
  const lastCheck = useRef({ ids: '', version: 0 })
  useEffect(() => {
    const changed =
      lastCheck.current.ids !== ids || lastCheck.current.version !== version
    lastCheck.current = { ids, version }
    if (active || (ids && changed)) void check()
    // Only a new target collection, draft load, or tab opening needs network reads.
    // Source metadata and mapping are checked synchronously on every render.
  }, [active, ids, version])
  return {
    targets,
    catalog,
    catalogLoaded,
    catalogFailed,
    cursor,
    checked,
    pending,
    check,
    issues: linkIssues(links, columns, targets, checked, failed),
    remember: (target: LinkTarget) =>
      setTargets((current) => ({
        ...current,
        [target.report.report_id]: target,
      })),
  }
}
