import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useBlocker } from '@tanstack/react-router'
import {
  api,
  ApiError,
  type CreateReportBody,
  type EditorDraft,
  type PutDraftBody,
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
import { readRun, type RunResult } from '@/lib/report-data'
import { encodeState, wireValid } from '@/lib/report-state'
import { FormError, messageFor } from '@/lib/messages'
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
function replacement(
  draft: EditorDraft,
  sql: string,
  parameters: Parameter[],
): PutDraftBody {
  return {
    version: draft.version,
    sql_text: sql,
    visualization: draft.visualization,
    chart_config: draft.chart_config,
    sort_contract: draft.sort_contract,
    budget: draft.budget,
    export_budget: draft.export_budget,
    export_allowed: draft.export_allowed,
    parameters,
    columns: draft.columns,
    links: draft.links.map(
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
    document.getElementById(target)?.focus()
    onFocused(null)
  }, [target, onFocused])
  return null
}

export function AuthorEditorPage({
  slug,
  title,
  initialDraft,
  search,
  onNavigate,
}: {
  slug: string
  title: string
  initialDraft: EditorDraft
  search: AuthorSearch
  onNavigate: (
    search: AuthorSearch | ((previous: AuthorSearch) => AuthorSearch),
  ) => void
}) {
  const [draft, setDraft] = useState(initialDraft)
  const [sql, setSql] = useState(initialDraft.sql_text)
  const [rows, setRows] = useState(() => parameterRows(initialDraft.parameters))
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
  const [announcement, setAnnouncement] = useState(
    `Версия ${initialDraft.version}`,
  )
  const [conflicted, setConflicted] = useState(false)
  const [conflictKey, setConflictKey] = useState('draft.conflict')
  const [dialog, setDialog] = useState(false)
  const [server, setServer] = useState<EditorDraft | null>(null)
  const [conflictError, setConflictError] = useState<unknown>(null)
  const saveRef = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const saving = useRef(false)
  const previewing = useRef(false)
  const controller = useRef<AbortController | null>(null)
  const edits = useRef(0)
  // The live search for focusDesign(): the `search` prop captured when a
  // request started is stale once the author switches tabs mid-run.
  const latestSearch = useRef(search)
  latestSearch.current = search
  const dirty =
    sql !== draft.sql_text ||
    JSON.stringify(rows) !== JSON.stringify(parameterRows(draft.parameters))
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
  function changeRows(next: ParameterRow[]) {
    invalidate()
    setRows(next)
    setValues({})
  }
  useEffect(() => {
    heading.current?.focus()
  }, [])
  useBlocker({
    shouldBlockFn: ({ current, next }) =>
      dirty &&
      current.pathname !== next.pathname &&
      !window.confirm('Есть несохранённые изменения. Покинуть редактор?'),
    enableBeforeUnload: dirty,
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
    if (saving.current || conflicted || (previewing.current && !forPreview))
      return null
    let parameters: Parameter[]
    try {
      parameters = compileParameters(rows)
    } catch (error) {
      if (error instanceof ParameterDefinitionError) definitionFailure(error)
      return null
    }
    saving.current = true
    setPending(true)
    setError(null)
    setDefinitionError(null)
    const submitted = sql
    const submittedRows = JSON.stringify(rows)
    try {
      const saved = await api.saveDraft(
        slug,
        replacement(draft, submitted, parameters),
      )
      setDraft(saved)
      // Preserve edits made while the request was in flight.
      setSql((current) => (current === submitted ? saved.sql_text : current))
      setRows((current) =>
        JSON.stringify(current) === submittedRows
          ? parameterRows(saved.parameters)
          : current,
      )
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
          const index = parameters.findIndex(
            (item) => item.name === error.envelope.details.name,
          )
          if (index >= 0) focusDesign(`definition-${index}-name`)
        }
      }
      return null
    } finally {
      saving.current = false
      setPending(false)
    }
  }
  async function preview() {
    if (saving.current || previewing.current || conflicted) return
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
    previewing.current = true
    setPreviewPending(true)
    setResult(null)
    setCaptured(null)
    setError(null)
    setDiagnostic(null)
    const generation = edits.current
    const requestController = new AbortController()
    controller.current = requestController
    try {
      const source = dirty ? await save(true) : draft
      if (!source || generation !== edits.current) return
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
            aria-disabled={pending || previewPending || conflicted}
            onClick={() => void save()}
          >
            {pending ? 'Сохранение…' : 'Сохранить'}
          </Button>
          <Button
            variant="outline"
            aria-disabled={pending || previewPending || conflicted}
            aria-busy={previewPending}
            onClick={() => void preview()}
          >
            {previewPending ? 'Предпросмотр…' : 'Предпросмотр'}
          </Button>
        </div>
      </header>
      <p
        role="note"
        className="rounded-md border bg-secondary p-3 text-secondary-foreground"
      >
        Автор с правом can_use — привилегированный пользователь данных: SQL
        выполняется с правами выбранного источника.
      </p>
      <div role="status" aria-live="polite">
        {announcement}
        {dirty ? ' · Есть несохранённые изменения' : ' · Изменения сохранены'}
      </div>
      {error !== null && <StatusMessage error={error} />}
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
          onNavigate({
            ...search,
            tab: value === 'design' ? undefined : (value as AuthorTab),
          })
        }
      >
        <TabsList aria-label="Разделы редактора">
          {tabs.map(([id, label]) => (
            <TabsTrigger key={id} value={id} data-tab={id}>
              {label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="design" className="author-workspace pt-5">
          <FocusField target={focusTarget} onFocused={setFocusTarget} />
          <div className="min-w-0 space-y-5">
            <div className="space-y-2">
              <p id="sql-label" className="font-medium">
                SQL запроса
              </p>
              <SqlEditor
                value={sql}
                diagnostic={diagnostic}
                onChange={(value) => {
                  invalidate()
                  setSql(value)
                }}
                onPreview={() => void preview()}
              />
              <p className="muted text-sm">
                Ctrl+S — сохранить · Ctrl+Enter — предпросмотр
              </p>
            </div>
            <ParameterEditor
              rows={rows}
              onChange={changeRows}
              error={definitionError}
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
        </TabsContent>
        {tabs
          .filter(([id]) => id !== 'design')
          .map(([id, label]) => (
            <TabsContent key={id} value={id} className="py-6">
              <h2>{label}</h2>
              <p className="muted">
                Этот раздел будет реализован на следующем этапе.
              </p>
            </TabsContent>
          ))}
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
                  setSql(server.sql_text)
                  setRows(parameterRows(server.parameters))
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
