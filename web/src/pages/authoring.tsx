import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useBlocker, useNavigate } from '@tanstack/react-router'
import {
  api,
  ApiError,
  type CreateReportBody,
  type EditorDraft,
  type PutDraftBody,
  type ReportCard,
} from '@/api/client'
import type { AuthorSearch, AuthorTab } from '@/lib/authoring-state'
import { SqlEditor } from '@/components/sql-editor'
import {
  ParameterEditor,
  ParameterDefinitionError,
  compileParameters,
  parameterRows,
  type ParameterRow,
} from '@/components/parameter-editor'
import {
  ParameterFields,
  displayParameter,
  parameterWire,
} from '@/components/parameter-fields'
import { PreviewResult } from '@/components/preview-result'
import { AuthorPublication } from '@/components/author-publication'
import { AuthorAcl } from '@/components/author-acl'
import { ResultPage } from '@/pages/result'
import { AuthorLinks } from '@/components/author-links'
import {
  useLinkContracts,
  linkMessages,
  type AuthorLink,
  type LinkIssue,
} from '@/lib/authoring-links'
import {
  BudgetEditor,
  ColumnsEditor,
  VisualizationEditor,
} from '@/components/author-presentation'
import {
  presentationFrom,
  presentationBody,
  presentationError,
  type Presentation,
  type PresentationError,
} from '@/lib/authoring-presentation'
import { readRun, type RunResult } from '@/lib/report-data'
import { encodeState, wireValid } from '@/lib/report-state'
import { FormError, messageFor } from '@/lib/messages'
import { clearRollbackNotice, rollbackNotice } from '@/lib/rollback-notice'
import type { Parameter, Scalar } from '@/api/report-types'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from '@/components/ui/dialog'

function invalid() {
  return new ApiError(400, {
    error_class: 'invalid_request',
    message: '',
    details: { message_key: 'request.invalid' },
    trace_id: '',
  })
}

export function NewReportPage({
  choices,
  connectionId,
  onCreated,
}: {
  choices: Awaited<ReturnType<typeof api.connectionChoices>>
  connectionId?: string
  onCreated: (slug: string) => void
}) {
  const [form, setForm] = useState<CreateReportBody>({
    connection_id: connectionId ?? choices[0]?.connection_id ?? '',
    slug: '',
    title: '',
    description: '',
    folder: '',
  })
  const [error, setError] = useState<unknown>(null)
  const [field, setField] = useState<keyof CreateReportBody | null>(null)
  const [pending, setPending] = useState(false)
  const formRef = useRef<HTMLFormElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
  }, [])
  function fail(key: keyof CreateReportBody, error: unknown) {
    setError(error)
    setField(key)
    formRef.current?.querySelector<HTMLElement>(`[name="${key}"]`)?.focus()
  }
  async function submit(event: FormEvent) {
    event.preventDefault()
    if (pending) return
    if (!choices.some((choice) => choice.connection_id === form.connection_id))
      return fail('connection_id', invalid())
    if (
      !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(form.slug) ||
      form.slug.toLowerCase() === 'new'
    )
      return fail('slug', invalid())
    const title = form.title.replace(/^ +| +$/g, '')
    if (![...title].length || [...title].length > 256)
      return fail('title', invalid())
    if ([...form.folder].length > 512) return fail('folder', invalid())
    setPending(true)
    setError(null)
    setField(null)
    try {
      const draft = await api.createReport(form)
      onCreated(draft.slug)
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.envelope.error_class === 'conflict'
      )
        fail('slug', error)
      else if (
        error instanceof ApiError &&
        error.envelope.error_class === 'invalid_request'
      ) {
        const named = error.envelope.details.field
        fail(
          typeof named === 'string' && Object.hasOwn(form, named)
            ? (named as keyof CreateReportBody)
            : 'slug',
          invalid(),
        )
      } else setError(error)
    } finally {
      setPending(false)
    }
  }
  return (
    <section className="space-y-6">
      <div className="page-heading">
        <h1 ref={heading} tabIndex={-1}>
          Создать отчёт
        </h1>
        <p className="muted">
          Выберите источник и задайте название нового отчёта.
        </p>
      </div>
      {choices.length === 0 ? (
        <p role="status">
          Нет доступного источника данных. Обратитесь к администратору.
        </p>
      ) : (
        <form
          ref={formRef}
          onSubmit={(event) => void submit(event)}
          noValidate
          className="grid max-w-2xl gap-5"
        >
          {error !== null && (
            <div id="create-error">
              <StatusMessage error={error} />
              {field === 'slug' && form.slug.toLowerCase() === 'new' && (
                <p>
                  Slug «new» зарезервирован для создания отчёта. Выберите
                  другой.
                </p>
              )}
              {field === 'slug' &&
                error instanceof ApiError &&
                error.envelope.error_class === 'conflict' && (
                  <p>Этот slug уже занят. Выберите другой.</p>
                )}
            </div>
          )}
          <div className="grid gap-2">
            <Label htmlFor="connection_id">Источник данных</Label>
            <select
              id="connection_id"
              name="connection_id"
              className="author-select"
              value={form.connection_id}
              aria-invalid={field === 'connection_id'}
              aria-describedby={
                field === 'connection_id' ? 'create-error' : undefined
              }
              onChange={(e) =>
                setForm({ ...form, connection_id: e.target.value })
              }
            >
              {!choices.some(
                (item) => item.connection_id === form.connection_id,
              ) && (
                <option value={form.connection_id}>
                  Выберите доступный источник
                </option>
              )}
              {choices.map((choice) => (
                <option key={choice.connection_id} value={choice.connection_id}>
                  {choice.name}
                </option>
              ))}
            </select>
          </div>
          {(
            [
              ['slug', 'Slug'],
              ['title', 'Название'],
              ['description', 'Описание (необязательно)'],
              ['folder', 'Папка (необязательно)'],
            ] as const
          ).map(([key, label]) => (
            <div key={key} className="grid gap-2">
              <Label htmlFor={key}>{label}</Label>
              <Input
                id={key}
                name={key}
                value={form[key]}
                aria-invalid={field === key}
                aria-describedby={field === key ? 'create-error' : undefined}
                onChange={(e) => setForm({ ...form, [key]: e.target.value })}
              />
            </div>
          ))}
          <Button type="submit" disabled={pending}>
            {pending ? 'Создание…' : 'Создать отчёт'}
          </Button>
        </form>
      )}
    </section>
  )
}

const tabs: [AuthorTab, string][] = [
  ['design', 'Дизайн'],
  ['columns', 'Колонки'],
  ['visualization', 'Визуализация'],
  ['links', 'Связи'],
  ['acl', 'Права доступа'],
]
// Safe slugs of a publish 409, null for another error. The 409 names only
// reports the publisher sees (review 2026-10-24, finding 6): it may name none.
function incompatibleSlugs(error: unknown): string[] | null {
  if (
    !(error instanceof ApiError) ||
    error.envelope.details.message_key !== 'publication.incompatible_contract'
  )
    return null
  const links = error.envelope.details.links
  return Array.isArray(links)
    ? links.flatMap((link) =>
        link &&
        typeof link === 'object' &&
        'report_slug' in link &&
        typeof link.report_slug === 'string' &&
        /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(link.report_slug)
          ? [link.report_slug]
          : [],
      )
    : []
}
function replacement(
  draft: EditorDraft,
  sql: string,
  parameters: Parameter[],
  presentation: Presentation,
  links: AuthorLink[],
): PutDraftBody {
  return {
    version: draft.version,
    sql_text: sql,
    ...presentationBody(presentation),
    parameters,
    columns: presentation.columns.map((column) => ({
      ...column,
      is_link_trigger: links.some(
        (link) => link.trigger_column === column.name,
      ),
    })),
    links: links.map(
      ({
        label,
        mapping,
        mode,
        target_param_contract_hash,
        target_report_id,
        trigger_column,
      }) => ({
        label,
        mapping,
        mode,
        target_param_contract_hash,
        target_report_id,
        trigger_column,
      }),
    ),
  }
}
function FocusField({
  target,
  onFocused,
}: {
  target: string | null
  onFocused: (target: null) => void
}) {
  useEffect(() => {
    if (!target) return
    const panel = target.startsWith('first-')
      ? document.querySelector(`[data-author-panel="${target.slice(6)}"]`)
      : null
    const root =
      target === 'author-sql' || target === 'first-design'
        ? document.getElementById('author-sql')?.firstElementChild?.shadowRoot
        : null
    const control =
      root?.querySelector<HTMLElement>('[role="textbox"]') ??
      (panel
        ? panel.querySelector<HTMLElement>('input, select, textarea, button')
        : document.getElementById(target))
    if (control) {
      control.focus()
      onFocused(null)
    }
  }, [target, onFocused])
  return null
}

export function AuthorEditorPage({
  slug,
  title,
  initialDraft,
  initialReport,
  search,
  onNavigate,
}: {
  slug: string
  title: string
  initialDraft: EditorDraft
  initialReport: ReportCard
  search: AuthorSearch
  onNavigate: (
    search: AuthorSearch | ((previous: AuthorSearch) => AuthorSearch),
  ) => void
}) {
  const [draft, setDraft] = useState(initialDraft)
  const [report, setReport] = useState(initialReport)
  const currentReport = useRef(initialReport)
  const reportSequence = useRef(0)
  const appliedReport = useRef(0)
  function updateReport(
    next: ReportCard | ((current: ReportCard) => ReportCard),
  ) {
    appliedReport.current = ++reportSequence.current
    currentReport.current =
      typeof next === 'function' ? next(currentReport.current) : next
    setReport(currentReport.current)
  }
  async function refreshReport() {
    const ticket = ++reportSequence.current
    const view = await api.report(slug)
    if (ticket > appliedReport.current) {
      appliedReport.current = ticket
      currentReport.current = view.report
      setReport(view.report)
    }
    return currentReport.current
  }
  const [notFound, setNotFound] = useState(false)
  const [aclDirty, setAclDirty] = useState(false)
  const forcedExit = useRef(false)
  const navigate = useNavigate()
  const [links, setLinks] = useState(initialDraft.links)
  const linkEdits = useRef(0)
  const lastLinkFailure = useRef<LinkIssue | null>(null)
  const [linkServerError, setLinkServerError] = useState(false)
  const [sql, setSql] = useState(initialDraft.sql_text)
  const [rows, setRows] = useState(() => parameterRows(initialDraft.parameters))
  const [presentation, setPresentation] = useState(() =>
    presentationFrom(initialDraft),
  )
  const [presentationIssue, setPresentationIssue] =
    useState<PresentationError | null>(null)
  const presentationEdits = useRef(0)
  const [definitionError, setDefinitionError] =
    useState<ParameterDefinitionError | null>(null)
  const [focusTarget, setFocusTarget] = useState<string | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [previewPending, setPreviewPending] = useState(false)
  const [result, setResult] = useState<RunResult | null>(null)
  // The capture belongs to the server draft: a draft that already carries
  // columns and a fingerprint shows them right after load.
  const [captured, setCaptured] = useState<EditorDraft | null>(
    initialDraft.columns.length > 0 && initialDraft.schema_fingerprint
      ? initialDraft
      : null,
  )
  const [stale, setStale] = useState(false)
  const [diagnostic, setDiagnostic] = useState<{
    message: string
    position: { line: number; column: number } | null
  } | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  // The history screen opens the editor after a rollback and leaves a notice.
  const [rolledBack] = useState(() => rollbackNotice(slug))
  const [announcement, setAnnouncement] = useState(
    rolledBack === null
      ? `Версия ${initialDraft.version}`
      : `Черновик создан из r${rolledBack} · Версия ${initialDraft.version}`,
  )
  const [conflicted, setConflicted] = useState(false)
  const [publicationBusy, setPublicationBusy] = useState(false)
  const [conflictKey, setConflictKey] = useState('draft.conflict')
  const [dialog, setDialog] = useState(false)
  const [server, setServer] = useState<EditorDraft | null>(null)
  const [conflictError, setConflictError] = useState<unknown>(null)
  const saveRef = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const status = useRef<HTMLDivElement>(null)
  const saving = useRef(false)
  const previewing = useRef(false)
  const controller = useRef<AbortController | null>(null)
  const edits = useRef(0)
  // The live search for focusDesign(): the `search` prop captured when a
  // request started is stale once the author switches tabs mid-run.
  const latestSearch = useRef(search)
  latestSearch.current = search
  const contracts = useLinkContracts(
    links,
    presentation.columns,
    search.tab === 'links',
    draft.version,
  )
  const dirty =
    sql !== draft.sql_text ||
    JSON.stringify(rows) !== JSON.stringify(parameterRows(draft.parameters)) ||
    JSON.stringify(presentation) !== JSON.stringify(presentationFrom(draft)) ||
    JSON.stringify(links) !== JSON.stringify(draft.links)
  let parameters: Parameter[] = []
  try {
    parameters = compileParameters(rows)
  } catch {
    /* Invalid definitions are explained on Save/Preview. */
  }
  const fieldValues = Object.fromEntries(
    parameters.map((parameter) => [
      parameter.name,
      values[parameter.name] ??
        displayParameter(
          parameter,
          Object.hasOwn(search.params ?? {}, parameter.name)
            ? search.params![parameter.name]!
            : parameter.default_value,
        ),
    ]),
  )
  const paramsKey = encodeState(search.params ?? {})
  useEffect(() => {
    setValues({})
  }, [paramsKey])
  useEffect(
    () => () => {
      controller.current?.abort()
    },
    [],
  )
  function invalidate() {
    edits.current++
    setResult(null)
    setCaptured(null)
    setStale(true)
    setDiagnostic(null)
    setDefinitionError(null)
    setPresentationIssue(null)
    setFocusTarget(null)
    setError(null)
  }
  function focusDesign(id?: string) {
    // Read the tab through the live search: the `search` captured when the
    // request started is stale if the author switched tabs while it ran, and
    // the functional update keeps the `params` preview() has just written to
    // the URL. Without a tab there is nothing to leave — committing the same
    // href re-runs the editor loader (staleTime 0) on every failure.
    if (latestSearch.current.tab)
      onNavigate((previous) => ({ ...previous, tab: undefined }))
    setFocusTarget(id ?? null)
  }
  function definitionFailure(error: ParameterDefinitionError) {
    setDefinitionError(error)
    setError(invalid())
    focusDesign(`definition-${error.index}-${error.field}`)
  }
  function presentationFailure(issue: PresentationError) {
    setError(invalid())
    setPresentationIssue(issue)
    if ((latestSearch.current.tab ?? 'design') !== issue.tab)
      onNavigate((previous) => ({
        ...previous,
        tab: issue.tab === 'design' ? undefined : issue.tab,
      }))
    setFocusTarget(issue.id)
  }
  function changePresentation(next: Presentation) {
    presentationEdits.current++
    setPresentation(next)
    setPresentationIssue(null)
    setError(null)
  }
  function changeLinks(next: AuthorLink[]) {
    linkEdits.current++
    setLinks(next)
    setLinkServerError(false)
    setError(null)
  }
  function linkFailure(issue: LinkIssue) {
    lastLinkFailure.current = issue
    if (latestSearch.current.tab !== 'links')
      onNavigate((previous) => ({ ...previous, tab: 'links' }))
    setFocusTarget(`author-link-${issue.index}`)
    setAnnouncement(linkMessages[issue.key])
  }
  async function checkLinks() {
    if (!links.length) return true
    const issues = await contracts.check()
    if (issues === null) return false
    if (issues[0]) {
      linkFailure(issues[0])
      return false
    }
    return true
  }
  function invalidRequestFocus(details: Record<string, unknown>) {
    const location = details.field ?? details.loc
    const path =
      typeof location === 'string'
        ? location.split(/[.\[\]]/).filter(Boolean)
        : Array.isArray(location)
          ? location.map(String)
          : []
    if (path[0] === 'body') path.shift()
    const [group, index, key] = path
    if (
      group === 'links' ||
      details.message_key === 'invalid_link_source' ||
      (!path.length && links.length)
    ) {
      setLinkServerError(true)
      linkFailure({
        index: Number.isInteger(Number(index)) ? Number(index) : 0,
        key: 'invalid_link_source',
      })
      return
    }
    const columnIndex = presentation.columns.findIndex(
      (c) => c.name === (details.column ?? details.name),
    )
    if (group === 'columns' || columnIndex >= 0) {
      const n = group === 'columns' ? Number(index) : columnIndex
      const controlKey =
        group === 'columns'
          ? key === 'format' && path[3] === 'decimals'
            ? 'decimals'
            : (key ?? 'label')
          : (group ?? 'label')
      const fields = [
        'label',
        'format',
        'decimals',
        'visible',
        'sortable',
        'is_key',
        'sensitivity',
      ]
      if (
        Number.isInteger(n) &&
        presentation.columns[n] &&
        fields.includes(controlKey)
      )
        return presentationFailure({
          tab: 'columns',
          id: `column-${n}-${controlKey}`,
          reason: 'Проверьте настройки колонки.',
        })
    }
    if (
      group === 'chart_config' &&
      ['type', 'x', 'y', 'series', 'stacked'].includes(index ?? '')
    )
      return presentationFailure({
        tab: 'visualization',
        id: `chart-${index}`,
        reason: 'Проверьте настройки графика.',
      })
    if (group === 'visualization')
      return presentationFailure({
        tab: 'visualization',
        id: 'visualization-table',
        reason: 'Проверьте вид отчёта.',
      })
    if (
      (group === 'budget' || group === 'export_budget') &&
      index &&
      Object.hasOwn(presentation[group], index)
    )
      return presentationFailure({
        tab: 'design',
        id: `${group}-${index}`,
        reason: 'Проверьте лимит бюджета.',
      })
    if (
      group === 'sort_contract' &&
      index &&
      presentation.sort_contract?.[Number(index)]
    )
      return presentationFailure({
        tab: 'columns',
        id: `sort-${index}-${key ?? 'column'}`,
        reason: 'Проверьте контракт сортировки.',
      })
    const parameterIndex = parameters.findIndex((p) => p.name === details.name)
    if (parameterIndex >= 0)
      return focusDesign(`definition-${parameterIndex}-name`)
    if (group === 'parameters' && rows[Number(index)]) {
      const controls: Record<string, string> = {
        name: 'name',
        pg_type: 'type',
        default_value: 'default',
        allowed_values: 'allowed',
      }
      const controlKey = controls[key ?? '']
      return focusDesign(`definition-${index}-${controlKey ?? 'name'}`)
    }
    if (group === 'sql_text') return focusDesign('author-sql')
    if (group === 'export_allowed') return focusDesign('export-allowed')
    setFocusTarget(`first-${latestSearch.current.tab ?? 'design'}`)
  }
  function changeRows(next: ParameterRow[]) {
    invalidate()
    setRows(next)
    setValues({})
  }
  useEffect(() => {
    clearRollbackNotice()
    ;(rolledBack === null ? heading : status).current?.focus()
  }, [rolledBack])
  useBlocker({
    shouldBlockFn: ({ current, next }) =>
      !forcedExit.current &&
      !notFound &&
      (dirty || aclDirty) &&
      current.pathname !== next.pathname &&
      !window.confirm('Есть несохранённые изменения. Покинуть редактор?'),
    enableBeforeUnload: !forcedExit.current && !notFound && (dirty || aclDirty),
  })
  async function loadConflict() {
    setServer(null)
    setConflictError(null)
    setDialog(true)
    try {
      setServer(await api.draft(slug))
    } catch (error) {
      setConflictError(error)
    }
  }
  async function save(forPreview = false): Promise<EditorDraft | null> {
    if (
      publicationBusy ||
      saving.current ||
      conflicted ||
      (previewing.current && !forPreview)
    )
      return null
    if (contracts.issues[0] && contracts.issues[0].key !== 'links.checking') {
      linkFailure(contracts.issues[0])
      return null
    }
    let parameters: Parameter[]
    try {
      parameters = compileParameters(rows)
    } catch (error) {
      if (error instanceof ParameterDefinitionError) definitionFailure(error)
      return null
    }
    const issue = presentationError(presentation)
    if (issue) {
      presentationFailure(issue)
      return null
    }
    saving.current = true
    setPending(true)
    setError(null)
    setDefinitionError(null)
    setPresentationIssue(null)
    const submitted = sql
    const submittedRows = JSON.stringify(rows)
    const submittedPresentation = JSON.stringify(presentation)
    const submittedLinks = JSON.stringify(links)
    const linkGeneration = linkEdits.current
    const presentationGeneration = presentationEdits.current
    const generation = edits.current
    try {
      if (
        !(await checkLinks()) ||
        linkGeneration !== linkEdits.current ||
        presentationGeneration !== presentationEdits.current ||
        generation !== edits.current
      )
        return null
      const saved = await api.saveDraft(
        slug,
        replacement(draft, submitted, parameters, presentation, links),
      )
      setDraft(saved)
      setLinks((current) =>
        JSON.stringify(current) === submittedLinks ? saved.links : current,
      )
      setLinkServerError(false)
      // Preserve edits made while the request was in flight.
      setSql((current) => (current === submitted ? saved.sql_text : current))
      setRows((current) =>
        JSON.stringify(current) === submittedRows
          ? parameterRows(saved.parameters)
          : current,
      )
      setPresentation((current) =>
        JSON.stringify(current) === submittedPresentation
          ? presentationFrom(saved)
          : current,
      )
      if (
        !forPreview &&
        generation === edits.current &&
        saved.schema_fingerprint
      )
        setCaptured(saved)
      setAnnouncement(`Версия ${saved.version} сохранена`)
      return saved
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        error.envelope.error_class === 'conflict'
      ) {
        setConflicted(true)
        setConflictKey('draft.conflict')
        await loadConflict()
      } else {
        setError(
          error instanceof ApiError &&
            error.envelope.error_class === 'invalid_request'
            ? invalid()
            : error,
        )
        if (
          error instanceof ApiError &&
          error.envelope.error_class === 'invalid_request'
        ) {
          invalidRequestFocus(error.envelope.details)
        }
      }
      return null
    } finally {
      saving.current = false
      setPending(false)
    }
  }
  async function preview() {
    if (publicationBusy || saving.current || previewing.current || conflicted)
      return
    let specs: Parameter[]
    try {
      specs = compileParameters(rows)
    } catch (error) {
      if (error instanceof ParameterDefinitionError) definitionFailure(error)
      return
    }
    const params: Record<string, Scalar> = {}
    for (const parameter of specs) {
      const wire = parameterWire(parameter, fieldValues[parameter.name] ?? '')
      if (
        !wireValid(parameter, wire) ||
        (wire !== null &&
          parameter.allowed_values &&
          !parameter.allowed_values.includes(wire))
      ) {
        setError(new FormError('run.invalid_parameter', parameter.name))
        focusDesign(`preview-${parameter.name}`)
        return
      }
      params[parameter.name] = wire
    }
    const issue = presentationError(presentation)
    if (issue) {
      presentationFailure(issue)
      return
    }
    previewing.current = true
    setPreviewPending(true)
    setError(null)
    setDiagnostic(null)
    const generation = edits.current
    const presentationGeneration = presentationEdits.current
    const requestController = new AbortController()
    controller.current = requestController
    try {
      const source = dirty ? await save(true) : draft
      if (!source || generation !== edits.current) return
      setResult(null)
      setCaptured(null)
      onNavigate((previous) => ({
        ...previous,
        params: Object.keys(params).length ? params : undefined,
      }))
      const response = await api.preview(
        slug,
        { version: source.version, parameters: params },
        requestController.signal,
      )
      const nextResult = await readRun(response, 0, 200)
      const next = await api.draft(slug, requestController.signal)
      if (next.version !== source.version + 1 || !next.schema_fingerprint)
        throw new ApiError(409, {
          error_class: 'draft_conflict',
          message: '',
          details: { message_key: 'run.draft_conflict' },
          trace_id: nextResult.traceId,
        })
      setDraft(next)
      setAnnouncement(`Версия ${next.version} · Предпросмотр завершён`)
      if (generation === edits.current) {
        setSql(next.sql_text)
        setRows(parameterRows(next.parameters))
        setLinks((current) =>
          JSON.stringify(current) === JSON.stringify(source.links)
            ? next.links
            : current,
        )
        setPresentation((current) =>
          presentationGeneration === presentationEdits.current
            ? presentationFrom(next)
            : {
                ...current,
                columns: next.columns.map((c) => {
                  const edited = current.columns.find(
                    (item) =>
                      item.name === c.name &&
                      item.pg_type === c.pg_type &&
                      item.position === c.position,
                  )
                  return edited ?? c
                }),
              },
        )
        setResult(nextResult)
        setCaptured(next)
        setStale(false)
      }
    } catch (error) {
      if (requestController.signal.aborted) return
      if (
        error instanceof ApiError &&
        error.envelope.error_class === 'draft_conflict'
      ) {
        // The conflict block and the dialog carry the message; a StatusMessage
        // on top would announce it twice.
        setConflicted(true)
        setConflictKey('run.draft_conflict')
        await loadConflict()
      } else {
        setError(error)
        if (error instanceof ApiError) {
          if (error.envelope.error_class === 'invalid_parameter') {
            const name = error.envelope.details.name
            if (typeof name === 'string') focusDesign(`preview-${name}`)
          } else if (
            error.envelope.error_class === 'sql_rejected' &&
            generation === edits.current
          ) {
            const position = error.envelope.details.position
            focusDesign()
            setDiagnostic({
              message: messageFor(error).text,
              position:
                position &&
                typeof position === 'object' &&
                'line' in position &&
                'column' in position &&
                typeof position.line === 'number' &&
                typeof position.column === 'number'
                  ? { line: position.line, column: position.column }
                  : null,
            })
          }
        }
      }
    } finally {
      previewing.current = false
      setPreviewPending(false)
      controller.current = null
    }
  }
  const saveAction = useRef(save)
  saveAction.current = save
  const previewAction = useRef(preview)
  previewAction.current = preview
  useEffect(() => {
    function key(event: KeyboardEvent) {
      // The SQL editor handles Ctrl+Enter itself and only preventDefaults the
      // event; a second Preview from here would run after an inserted blank line.
      if (event.defaultPrevented) return
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        if (!dialog) void saveAction.current()
      }
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
        event.preventDefault()
        if (!dialog) void previewAction.current()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [dialog])
  const active = search.tab ?? 'design'
  const incompatible = incompatibleSlugs(error)
  if (notFound) return <ResultPage />
  return (
    <section className="author-page space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="eyebrow">Редактор отчёта</p>
          <h1 ref={heading} tabIndex={-1}>
            {title}
          </h1>
          <p className="muted break-all">{slug}</p>
        </div>
        <div className="author-actions">
          <Button
            ref={saveRef}
            data-author-save
            aria-disabled={
              pending || previewPending || conflicted || publicationBusy
            }
            onClick={() => void save()}
          >
            {pending ? 'Сохранение…' : 'Сохранить'}
          </Button>
          <Button
            id="author-preview"
            variant="outline"
            aria-disabled={
              pending || previewPending || conflicted || publicationBusy
            }
            aria-busy={previewPending}
            onClick={() => void preview()}
          >
            {previewPending ? 'Предпросмотр…' : 'Предпросмотр'}
          </Button>
          <Button asChild variant="outline">
            <Link to="/authoring/$slug/history" params={{ slug }} search={{}}>
              История
            </Link>
          </Button>
          <AuthorPublication
            report={report}
            onReport={updateReport}
            onRefresh={refreshReport}
            slug={slug}
            draft={draft}
            dirty={dirty}
            busy={pending || previewPending || conflicted}
            onBusy={setPublicationBusy}
            onBeforeSeal={checkLinks}
            onSealBlocked={() => {
              if (lastLinkFailure.current) linkFailure(lastLinkFailure.current)
            }}
            onDraft={(next) => {
              if (next.version !== draft.version) {
                setConflicted(true)
                setConflictKey('draft.conflict')
                void loadConflict()
              } else {
                setDraft(next)
                setError(null)
              }
            }}
            onAnnounce={setAnnouncement}
            onFailure={async (error, action) => {
              if (!(error instanceof ApiError)) {
                setError(error)
                return
              }
              const details = error.envelope.details
              const key = details.message_key
              if (
                action === 'seal' &&
                error.envelope.error_class === 'conflict'
              ) {
                if (key === 'resource.conflict') {
                  try {
                    const fresh = await api.draft(slug)
                    const issues = await contracts.check(
                      fresh.links,
                      fresh.columns,
                    )
                    if (issues?.[0]) {
                      setError(error)
                      linkFailure(issues[0])
                      return
                    }
                  } catch (refreshError) {
                    setError(refreshError)
                  }
                }
                setConflicted(true)
                setConflictKey('draft.conflict')
                void loadConflict()
                return
              }
              setError(error)
              if (
                key === 'seal.sort_contract_required' ||
                key === 'seal.invalid_sort_contract'
              ) {
                if (latestSearch.current.tab !== 'columns')
                  onNavigate((previous) => ({ ...previous, tab: 'columns' }))
                setFocusTarget(
                  presentation.sort_contract?.length
                    ? 'sort-0-column'
                    : presentation.columns.some((column) => column.sortable)
                      ? 'sort-add'
                      : 'column-0-sortable',
                )
              } else if (key === 'seal.invalid_presentation') {
                if (latestSearch.current.tab !== 'visualization')
                  onNavigate((previous) => ({
                    ...previous,
                    tab: 'visualization',
                  }))
                setFocusTarget('visualization-table')
              } else if (key === 'seal.preview_required') {
                focusDesign('author-preview')
              } else if (error.envelope.error_class === 'sql_rejected') {
                focusDesign('author-sql')
                const position = details.position
                setDiagnostic({
                  message: messageFor(error).text,
                  position:
                    position &&
                    typeof position === 'object' &&
                    'line' in position &&
                    'column' in position &&
                    typeof position.line === 'number' &&
                    typeof position.column === 'number'
                      ? { line: position.line, column: position.column }
                      : null,
                })
              }
            }}
          />
        </div>
      </header>
      <p
        role="note"
        className="rounded-md border bg-secondary p-3 text-secondary-foreground"
      >
        Автор с правом can_use — привилегированный пользователь данных: SQL
        выполняется с правами выбранного источника.
      </p>
      <div ref={status} role="status" aria-live="polite" tabIndex={-1}>
        {announcement}
        {dirty ? ' · Есть несохранённые изменения' : ' · Изменения сохранены'}
      </div>
      {error !== null && (
        <StatusMessage
          error={
            incompatible?.length === 0
              ? new FormError('publication.incompatible_contract_hidden')
              : error
          }
        />
      )}
      {incompatible !== null && incompatible.length > 0 && (
        <ul aria-label="Отчёты с несовместимыми контрактами">
          {incompatible.map((slug, index) => (
            <li key={index}>{slug}</li>
          ))}
        </ul>
      )}
      {conflicted && (
        <div className="space-y-2">
          <p role="alert" data-message-key={conflictKey}>
            {conflictKey === 'draft.conflict'
              ? 'Черновик изменён в другой сессии. Перезагрузите его перед сохранением.'
              : 'Версия черновика изменилась во время предпросмотра. Перезагрузите черновик и повторите.'}
          </p>
          <Button variant="outline" onClick={() => void loadConflict()}>
            Разрешить конфликт
          </Button>
        </div>
      )}
      <Tabs
        value={active}
        onValueChange={(value) =>
          onNavigate((previous) => ({
            ...previous,
            tab: value === 'design' ? undefined : (value as AuthorTab),
          }))
        }
      >
        <TabsList aria-label="Разделы редактора">
          {tabs.map(([id, label]) => (
            <TabsTrigger key={id} value={id} data-tab={id}>
              {label}
              {id === 'links' &&
              (linkServerError ||
                contracts.issues.some(
                  (issue) => issue.key !== 'links.checking',
                ))
                ? ' — есть ошибки'
                : ''}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent
          value="design"
          data-author-panel="design"
          className="author-workspace pt-5"
        >
          <div className="min-w-0 space-y-5">
            <div className="space-y-2">
              <p id="sql-label" className="font-medium">
                SQL запроса
              </p>
              <div id="author-sql">
                <SqlEditor
                  value={sql}
                  diagnostic={diagnostic}
                  onChange={(value) => {
                    invalidate()
                    setSql(value)
                  }}
                  onPreview={() => void preview()}
                />
              </div>
              <p className="muted text-sm">
                Ctrl+S — сохранить · Ctrl+Enter — предпросмотр
              </p>
            </div>
            <ParameterEditor
              rows={rows}
              onChange={changeRows}
              error={definitionError}
            />
            <BudgetEditor
              value={presentation}
              onChange={changePresentation}
              error={presentationIssue}
            />
          </div>
          <aside className="min-w-0 space-y-4 rounded-md border bg-card p-4 self-start">
            <h2>Предпросмотр</h2>
            <form
              aria-label="Параметры предпросмотра"
              noValidate
              onSubmit={(event) => {
                event.preventDefault()
                void preview()
              }}
            >
              <ParameterFields
                prefix="preview"
                parameters={parameters}
                values={fieldValues}
                onChange={(name, value) => {
                  invalidate()
                  setValues((current) => ({ ...current, [name]: value }))
                }}
              />
            </form>
            {previewPending ? (
              <p role="status" data-message-key="common.loading">
                Загрузка…
              </p>
            ) : (
              !captured && (
                <p role="status" data-message-key="draft.empty_columns">
                  {stale ? 'Предпросмотр устарел. ' : ''}Сначала выполните
                  предпросмотр, чтобы захватить колонки.
                </p>
              )
            )}
            {result && <PreviewResult result={result} />}
            {captured && (
              <section aria-label="Захваченные колонки" className="space-y-2">
                <h3>Захваченные колонки</h3>
                <ul className="text-sm">
                  {captured.columns.map((column) => (
                    <li key={column.name} className="break-all">
                      {column.name} · {column.pg_type}
                    </li>
                  ))}
                </ul>
                <p className="muted text-sm">
                  Отпечаток схемы:{' '}
                  <code title={captured.schema_fingerprint ?? undefined}>
                    {captured.schema_fingerprint?.slice(0, 12)}
                  </code>
                </p>
              </section>
            )}
          </aside>
          <FocusField target={focusTarget} onFocused={setFocusTarget} />
        </TabsContent>
        <TabsContent
          value="columns"
          data-author-panel="columns"
          className="py-6 min-w-0"
        >
          <FocusField target={focusTarget} onFocused={setFocusTarget} />
          {captured ? (
            <ColumnsEditor
              triggers={links.map((link) => link.trigger_column)}
              value={presentation}
              onChange={changePresentation}
              error={presentationIssue}
            />
          ) : (
            <>
              <h2>Колонки</h2>
              <p role="status" data-message-key="draft.empty_columns">
                Сначала выполните предпросмотр, чтобы захватить колонки.
              </p>
            </>
          )}
        </TabsContent>
        <TabsContent
          value="visualization"
          data-author-panel="visualization"
          className="py-6 min-w-0"
        >
          <FocusField target={focusTarget} onFocused={setFocusTarget} />
          <VisualizationEditor
            value={presentation}
            onChange={changePresentation}
            error={presentationIssue}
            result={result}
            onInvalid={presentationFailure}
          />
        </TabsContent>
        <TabsContent
          value="links"
          data-author-panel="links"
          className="py-6 min-w-0"
        >
          <AuthorLinks
            links={links}
            columns={presentation.columns}
            captured={!!captured}
            targets={contracts.targets}
            issues={contracts.issues}
            catalog={contracts.catalog}
            catalogLoaded={contracts.catalogLoaded}
            catalogFailed={contracts.catalogFailed}
            cursor={contracts.cursor}
            checking={contracts.pending}
            checked={contracts.checked}
            serverError={linkServerError}
            onChange={changeLinks}
            onTarget={contracts.remember}
            onCheck={() => void contracts.check()}
          />
          <FocusField target={focusTarget} onFocused={setFocusTarget} />
        </TabsContent>
        <TabsContent
          value="acl"
          data-author-panel="acl"
          className="py-6"
          forceMount
          hidden={active !== 'acl'}
        >
          <AuthorAcl
            slug={slug}
            active={active === 'acl'}
            allowed={report.capabilities.can_manage_acl}
            onDenied={() =>
              updateReport((current) => ({
                ...current,
                capabilities: {
                  ...current.capabilities,
                  can_manage_acl: false,
                },
              }))
            }
            onNotFound={() => setNotFound(true)}
            onForbidden={() => {
              forcedExit.current = true
              setAclDirty(false)
              void navigate({ to: '/403', replace: true })
            }}
            onDirty={setAclDirty}
            onRefresh={refreshReport}
          />
        </TabsContent>
      </Tabs>
      <Dialog open={dialog} onOpenChange={setDialog}>
        <DialogContent
          className="author-conflict"
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            saveRef.current?.focus()
          }}
        >
          <DialogTitle>Конфликт версий черновика</DialogTitle>
          <DialogDescription data-message-key={conflictKey}>
            {conflictKey === 'draft.conflict'
              ? 'Черновик изменён в другой сессии. Перезагрузите его перед сохранением.'
              : 'Версия черновика изменилась во время предпросмотра. Перезагрузите черновик и повторите.'}
          </DialogDescription>
          {server ? (
            <div className="author-comparison">
              <div>
                <Label htmlFor="local-sql">Ваш SQL</Label>
                <textarea id="local-sql" readOnly value={sql} />
              </div>
              <div>
                <Label htmlFor="server-sql">SQL другой сессии</Label>
                <textarea id="server-sql" readOnly value={server.sql_text} />
              </div>
            </div>
          ) : conflictError !== null ? (
            <StatusMessage error={conflictError} />
          ) : (
            <p role="status">Загрузка…</p>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setDialog(false)}>
              Отмена
            </Button>
            {conflictError !== null && (
              <Button variant="outline" onClick={() => void loadConflict()}>
                Повторить загрузку
              </Button>
            )}
            <Button
              disabled={!server}
              onClick={() => {
                if (server) {
                  setDraft(server)
                  setLinks(server.links)
                  setLinkServerError(false)
                  setSql(server.sql_text)
                  setRows(parameterRows(server.parameters))
                  setPresentation(presentationFrom(server))
                  setPresentationIssue(null)
                  setValues({})
                  setResult(null)
                  setCaptured(
                    server.columns.length > 0 && server.schema_fingerprint
                      ? server
                      : null,
                  )
                  setDiagnostic(null)
                  setDefinitionError(null)
                  setConflicted(false)
                  setError(null)
                  setAnnouncement(`Версия ${server.version} загружена`)
                  setDialog(false)
                }
              }}
            >
              Загрузить актуальную версию
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}
