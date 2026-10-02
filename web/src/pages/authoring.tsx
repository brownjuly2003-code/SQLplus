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
function replacement(draft: EditorDraft, sql: string): PutDraftBody {
  return {
    version: draft.version,
    sql_text: sql,
    visualization: draft.visualization,
    chart_config: draft.chart_config,
    sort_contract: draft.sort_contract,
    budget: draft.budget,
    export_budget: draft.export_budget,
    export_allowed: draft.export_allowed,
    parameters: draft.parameters,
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
  onNavigate: (search: AuthorSearch) => void
}) {
  const [draft, setDraft] = useState(initialDraft)
  const [sql, setSql] = useState(initialDraft.sql_text)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [announcement, setAnnouncement] = useState(
    `Версия ${initialDraft.version}`,
  )
  const [conflicted, setConflicted] = useState(false)
  const [dialog, setDialog] = useState(false)
  const [server, setServer] = useState<EditorDraft | null>(null)
  const [conflictError, setConflictError] = useState<unknown>(null)
  const saveRef = useRef<HTMLButtonElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const saving = useRef(false)
  const dirty = sql !== draft.sql_text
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
  async function save() {
    if (saving.current || conflicted) return
    saving.current = true
    setPending(true)
    setError(null)
    const submitted = sql
    try {
      const saved = await api.saveDraft(slug, replacement(draft, submitted))
      setDraft(saved)
      // Preserve edits made while the request was in flight.
      setSql((current) => (current === submitted ? saved.sql_text : current))
      setAnnouncement(`Версия ${saved.version} сохранена`)
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 409 &&
        error.envelope.error_class === 'conflict'
      ) {
        setConflicted(true)
        await loadConflict()
      } else
        setError(
          error instanceof ApiError &&
            error.envelope.error_class === 'invalid_request'
            ? invalid()
            : error,
        )
    } finally {
      saving.current = false
      setPending(false)
    }
  }
  const saveAction = useRef(save)
  saveAction.current = save
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        if (!dialog) void saveAction.current()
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
            aria-disabled={pending || conflicted}
            onClick={() => void save()}
          >
            {pending ? 'Сохранение…' : 'Сохранить'}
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
          <p role="alert" data-message-key="draft.conflict">
            Черновик изменён в другой сессии. Перезагрузите его перед
            сохранением.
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
          <div className="min-w-0 space-y-2">
            <p id="sql-label" className="font-medium">
              SQL запроса
            </p>
            <SqlEditor value={sql} onChange={setSql} />
          </div>
          <aside className="min-w-0 space-y-3 rounded-md border bg-card p-4">
            <h2>Черновик</h2>
            <p className="muted">
              Сохраните SQL, чтобы зафиксировать новую версию. Параметры и
              предпросмотр появятся на следующем этапе.
            </p>
            <p className="muted">
              Сохранение: Ctrl+S. Отмена изменения: Ctrl+Z.
            </p>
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
          <DialogDescription data-message-key="draft.conflict">
            Черновик изменён в другой сессии. Перезагрузите его перед
            сохранением.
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
