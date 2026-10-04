import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, type PutDraftBody, type ReportCard } from '@/api/client'
import {
  eligibleSources,
  linkMessages,
  type AuthorLink,
  type LinkIssue,
  type LinkTarget,
} from '@/lib/authoring-links'
import { Button } from './ui/button'
import { Input } from './ui/input'
import { Label } from './ui/label'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from './ui/dialog'
import { StatusMessage } from './status-message'

type Props = {
  links: AuthorLink[]
  columns: PutDraftBody['columns']
  captured: boolean
  targets: Record<string, LinkTarget>
  issues: LinkIssue[]
  catalog: ReportCard[]
  catalogLoaded: boolean
  catalogFailed: boolean
  cursor: string | null
  checking: boolean
  checked: boolean
  serverError: boolean
  onChange: (links: AuthorLink[]) => void
  onTarget: (target: LinkTarget) => void
  onCheck: () => void
}
export function AuthorLinks(props: Props) {
  const [editing, setEditing] = useState<number | null>(null)
  const [updating, setUpdating] = useState<number | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [refreshTarget, setRefreshTarget] = useState<LinkTarget | null>(null)
  const returnFocus = useRef<HTMLElement | null>(null)
  async function update(index: number) {
    const link = props.links[index]!
    const target = props.targets[link.target_report_id]
    if (!target || updating !== null) return
    returnFocus.current = document.activeElement as HTMLElement
    setUpdating(index)
    setError(null)
    try {
      const view = await api.report(target.report.slug)
      if (view.report.status !== 'published' || !view.revision) {
        props.onCheck()
        return
      }
      const current = { ...view, revision: view.revision }
      props.onTarget(current)
      setRefreshTarget(current)
      setEditing(index)
    } catch (error) {
      setError(error)
    } finally {
      setUpdating(null)
    }
  }
  return (
    <div className="space-y-4 min-w-0">
      <h2>Связи</h2>
      {props.serverError && (
        <p role="alert" data-message-key="invalid_link_source">
          Проверьте колонки, используемые в связях.
        </p>
      )}
      {error !== null && <StatusMessage error={error} />}
      {props.catalogFailed && (
        <p role="alert" data-message-key="links.catalog_failed">
          {linkMessages['links.catalog_failed']}
        </p>
      )}
      {!props.captured ? (
        <p role="status" data-message-key="draft.empty_columns">
          Сначала выполните предпросмотр, чтобы захватить колонки.
        </p>
      ) : (
        <>
          <Button
            id="link-add"
            onClick={() => {
              returnFocus.current = document.activeElement as HTMLElement
              setRefreshTarget(null)
              setEditing(-1)
            }}
          >
            Добавить связь
          </Button>
          {!props.links.length && (
            <p data-message-key="links.empty">{linkMessages['links.empty']}</p>
          )}
        </>
      )}
      {(props.links.length > 0 || props.checking) && (
        <p
          role="status"
          data-message-key={
            props.checking
              ? 'links.checking'
              : props.checked
                ? 'links.checked'
                : 'links.check_failed'
          }
        >
          {
            linkMessages[
              props.checking
                ? 'links.checking'
                : props.checked
                  ? 'links.checked'
                  : 'links.check_failed'
            ]
          }
        </p>
      )}
      {props.links.length > 0 && (
        <div
          className="author-links-scroll"
          role="region"
          aria-label="Связи черновика"
          tabIndex={0}
        >
          <table className="author-links-table">
            <caption className="sr-only">Упорядоченные связи черновика</caption>
            <thead>
              <tr>
                {[
                  'Колонка-триггер',
                  'Цель',
                  'Параметры цели',
                  'Подпись',
                  'Проверка',
                  'Действия',
                ].map((label) => (
                  <th key={label} scope="col">
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {props.links.map((link, index) => {
                const source = props.columns.find(
                  (c) => c.name === link.trigger_column,
                )
                const target = props.targets[link.target_report_id]
                const issue = props.issues.find((i) => i.index === index)
                return (
                  <tr
                    id={`author-link-${index}`}
                    key={index}
                    tabIndex={-1}
                    aria-describedby={issue ? `link-error-${index}` : undefined}
                  >
                    <th scope="row">
                      {source?.label ?? link.trigger_column}
                      <span className="author-column-type">
                        {link.trigger_column}
                      </span>
                    </th>
                    <td>
                      {target ? (
                        <>
                          {target.report.title}
                          <span className="author-column-type">
                            {target.report.slug}
                          </span>
                        </>
                      ) : (
                        <>ID {link.target_report_id}</>
                      )}
                    </td>
                    <td>
                      <ul>
                        {Object.entries(link.mapping).map(([name, column]) => (
                          <li key={name}>
                            {name} ← {column}
                          </li>
                        ))}
                      </ul>
                    </td>
                    <td>{link.label}</td>
                    <td>
                      {issue ? (
                        <p
                          id={`link-error-${index}`}
                          data-link-error
                          data-message-key={issue.key}
                        >
                          {linkMessages[issue.key]}
                        </p>
                      ) : (
                        'Совместима'
                      )}
                    </td>
                    <td>
                      <div className="flex flex-wrap gap-2">
                        <Button
                          variant="outline"
                          aria-label={`Изменить связь ${index + 1}`}
                          onClick={() => {
                            returnFocus.current =
                              document.activeElement as HTMLElement
                            setRefreshTarget(null)
                            setEditing(index)
                          }}
                        >
                          Изменить
                        </Button>
                        <Button
                          variant="outline"
                          aria-label={`Удалить связь ${index + 1}`}
                          onClick={() => {
                            props.onChange(
                              props.links.filter((_, n) => n !== index),
                            )
                            document.getElementById('link-add')?.focus()
                          }}
                        >
                          Удалить
                        </Button>
                        {issue?.key === 'links.contract_changed' && (
                          <Button
                            variant="outline"
                            disabled={updating !== null}
                            onClick={() => void update(index)}
                          >
                            Обновить контракт
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {(props.catalogFailed ||
        props.issues.some((i) => i.key === 'links.check_failed')) && (
        <Button variant="outline" onClick={props.onCheck}>
          Повторить проверку
        </Button>
      )}
      <Dialog
        open={editing !== null}
        onOpenChange={(open) => {
          if (!open) setEditing(null)
        }}
      >
        {editing !== null && (
          <DialogContent
            className="author-link-dialog"
            onCloseAutoFocus={(event) => {
              event.preventDefault()
              returnFocus.current?.focus()
            }}
          >
            <DialogTitle>
              {editing < 0 ? 'Добавить связь' : 'Изменить связь'}
            </DialogTitle>
            <DialogDescription>
              Выберите опубликованную цель и колонки для её параметров. Связь
              сохранится общим действием «Сохранить».
            </DialogDescription>
            <LinkForm
              {...props}
              index={editing}
              current={editing < 0 ? undefined : props.links[editing]}
              target={
                refreshTarget ??
                (editing < 0
                  ? null
                  : (props.targets[props.links[editing]!.target_report_id] ??
                    null))
              }
              onCancel={() => setEditing(null)}
              onApply={(link) => {
                props.onChange(
                  editing < 0
                    ? [...props.links, link]
                    : props.links.map((item, n) =>
                        n === editing ? link : item,
                      ),
                )
                setEditing(null)
              }}
            />
          </DialogContent>
        )}
      </Dialog>
    </div>
  )
}

function LinkForm({
  columns,
  links,
  current,
  target: initialTarget,
  index,
  catalog,
  catalogLoaded,
  catalogFailed,
  cursor: initialCursor,
  onTarget,
  onCheck,
  onApply,
  onCancel,
}: Props & {
  index: number
  current?: AuthorLink
  target: LinkTarget | null
  onApply: (link: AuthorLink) => void
  onCancel: () => void
}) {
  const sources = eligibleSources(columns)
  const [trigger, setTrigger] = useState(current?.trigger_column ?? '')
  const [label, setLabel] = useState(current?.label ?? '')
  const [target, setTarget] = useState(initialTarget)
  const [mapping, setMapping] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(current?.mapping ?? {}).filter(([name]) =>
        initialTarget?.revision.parameters.some((p) => p.name === name),
      ),
    ),
  )
  const [search, setSearch] = useState('')
  const [items, setItems] = useState(catalog)
  const [cursor, setCursor] = useState(initialCursor)
  const [pending, setPending] = useState(false)
  const [loadingTarget, setLoadingTarget] = useState(false)
  const [requestError, setRequestError] = useState<unknown>(null)
  const [issue, setIssue] = useState<{
    id: string
    key: keyof typeof linkMessages
  } | null>(null)
  const form = useRef<HTMLFormElement>(null)
  const selection = useRef(0)
  const searchGeneration = useRef(0)
  const mounted = useRef(true)
  const query = search.trim().slice(0, 256)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      selection.current++
    }
  }, [])
  useEffect(() => {
    const generation = ++searchGeneration.current
    const controller = new AbortController()
    if (!query) {
      setItems(catalog)
      setCursor(initialCursor)
      setPending(false)
      return
    }
    setPending(true)
    const timer = window.setTimeout(() => {
      void api
        .reports(
          { status: 'published', limit: 100, search: query || undefined },
          controller.signal,
        )
        .then((page) => {
          if (
            controller.signal.aborted ||
            generation !== searchGeneration.current
          )
            return
          setItems(page.items)
          setCursor(page.next_cursor)
          setRequestError(null)
        })
        .catch((error) => {
          if (!controller.signal.aborted) setRequestError(error)
        })
        .finally(() => {
          if (!controller.signal.aborted) setPending(false)
        })
    }, 300)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query, catalog, initialCursor])
  async function more() {
    if (!cursor || pending) return
    const generation = searchGeneration.current
    setPending(true)
    try {
      const page = await api.reports({
        status: 'published',
        limit: 100,
        search: query || undefined,
        cursor,
      })
      if (mounted.current && generation === searchGeneration.current) {
        setItems((previous) => [
          ...previous,
          ...page.items.filter(
            (item) => !previous.some((p) => p.report_id === item.report_id),
          ),
        ])
        setCursor(page.next_cursor)
        setRequestError(null)
      }
    } catch (error) {
      if (mounted.current && generation === searchGeneration.current)
        setRequestError(error)
    } finally {
      if (mounted.current && generation === searchGeneration.current)
        setPending(false)
    }
  }
  async function choose(report: ReportCard) {
    const token = ++selection.current
    setLoadingTarget(true)
    setTarget(null)
    setRequestError(null)
    try {
      const view = await api.report(report.slug)
      if (token !== selection.current || !mounted.current) return
      if (view.report.status !== 'published' || !view.revision) {
        fail('link-search', 'links.target_required')
        return
      }
      const target = { ...view, revision: view.revision }
      setTarget(target)
      setMapping({})
      onTarget(target)
      setIssue(null)
      window.requestAnimationFrame(() =>
        form.current
          ?.querySelector<HTMLSelectElement>('[data-link-mapping]')
          ?.focus(),
      )
    } catch (error) {
      if (token === selection.current && mounted.current) setRequestError(error)
    } finally {
      if (token === selection.current && mounted.current)
        setLoadingTarget(false)
    }
  }
  function fail(id: string, key: keyof typeof linkMessages) {
    setIssue({ id, key })
    document.getElementById(id)?.focus()
  }
  function field(id: string) {
    return {
      id,
      'aria-invalid': issue?.id === id,
      'aria-describedby': issue?.id === id ? 'link-form-error' : undefined,
    }
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    if (!sources.some((c) => c.name === trigger))
      return fail('link-trigger', 'links.trigger_required')
    if (!target || loadingTarget)
      return fail('link-search', 'links.target_required')
    for (const parameter of target.revision.parameters) {
      const id = `link-map-${parameter.name}`
      if (
        parameter.required &&
        parameter.default_value == null &&
        (!Object.hasOwn(mapping, parameter.name) || !mapping[parameter.name])
      )
        return fail(id, 'links.required_mapping')
      if (
        Object.hasOwn(mapping, parameter.name) &&
        mapping[parameter.name] &&
        !sources.some((c) => c.name === mapping[parameter.name])
      )
        return fail(id, 'links.source_invalid')
    }
    if (!Object.keys(mapping).length)
      return fail(
        target.revision.parameters.length
          ? `link-map-${target.revision.parameters[0]!.name}`
          : 'link-search',
        'links.mapping_required',
      )
    if ([...label.trim()].length < 1 || [...label.trim()].length > 256)
      return fail('link-label', 'links.label_invalid')
    if (
      links.some(
        (link, n) =>
          n !== index &&
          link.trigger_column === trigger &&
          link.target_report_id === target.report.report_id &&
          link.label === label,
      )
    )
      return fail('link-label', 'links.duplicate')
    onApply({
      trigger_column: trigger,
      target_report_id: target.report.report_id,
      target_param_contract_hash: target.revision.param_contract_hash,
      mapping,
      label,
      mode: 'navigate',
    })
  }
  return (
    <form ref={form} noValidate onSubmit={submit} className="space-y-4">
      {issue && (
        <p id="link-form-error" role="alert" data-message-key={issue.key}>
          {linkMessages[issue.key]}
        </p>
      )}
      {requestError !== null && <StatusMessage error={requestError} />}
      <div className="grid gap-2">
        <Label htmlFor="link-trigger">Колонка-триггер</Label>
        <select
          {...field('link-trigger')}
          autoFocus
          className="author-select"
          value={sources.some((c) => c.name === trigger) ? trigger : ''}
          onChange={(event) => setTrigger(event.target.value)}
        >
          <option value="">выберите колонку</option>
          {sources.map((c) => (
            <option key={c.name} value={c.name}>
              {c.label} ({c.name})
            </option>
          ))}
        </select>
      </div>
      <div className="grid gap-2">
        <Label htmlFor="link-search">Поиск цели</Label>
        <Input
          {...field('link-search')}
          value={search}
          maxLength={256}
          onChange={(event) => setSearch(event.target.value)}
        />
        {target && (
          <p>
            Цель: {target.report.title} · {target.report.slug}
          </p>
        )}
        <div
          className="author-link-picker"
          role="group"
          aria-label="Опубликованные цели"
          aria-busy={pending || loadingTarget}
        >
          {items.map((report) => (
            <Button
              key={report.report_id}
              type="button"
              variant="outline"
              disabled={loadingTarget || pending}
              onClick={() => void choose(report)}
            >
              {report.title} · {report.slug}
            </Button>
          ))}
          {!query && catalogFailed && (
            <>
              <p role="alert" data-message-key="links.catalog_failed">
                {linkMessages['links.catalog_failed']}
              </p>
              <Button type="button" variant="outline" onClick={onCheck}>
                Повторить проверку
              </Button>
            </>
          )}
          {!items.length &&
            !pending &&
            requestError === null &&
            (query ? !catalogFailed : catalogLoaded) && (
              <p>Опубликованные цели не найдены.</p>
            )}
          {cursor && (
            <Button
              type="button"
              variant="outline"
              disabled={pending}
              onClick={() => void more()}
            >
              Показать ещё
            </Button>
          )}
        </div>
      </div>
      {target && (
        <fieldset className="space-y-3">
          <legend>Параметры цели</legend>
          {target.revision.parameters.map((parameter) => (
            <div key={parameter.name} className="grid gap-2">
              <Label htmlFor={`link-map-${parameter.name}`}>
                Источник для {parameter.name}
              </Label>
              <p className="muted text-sm">
                {parameter.name} · {parameter.pg_type} ·{' '}
                {parameter.required ? 'обязательный' : 'необязательный'}
                {parameter.default_value != null
                  ? ' · есть значение по умолчанию'
                  : ''}
              </p>
              <select
                {...field(`link-map-${parameter.name}`)}
                data-link-mapping
                className="author-select"
                value={
                  Object.hasOwn(mapping, parameter.name)
                    ? mapping[parameter.name]
                    : ''
                }
                onChange={(event) =>
                  setMapping((previous) => {
                    const next = { ...previous }
                    if (event.target.value)
                      return { ...next, [parameter.name]: event.target.value }
                    delete next[parameter.name]
                    return next
                  })
                }
              >
                <option value="">не передавать</option>
                {sources.map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.label} ({c.name})
                  </option>
                ))}
              </select>
            </div>
          ))}
        </fieldset>
      )}
      <div className="grid gap-2">
        <Label htmlFor="link-label">Подпись связи</Label>
        <Input
          {...field('link-label')}
          value={label}
          onChange={(event) => setLabel(event.target.value)}
        />
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel}>
          Отмена
        </Button>
        <Button type="submit" disabled={loadingTarget}>
          Применить связь
        </Button>
      </DialogFooter>
    </form>
  )
}
