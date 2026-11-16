import { useEffect, useRef, useState } from 'react'
import {
  api,
  ApiError,
  type AclPrincipalChoice,
  type ReportAclEntry,
  type ReportCard,
} from '@/api/client'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { StatusMessage } from '@/components/status-message'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'

const roles = {
  admin: 'Все администраторы',
  author: 'Все авторы',
  viewer: 'Все зрители',
}
const capabilities = [
  ['can_view', 'Просмотр'],
  ['can_view_pii', 'Просмотр персональных данных'],
  ['can_export', 'Экспорт'],
  ['can_edit', 'Редактирование'],
  ['can_publish', 'Публикация'],
  ['can_manage_acl', 'Управление ACL'],
] as const
const key = (entry: ReportAclEntry) =>
  entry.role === null ? `user:${entry.user_id}` : `role:${entry.role}`
const signature = (entries: ReportAclEntry[]) =>
  JSON.stringify(
    entries
      .map((e) => [key(e), ...capabilities.map(([c]) => e[c])])
      .sort((a, b) => String(a[0]).localeCompare(String(b[0]))),
  )
const newEntry = (
  role: ReportAclEntry['role'],
  user_id: ReportAclEntry['user_id'],
): ReportAclEntry => ({
  role,
  user_id,
  can_view: false,
  can_view_pii: false,
  can_export: false,
  can_edit: false,
  can_publish: false,
  can_manage_acl: false,
})

export function AuthorAcl({
  slug,
  active,
  allowed,
  onDenied,
  onNotFound,
  onForbidden,
  onDirty,
  onRefresh,
}: {
  slug: string
  active: boolean
  allowed: boolean
  onDenied: () => void
  onNotFound: () => void
  onForbidden: () => void
  onDirty: (dirty: boolean) => void
  onRefresh: () => Promise<ReportCard>
}) {
  const [loaded, setLoaded] = useState<ReportAclEntry[] | null>(null)
  const [entries, setEntries] = useState<ReportAclEntry[]>([])
  const [names, setNames] = useState(new Map<string, AclPrincipalChoice>())
  const [directoryReady, setDirectoryReady] = useState(false)
  const [directoryError, setDirectoryError] = useState<unknown>(null)
  const [loadError, setLoadError] = useState<unknown>(null)
  const [error, setError] = useState<unknown>(null)
  const [refreshError, setRefreshError] = useState<unknown>(null)
  const [loading, setLoading] = useState(false)
  const [pending, setPending] = useState(false)
  const [dialog, setDialog] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  const [role, setRole] = useState<ReportAclEntry['role']>(null)
  const [search, setSearch] = useState('')
  const [choices, setChoices] = useState<AclPrincipalChoice[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [pickerReady, setPickerReady] = useState(false)
  const [pickerPending, setPickerPending] = useState(false)
  const [pickerError, setPickerError] = useState<unknown>(null)
  const [pickerRetry, setPickerRetry] = useState(0)
  const save = useRef<HTMLButtonElement>(null)
  const roleSelect = useRef<HTMLSelectElement>(null)
  const viewControls = useRef(new Map<string, HTMLInputElement>())
  const removeControls = useRef(new Map<string, HTMLButtonElement>())
  const focusAfterEdit = useRef<{ principal: string; remove: boolean } | null>(
    null,
  )
  const submitting = useRef(false)
  const confirmed = useRef(false)
  const loadingRef = useRef(false)
  const denied = useRef(!allowed)
  const aclController = useRef<AbortController | null>(null)
  const directoryController = useRef<AbortController | null>(null)
  const pickerController = useRef<AbortController | null>(null)

  function clear() {
    denied.current = true
    aclController.current?.abort()
    directoryController.current?.abort()
    pickerController.current?.abort()
    setLoaded(null)
    setEntries([])
    setNames(new Map())
    setChoices([])
    setCursor(null)
    setDirectoryReady(false)
    setPickerReady(false)
    setSearch('')
    setRole(null)
    setDialog(false)
    setLoadError(null)
    setDirectoryError(null)
    setPickerError(null)
    setError(null)
  }
  function refusal(error: unknown) {
    if (!(error instanceof ApiError)) return false
    if (error.status === 404) {
      clear()
      onNotFound()
      return true
    }
    if (error.status === 403 && error.envelope.error_class === 'denied') {
      clear()
      setAnnouncement('')
      onDenied()
      void refresh()
      return true
    }
    return false
  }
  async function refresh() {
    setRefreshError(null)
    try {
      const report = await onRefresh()
      if (!report.capabilities.can_edit) {
        clear()
        onForbidden()
      } else if (!report.capabilities.can_manage_acl) clear()
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        clear()
        onNotFound()
      } else if (
        error instanceof ApiError &&
        error.status === 403 &&
        error.envelope.error_class === 'denied'
      ) {
        clear()
        onForbidden()
      } else setRefreshError(error)
    }
  }
  useEffect(() => {
    if (!allowed) clear()
    else denied.current = false
  }, [allowed])
  useEffect(
    () => () => {
      denied.current = true
      aclController.current?.abort()
      directoryController.current?.abort()
      pickerController.current?.abort()
    },
    [],
  )

  async function resolveNames(value: ReportAclEntry[]) {
    directoryController.current?.abort()
    const controller = new AbortController()
    directoryController.current = controller
    setDirectoryError(null)
    setDirectoryReady(false)
    const missing = new Set(
      value.flatMap((e) => (e.user_id ? [e.user_id] : [])),
    )
    const found = new Map<string, AclPrincipalChoice>()
    let cursor: string | undefined
    try {
      for (let pageNumber = 0; pageNumber < 10; pageNumber++) {
        const page = await api.aclPrincipals(
          slug,
          '',
          cursor,
          controller.signal,
        )
        if (denied.current || controller.signal.aborted) return
        for (const user of page.items) {
          found.set(user.user_id, user)
          missing.delete(user.user_id)
        }
        if (!missing.size || !page.next_cursor) break
        cursor = page.next_cursor
      }
      setNames(found)
      setDirectoryReady(true)
    } catch (error) {
      if (!controller.signal.aborted && !denied.current && !refusal(error))
        setDirectoryError(error)
    }
  }
  async function load() {
    if (denied.current || loadingRef.current || submitting.current) return
    loadingRef.current = true
    setLoading(true)
    setLoadError(null)
    setAnnouncement('')
    const controller = new AbortController()
    aclController.current = controller
    try {
      const result = await api.reportAcl(slug, controller.signal)
      if (denied.current || controller.signal.aborted) return
      setLoaded(result.entries)
      setEntries(result.entries)
      setError(null)
      await resolveNames(result.entries)
    } catch (error) {
      if (!controller.signal.aborted && !denied.current && !refusal(error))
        setLoadError(error)
    } finally {
      loadingRef.current = false
      setLoading(false)
    }
  }
  useEffect(() => {
    if (active && allowed && loaded === null && loadError === null) void load()
  }, [active, allowed, loaded, loadError])

  async function pick(
    query: string,
    next?: string,
    controller?: AbortController,
  ) {
    if (denied.current) return
    const current = controller ?? new AbortController()
    if (!controller) {
      pickerController.current?.abort()
      pickerController.current = current
    }
    setPickerPending(true)
    setPickerError(null)
    try {
      const page = await api.aclPrincipals(
        slug,
        query,
        next,
        current.signal,
        20,
      )
      if (current.signal.aborted || denied.current) return
      setChoices((previous) =>
        next ? [...previous, ...page.items] : page.items,
      )
      setCursor(page.next_cursor)
      setPickerReady(true)
      setNames(
        (previous) =>
          new Map([
            ...previous,
            ...page.items.map((u) => [u.user_id, u] as const),
          ]),
      )
    } catch (error) {
      if (!current.signal.aborted && !denied.current && !refusal(error))
        setPickerError(error)
    } finally {
      if (!current.signal.aborted) setPickerPending(false)
    }
  }
  useEffect(() => {
    pickerController.current?.abort()
    setChoices([])
    setCursor(null)
    setPickerReady(false)
    setPickerError(null)
    setPickerPending(false)
    if (!active || !allowed || !directoryReady || !search.trim()) return
    const controller = new AbortController()
    pickerController.current = controller
    setPickerPending(true)
    const timer = window.setTimeout(
      () => void pick(search.trim(), undefined, controller),
      300,
    )
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [active, allowed, directoryReady, search, pickerRetry])

  const name = (entry: ReportAclEntry) => {
    if (entry.role !== null) return roles[entry.role]
    const user = names.get(entry.user_id!)
    return user
      ? `${user.display_name} (${user.login})`
      : directoryReady
        ? `Пользователь #${entry.user_id} (неактивен или недоступен)`
        : `Пользователь #${entry.user_id} (имя не загружено)`
  }
  const dirty = loaded !== null && signature(entries) !== signature(loaded)
  useEffect(() => onDirty(dirty), [dirty, onDirty])
  useEffect(() => {
    if (dirty || !active) setAnnouncement('')
  }, [dirty, active, announcement])
  useEffect(() => {
    if (!active) return
    const target = focusAfterEdit.current
    if (!target) return
    focusAfterEdit.current = null
    const control = target.remove
      ? removeControls.current.get(target.principal)
      : viewControls.current.get(target.principal)
    ;(control ?? roleSelect.current)?.focus()
  }, [entries, active])
  const previous = new Map((loaded ?? []).map((e) => [key(e), e]))
  const current = new Map(entries.map((e) => [key(e), e]))
  const added = entries.filter((e) => !previous.has(key(e)))
  const removed = (loaded ?? []).filter((e) => !current.has(key(e)))
  const changed = entries.filter(
    (e) =>
      previous.has(key(e)) &&
      signature([e]) !== signature([previous.get(key(e))!]),
  )
  async function submit() {
    if (
      submitting.current ||
      confirmed.current ||
      denied.current ||
      loaded === null ||
      !dirty
    )
      return
    confirmed.current = true
    submitting.current = true
    setPending(true)
    setError(null)
    setAnnouncement('')
    try {
      const result = await api.saveReportAcl(slug, entries, loaded)
      if (denied.current) return
      setLoadError(null)
      setLoaded(result.entries)
      setEntries(result.entries)
      setAnnouncement('ACL сохранён.')
      await refresh()
    } catch (error) {
      if (!denied.current && !refusal(error)) setError(error)
    } finally {
      submitting.current = false
      setPending(false)
      setDialog(false)
    }
  }
  const busy = loading || pending
  const availableRoles = (Object.keys(roles) as (keyof typeof roles)[]).filter(
    (role) => !entries.some((e) => e.role === role),
  )
  const availableUsers = choices.filter(
    (u) => !entries.some((e) => e.user_id === u.user_id),
  )
  if (!active) return null
  return (
    <div className="space-y-4">
      <h2>Права доступа</h2>
      {!allowed ? (
        <p role="alert" data-message-key="run.denied">
          Недостаточно прав для этого действия.
        </p>
      ) : (
        <>
          {loadError !== null && (
            <div role="alert">
              <p data-message-key="acl.load_failed">
                Не удалось загрузить ACL отчёта.
              </p>
              <StatusMessage error={loadError} />
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => void load()}
              >
                Перечитать
              </Button>
            </div>
          )}
          {loaded === null && loadError === null && <p>Загрузка ACL…</p>}
          {loaded !== null && (
            <>
              <div
                className="author-acl-scroll"
                role="region"
                aria-label="Таблица ACL"
                tabIndex={0}
              >
                <table className="author-acl-table" aria-label="ACL отчёта">
                  <thead>
                    <tr>
                      <th scope="col">Роль или пользователь</th>
                      {capabilities.map(([c, label]) => (
                        <th scope="col" key={c}>
                          {label}
                        </th>
                      ))}
                      <th scope="col">Действия</th>
                    </tr>
                  </thead>
                  <tbody>
                    {entries.map((entry) => (
                      <tr key={key(entry)}>
                        <th scope="row">{name(entry)}</th>
                        {capabilities.map(([c, label]) => (
                          <td key={c}>
                            <label className="author-acl-check">
                              <input
                                ref={
                                  c === 'can_view'
                                    ? (element) => {
                                        if (element)
                                          viewControls.current.set(
                                            key(entry),
                                            element,
                                          )
                                        else
                                          viewControls.current.delete(
                                            key(entry),
                                          )
                                      }
                                    : undefined
                                }
                                type="checkbox"
                                checked={entry[c]}
                                disabled={busy}
                                aria-label={`${name(entry)}: ${label}`}
                                onChange={(event) => {
                                  const checked = event.target.checked
                                  setEntries((previous) =>
                                    previous.map((e) =>
                                      key(e) === key(entry)
                                        ? { ...e, [c]: checked }
                                        : e,
                                    ),
                                  )
                                }}
                              />
                            </label>
                          </td>
                        ))}
                        <td>
                          <Button
                            ref={(element) => {
                              if (element)
                                removeControls.current.set(key(entry), element)
                              else removeControls.current.delete(key(entry))
                            }}
                            variant="outline"
                            disabled={busy}
                            aria-label={`Удалить ${name(entry)}`}
                            onClick={() => {
                              const index = entries.findIndex(
                                (e) => key(e) === key(entry),
                              )
                              const neighbor =
                                entries[index + 1] ?? entries[index - 1]
                              focusAfterEdit.current = {
                                principal: neighbor ? key(neighbor) : '',
                                remove: true,
                              }
                              setEntries((previous) =>
                                previous.filter((e) => key(e) !== key(entry)),
                              )
                            }}
                          >
                            Удалить
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!entries.length && <p>В ACL нет записей.</p>}
              {directoryError !== null && (
                <div role="alert">
                  <p data-message-key="acl.directory_failed">
                    Не удалось загрузить справочник пользователей.
                  </p>
                  <StatusMessage error={directoryError} />
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => void resolveNames(entries)}
                  >
                    Повторить загрузку пользователей
                  </Button>
                </div>
              )}
              <div className="flex flex-wrap items-end gap-3">
                <div className="grid gap-2">
                  <Label htmlFor="acl-role">Добавить роль</Label>
                  <select
                    ref={roleSelect}
                    id="acl-role"
                    className="author-select"
                    value={role ?? ''}
                    disabled={busy}
                    onChange={(event) =>
                      setRole(event.target.value as ReportAclEntry['role'])
                    }
                  >
                    <option value="">Выберите роль</option>
                    {availableRoles.map((r) => (
                      <option key={r} value={r}>
                        {roles[r]}
                      </option>
                    ))}
                  </select>
                </div>
                <Button
                  variant="outline"
                  disabled={busy || !role || !availableRoles.includes(role)}
                  onClick={() => {
                    if (role) {
                      focusAfterEdit.current = {
                        principal: `role:${role}`,
                        remove: false,
                      }
                      setEntries((previous) => [
                        ...previous,
                        newEntry(role, null),
                      ])
                      setRole(null)
                    }
                  }}
                >
                  Добавить роль
                </Button>
              </div>
              <section aria-labelledby="acl-picker-title" className="space-y-2">
                <h3 id="acl-picker-title" className="font-semibold">
                  Добавить пользователя
                </h3>
                <Label htmlFor="acl-search">Найти пользователя</Label>
                <Input
                  id="acl-search"
                  aria-describedby={
                    !search.trim() ? 'acl-search-hint' : undefined
                  }
                  maxLength={256}
                  value={search}
                  disabled={busy || !directoryReady}
                  onChange={(e) => setSearch(e.target.value)}
                />
                {!search.trim() && (
                  <p id="acl-search-hint" data-message-key="acl.search_hint">
                    Введите имя или login пользователя.
                  </p>
                )}
                {pickerPending && <p>Загрузка пользователей…</p>}
                {pickerError !== null && (
                  <div role="alert">
                    <p data-message-key="acl.directory_failed">
                      Не удалось загрузить справочник пользователей.
                    </p>
                    <StatusMessage error={pickerError} />
                    <Button
                      variant="outline"
                      disabled={pickerPending}
                      onClick={() =>
                        cursor
                          ? void pick(search.trim(), cursor)
                          : setPickerRetry((n) => n + 1)
                      }
                    >
                      Повторить поиск пользователей
                    </Button>
                  </div>
                )}
                {availableUsers.length > 0 && (
                  <ul className="author-acl-choices">
                    {availableUsers.map((user) => (
                      <li key={user.user_id}>
                        <Button
                          variant="outline"
                          className="author-acl-user"
                          disabled={busy || pickerPending}
                          onClick={() => {
                            focusAfterEdit.current = {
                              principal: `user:${user.user_id}`,
                              remove: false,
                            }
                            setNames((previous) =>
                              new Map(previous).set(user.user_id, user),
                            )
                            setEntries((previous) =>
                              previous.some((e) => e.user_id === user.user_id)
                                ? previous
                                : [...previous, newEntry(null, user.user_id)],
                            )
                          }}
                        >
                          Добавить {user.display_name} ({user.login})
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
                {pickerReady &&
                  !pickerPending &&
                  pickerError === null &&
                  !availableUsers.length &&
                  (cursor ? (
                    <p data-message-key="acl.page_in_table">
                      Все найденные на этой странице пользователи уже в таблице.
                    </p>
                  ) : (
                    <p>Нет пользователей для добавления.</p>
                  ))}
                {cursor && (
                  <Button
                    variant="outline"
                    disabled={pickerPending || busy}
                    onClick={() => void pick(search.trim(), cursor)}
                  >
                    Показать ещё
                  </Button>
                )}
              </section>
              {!entries.some((e) => e.can_manage_acl) && (
                <p data-message-key="acl.no_manager_hint">
                  Ни у кого не отмечено право «Управление ACL». Сервер отклонит
                  такое сохранение.
                </p>
              )}
              {error !== null &&
                (error instanceof ApiError && error.status === 409 ? (
                  error.envelope.details.message_key === 'acl.changed' ? (
                    <p role="alert" data-message-key="acl.changed">
                      ACL отчёта изменён после загрузки формы. Перечитайте
                      список и повторите правки.
                    </p>
                  ) : (
                    <p role="alert" data-message-key="acl.last_manager">
                      Сохранение отклонено: в ACL должен остаться хотя бы один
                      действующий автор или администратор с правом «Управление
                      ACL». Право у зрителей и у неактивных пользователей не
                      считается.
                    </p>
                  )
                ) : (
                  <StatusMessage error={error} />
                ))}
              <div className="flex flex-wrap gap-3">
                <Button
                  ref={save}
                  className="author-acl-save"
                  aria-disabled={!dirty || busy}
                  onClick={() => {
                    if (dirty && !busy) {
                      confirmed.current = false
                      setDialog(true)
                    }
                  }}
                >
                  Сохранить ACL
                </Button>
                {loadError === null &&
                  error instanceof ApiError &&
                  [400, 409].includes(error.status) && (
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => void load()}
                    >
                      Перечитать
                    </Button>
                  )}
              </div>
            </>
          )}
        </>
      )}
      {refreshError !== null && (
        <div>
          <StatusMessage error={refreshError} />
          <Button variant="outline" onClick={() => void refresh()}>
            Повторить проверку прав
          </Button>
        </div>
      )}
      <p role="status" aria-live="polite">
        {announcement}
      </p>
      <AlertDialog
        open={dialog && allowed}
        onOpenChange={(open) => {
          if (!submitting.current) setDialog(open)
        }}
      >
        <AlertDialogContent
          onEscapeKeyDown={(e) => {
            if (submitting.current) e.preventDefault()
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault()
            const trigger =
              save.current ??
              document.querySelector<HTMLButtonElement>(
                '[data-tab="acl"][data-state="active"]',
              )
            trigger?.focus()
          }}
        >
          <AlertDialogTitle>Подтвердить сохранение ACL</AlertDialogTitle>
          <AlertDialogDescription>
            Список прав заменяется целиком. Проверьте добавленные, удалённые и
            изменённые роли и пользователей.
          </AlertDialogDescription>
          <ul className="author-acl-summary">
            {[
              ['Добавлено', added],
              ['Удалено', removed],
              ['Изменено', changed],
            ].map(([label, values]) => (
              <li key={label as string}>
                {label as string} ({(values as ReportAclEntry[]).length}):{' '}
                {(values as ReportAclEntry[])
                  .slice(0, 10)
                  .map(name)
                  .join(', ') || '—'}
                {(values as ReportAclEntry[]).length > 10 &&
                  `, и ещё ${(values as ReportAclEntry[]).length - 10}`}
              </li>
            ))}
          </ul>
          <AlertDialogFooter>
            <AlertDialogCancel
              disabled={pending}
              onClick={() => setDialog(false)}
            >
              Отмена
            </AlertDialogCancel>
            <Button disabled={pending} onClick={() => void submit()}>
              {pending ? 'Сохранение…' : 'Подтвердить'}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
