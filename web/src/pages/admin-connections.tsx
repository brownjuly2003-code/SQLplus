import { useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Database, Plus } from 'lucide-react'
import {
  api,
  type AdminConnection,
  type ConnectionAclEntry,
  type ConnectionFilters,
  type ConnectionWrite,
  type GrantAudit,
} from '@/api/client'
import { connectionBudgets } from '@/lib/admin-connections'
import { userRoles } from '@/lib/admin-users'
import { FormError } from '@/lib/messages'
import { AdminNavigation } from '@/components/admin-navigation'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog'
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from '@/components/ui/sheet'
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
} from '@/components/ui/alert-dialog'

export function AdminConnectionsPage({
  userId,
  filters,
  onNavigate,
}: {
  userId: string
  filters: ConnectionFilters
  onNavigate: (next: ConnectionFilters) => void
}) {
  const cache = useQueryClient()
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState(false)
  const opener = useRef<HTMLElement | null>(null)
  const createButton = useRef<HTMLButtonElement>(null)
  const { connection_id: selected, ...listFilters } = filters
  const prefix = ['admin', 'connections', userId]
  const result = useQuery({
    queryKey: [...prefix, 'list', listFilters],
    queryFn: ({ signal }) => api.adminConnections(listFilters, signal),
  })
  function restoreFocus(event: Event) {
    event.preventDefault()
    ;(opener.current?.isConnected
      ? opener.current
      : createButton.current
    )?.focus()
  }
  async function refresh() {
    await cache.invalidateQueries({ queryKey: [...prefix, 'list'] })
  }
  return (
    <div className="users-page connections-page">
      <AdminNavigation />
      <div className="catalog-heading">
        <div className="page-heading">
          <span className="eyebrow">АДМИНИСТРИРОВАНИЕ</span>
          <h1>Подключения</h1>
          <p className="muted">
            Источники данных, проверка соединения и права доступа.
          </p>
        </div>
        <Button
          ref={createButton}
          onClick={() => {
            opener.current = document.activeElement as HTMLElement
            setCreating(true)
          }}
        >
          <Plus size={16} aria-hidden="true" />
          Создать подключение
        </Button>
      </div>
      <ConnectionFiltersForm
        key={JSON.stringify(listFilters)}
        filters={listFilters}
        apply={onNavigate}
      />
      {result.isPending && <p role="status">Загрузка подключений…</p>}
      {result.error && (
        <div className="users-feedback">
          <StatusMessage error={result.error} />
          <Button variant="outline" onClick={() => void result.refetch()}>
            Повторить загрузку
          </Button>
        </div>
      )}
      {result.data && !result.error && (
        <>
          <div className="users-list-heading">
            <span>
              <Database size={17} aria-hidden="true" />
              Источники данных
            </span>
            <span className="muted">
              На странице: {result.data.items.length}
            </span>
          </div>
          {result.data.items.length === 0 ? (
            <div className="users-empty" role="status">
              <Database size={28} aria-hidden="true" />
              <strong>Подключения не найдены</strong>
              <p className="muted">
                Измените фильтры или добавьте источник данных.
              </p>
            </div>
          ) : (
            <div
              className="catalog-table-scroll users-table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Список подключений с горизонтальной прокруткой"
              aria-busy={result.isFetching}
            >
              <table
                className="catalog-table connections-table"
                aria-label="Подключения"
              >
                <thead>
                  <tr>
                    <th scope="col">Подключение</th>
                    <th scope="col">Адрес и база</th>
                    <th scope="col">Состояние</th>
                    <th scope="col">Аудит прав</th>
                  </tr>
                </thead>
                <tbody>
                  {result.data.items.map((item) => (
                    <tr key={item.connection_id}>
                      <td>
                        <Button
                          variant="link"
                          onClick={() => {
                            opener.current =
                              document.activeElement as HTMLElement
                            onNavigate({
                              ...filters,
                              connection_id: item.connection_id,
                            })
                          }}
                        >
                          {item.name}
                        </Button>
                        <p className="muted">{item.username}</p>
                      </td>
                      <td>
                        {item.host}:{item.port}
                        <p className="muted">{item.dbname}</p>
                      </td>
                      <td>
                        <span
                          className={`users-state ${item.is_active ? 'is-active' : ''}`}
                        >
                          {item.is_active ? 'Активно' : 'Отключено'}
                        </span>
                      </td>
                      <td>
                        {item.grant_audit.checked_at
                          ? item.grant_audit.write_capability_warning
                            ? 'Есть права на запись'
                            : 'Проверено'
                          : 'Не выполнен'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="users-pagination">
            {filters.cursor && (
              <Button
                variant="outline"
                onClick={() =>
                  onNavigate({ ...listFilters, cursor: undefined })
                }
              >
                Первая страница
              </Button>
            )}
            {result.data.next_cursor && (
              <Button
                variant="outline"
                onClick={() =>
                  onNavigate({
                    ...listFilters,
                    cursor: result.data!.next_cursor!,
                  })
                }
              >
                Следующая страница
              </Button>
            )}
          </div>
        </>
      )}
      {creating && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (!open && !busy) setCreating(false)
          }}
        >
          <DialogContent
            className="users-dialog connection-create"
            showCloseButton={!busy}
            onCloseAutoFocus={restoreFocus}
          >
            <DialogHeader>
              <DialogTitle>Создать подключение</DialogTitle>
              <DialogDescription>
                Перед сохранением проверим соединение и права пользователя БД.
              </DialogDescription>
            </DialogHeader>
            <ConnectionForm
              busy={busy}
              setBusy={setBusy}
              cancel={() => setCreating(false)}
              saved={async (item) => {
                setCreating(false)
                cache.setQueryData(
                  [...prefix, 'detail', item.connection_id],
                  item,
                )
                onNavigate({ ...filters, connection_id: item.connection_id })
                await refresh()
              }}
            />
          </DialogContent>
        </Dialog>
      )}
      {selected && (
        <ConnectionDetail
          key={selected}
          id={selected}
          prefix={prefix}
          close={() => onNavigate(listFilters)}
          refresh={refresh}
          restoreFocus={restoreFocus}
        />
      )}
    </div>
  )
}

function ConnectionFiltersForm({
  filters,
  apply,
}: {
  filters: ConnectionFilters
  apply: (next: ConnectionFilters) => void
}) {
  return (
    <form
      className="users-filters"
      onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const active = data.get('active')
        apply({
          search: String(data.get('search')).trim() || undefined,
          is_active: active === '' ? undefined : active === 'true',
        })
      }}
    >
      <div className="field users-search">
        <Label htmlFor="connection-search">Поиск подключений</Label>
        <Input
          id="connection-search"
          name="search"
          placeholder="Название источника…"
          defaultValue={filters.search ?? ''}
          maxLength={256}
        />
      </div>
      <div className="field">
        <Label htmlFor="connection-active-filter">Фильтр по активности</Label>
        <select
          id="connection-active-filter"
          name="active"
          defaultValue={
            filters.is_active === undefined ? '' : String(filters.is_active)
          }
        >
          <option value="">Все записи</option>
          <option value="true">Активные</option>
          <option value="false">Отключённые</option>
        </select>
      </div>
      <Button variant="outline" type="submit">
        Применить фильтры
      </Button>
      {(filters.search ||
        filters.is_active !== undefined ||
        filters.cursor) && (
        <Button variant="ghost" type="button" onClick={() => apply({})}>
          Сбросить фильтры
        </Button>
      )}
    </form>
  )
}

function Confirmation({
  open,
  busy,
  description,
  cancel,
  confirm,
}: {
  open: boolean
  busy: boolean
  description: string
  cancel: () => void
  confirm: () => void
}) {
  return (
    <AlertDialog
      open={open}
      onOpenChange={(value) => {
        if (!value && !busy) cancel()
      }}
    >
      <AlertDialogContent>
        <AlertDialogTitle>Подтвердить изменение?</AlertDialogTitle>
        <AlertDialogDescription>{description}</AlertDialogDescription>
        <AlertDialogFooter>
          <Button variant="outline" disabled={busy} onClick={cancel}>
            Отмена
          </Button>
          <Button disabled={busy} onClick={confirm}>
            {busy ? 'Сохранение…' : 'Подтвердить'}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

function ConnectionForm({
  existing: loaded,
  busy,
  setBusy,
  saved,
  cancel,
}: {
  existing?: AdminConnection
  busy: boolean
  setBusy: (value: boolean) => void
  saved: (item: AdminConnection) => Promise<void>
  cancel?: () => void
}) {
  // The row the fields were filled from: a save sends what differs from it,
  // so a row the server answered later moves neither.
  const [existing] = useState(loaded)
  const [rotate, setRotate] = useState(false)
  const [provider, setProvider] =
    useState<ConnectionWrite['secret_provider']>('local_aead')
  const [confirmation, setConfirmation] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const secret = useRef<HTMLInputElement>(null)
  const pendingBody = useRef<Partial<ConnectionWrite> | null>(null)
  async function send(body: Partial<ConnectionWrite>) {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const item = existing
        ? await api.patchConnection(existing.connection_id, body)
        : await api.createConnection(body as ConnectionWrite)
      setRotate(false)
      await saved(item)
    } catch (caught) {
      setError(caught)
    } finally {
      if (secret.current) secret.current.value = ''
      pendingBody.current = null
      setConfirmation(false)
      setBusy(false)
    }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    const body: Partial<ConnectionWrite> = {}
    for (const key of [
      'name',
      'host',
      'dbname',
      'username',
      'sslmode',
    ] as const) {
      const value = String(data.get(key)).trim()
      if (!existing || value !== existing[key])
        Object.assign(body, { [key]: value })
    }
    for (const key of ['port', 'max_concurrency'] as const) {
      const value = Number(data.get(key))
      if (!existing || value !== existing[key]) body[key] = value
    }
    const is_active = data.get('is_active') === 'on'
    if (!existing || is_active !== existing.is_active)
      body.is_active = is_active
    const budget: Record<string, number> = {}
    for (const key of Object.keys(connectionBudgets)) {
      const value = data.get(key)
      if (value !== '') budget[key] = Number(value)
    }
    if (
      !existing ||
      Object.keys(connectionBudgets).some(
        (key) => budget[key] !== existing.default_budget[key],
      )
    )
      body.default_budget = budget
    if (!existing || rotate) {
      body.secret_provider = provider
      body.secret =
        provider === 'env'
          ? { env_var: secret.current!.value }
          : { password: secret.current!.value }
    } else if (body.host !== undefined || body.port !== undefined) {
      // The stored secret never follows the row to a new endpoint. The API
      // refuses such a PATCH too; this only spares the round trip.
      setRotate(true)
      setError(new FormError('connection.secret_required'))
      return
    }
    if (!Object.keys(body).length) return
    if (existing && (body.secret || body.is_active !== undefined)) {
      pendingBody.current = body
      setConfirmation(true)
    } else void send(body)
  }
  return (
    <>
      {error !== null && <StatusMessage error={error} focus />}
      <form onSubmit={submit} aria-busy={busy}>
        <fieldset
          disabled={busy || confirmation}
          className="users-form-fields connection-form"
        >
          {(
            [
              ['name', 'Название', 256],
              ['host', 'Хост', 255],
              ['dbname', 'База данных', 128],
              ['username', 'Пользователь БД', 128],
            ] as const
          ).map(([name, label, max]) => (
            <div className="field" key={name}>
              <Label htmlFor={`connection-${name}`}>{label}</Label>
              <Input
                id={`connection-${name}`}
                name={name}
                required
                maxLength={max}
                defaultValue={existing?.[name] ?? ''}
                autoComplete="off"
              />
            </div>
          ))}
          <div className="field">
            <Label htmlFor="connection-port">Порт</Label>
            <Input
              id="connection-port"
              name="port"
              type="number"
              min={1}
              max={65535}
              required
              defaultValue={existing?.port ?? 5432}
            />
          </div>
          <div className="field">
            <Label htmlFor="connection-ssl">Режим SSL</Label>
            <select
              id="connection-ssl"
              name="sslmode"
              defaultValue={existing?.sslmode ?? 'prefer'}
            >
              {[
                'disable',
                'allow',
                'prefer',
                'require',
                'verify-ca',
                'verify-full',
              ].map((mode) => (
                <option key={mode}>{mode}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <Label htmlFor="connection-concurrency">
              Одновременные запросы
            </Label>
            <Input
              id="connection-concurrency"
              name="max_concurrency"
              type="number"
              min={1}
              max={32}
              required
              defaultValue={existing?.max_concurrency ?? 4}
            />
          </div>
          <label className="users-active-control">
            <input
              type="checkbox"
              name="is_active"
              defaultChecked={existing?.is_active ?? true}
            />
            Подключение активно
          </label>
          {existing && (
            <div className="connection-full">
              <p className="muted">
                Секрет {existing.secret_configured ? 'настроен' : 'не настроен'}
                . Значение недоступно для чтения.
              </p>
              <label className="users-active-control">
                <input
                  type="checkbox"
                  checked={rotate}
                  onChange={(event) => setRotate(event.target.checked)}
                />
                Заменить секрет
              </label>
            </div>
          )}
          {(!existing || rotate) && (
            <>
              <div className="field">
                <Label htmlFor="connection-provider">Хранение секрета</Label>
                <select
                  id="connection-provider"
                  value={provider}
                  onChange={(event) => {
                    setProvider(event.target.value as typeof provider)
                    if (secret.current) secret.current.value = ''
                  }}
                >
                  <option value="local_aead">Зашифрованный пароль</option>
                  <option value="env">Переменная окружения сервера</option>
                </select>
              </div>
              <div className="field">
                <Label htmlFor="connection-secret">
                  {provider === 'env' ? 'Переменная окружения' : 'Пароль БД'}
                </Label>
                <Input
                  key={provider}
                  ref={secret}
                  id="connection-secret"
                  type={provider === 'env' ? 'text' : 'password'}
                  required
                  pattern={
                    provider === 'env'
                      ? 'SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+'
                      : undefined
                  }
                  maxLength={provider === 'env' ? 128 : undefined}
                  aria-describedby={
                    provider === 'env' ? 'connection-secret-hint' : undefined
                  }
                  autoComplete="new-password"
                />
              </div>
              {provider === 'env' && (
                <p
                  className="field-hint connection-full"
                  id="connection-secret-hint"
                >
                  Имя переменной начинается с SQLPLUS_TARGET_PASSWORD_, дальше —
                  заглавные латинские буквы, цифры и _.
                </p>
              )}
            </>
          )}
          <details className="connection-full">
            <summary>Лимиты запросов</summary>
            <p className="field-hint">
              Пустое поле использует общий лимит. Значения могут только
              уменьшать его.
            </p>
            <div className="connection-budget">
              {Object.entries(connectionBudgets).map(
                ([key, [label, ceiling]]) => (
                  <div className="field" key={key}>
                    <Label htmlFor={`budget-${key}`}>{label}</Label>
                    <Input
                      id={`budget-${key}`}
                      name={key}
                      type="number"
                      min={1}
                      max={ceiling}
                      placeholder={String(ceiling)}
                      defaultValue={existing?.default_budget[key] ?? ''}
                    />
                  </div>
                ),
              )}
            </div>
          </details>
        </fieldset>
        <div className="connection-actions">
          {cancel && (
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={cancel}
            >
              Отмена
            </Button>
          )}
          <Button type="submit" disabled={busy || confirmation}>
            {busy ? 'Сохранение…' : existing ? 'Сохранить' : 'Создать'}
          </Button>
        </div>
      </form>
      <Confirmation
        open={confirmation}
        busy={busy}
        description={`Подключение «${existing?.name}»: ${pendingBody.current?.is_active === false ? 'новые запросы будут запрещены. ' : pendingBody.current?.is_active === true ? 'подключение будет включено. ' : ''}${pendingBody.current?.secret ? 'Сохранённый секрет будет заменён; потребуется обновить аудит прав.' : ''}`}
        cancel={() => {
          pendingBody.current = null
          setConfirmation(false)
        }}
        confirm={() => {
          if (pendingBody.current) void send(pendingBody.current)
        }}
      />
    </>
  )
}

function ConnectionDetail({
  id,
  prefix,
  close,
  refresh,
  restoreFocus,
}: {
  id: string
  prefix: string[]
  close: () => void
  refresh: () => Promise<void>
  restoreFocus: (event: Event) => void
}) {
  const cache = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [aclOpen, setAclOpen] = useState(false)
  // The form is filled again after its own save only: a refetch of the row
  // while it is open would throw away what is being typed.
  const [saves, setSaves] = useState(0)
  const key = [...prefix, 'detail', id]
  const result = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api.adminConnection(id, signal),
  })
  async function saved(item: AdminConnection) {
    cache.setQueryData(key, item)
    setSaves((count) => count + 1)
    setNotice('Изменения сохранены.')
    setError(null)
    await refresh()
  }
  async function inspect(audit: boolean) {
    if (busy) return
    setBusy(true)
    setError(null)
    setNotice('')
    try {
      if (audit) {
        const grant_audit = await api.auditConnection(id)
        cache.setQueryData(key, { ...result.data!, grant_audit })
        setNotice('Аудит прав обновлён.')
        await refresh()
      } else {
        const test = await api.testConnection(id)
        setNotice(
          `Соединение установлено. ${test.latency_ms} мс; PostgreSQL ${test.server_version}.`,
        )
      }
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open && !busy) close()
      }}
    >
      <SheetContent
        className="connection-sheet"
        showCloseButton={!busy}
        onCloseAutoFocus={restoreFocus}
      >
        <SheetHeader>
          <SheetTitle>{result.data?.name ?? 'Подключение'}</SheetTitle>
          <SheetDescription>
            Настройки источника, диагностика и разрешения на использование.
          </SheetDescription>
        </SheetHeader>
        <div className="connection-detail-body">
          {result.isPending && <p role="status">Загрузка подключения…</p>}
          {result.error && (
            <>
              <StatusMessage error={result.error} />
              <Button variant="outline" onClick={() => void result.refetch()}>
                Повторить загрузку
              </Button>
            </>
          )}
          {error !== null && <StatusMessage error={error} focus />}
          {notice && (
            <p role="status" className="success-message">
              {notice}
            </p>
          )}
          {result.data && !result.error && (
            <>
              <ConnectionForm
                key={saves}
                existing={result.data}
                busy={busy}
                setBusy={setBusy}
                saved={saved}
              />
              <section className="connection-section" aria-label="Диагностика">
                <h2>Соединение и права БД</h2>
                <div className="connection-actions">
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => void inspect(false)}
                  >
                    Проверить соединение
                  </Button>
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => void inspect(true)}
                  >
                    Обновить аудит прав
                  </Button>
                </div>
                <Audit audit={result.data.grant_audit} />
              </section>
              <section
                className="connection-section"
                aria-label="Доступ к подключению"
              >
                <Button
                  variant="outline"
                  aria-expanded={aclOpen}
                  aria-controls="connection-acl"
                  onClick={() => setAclOpen(!aclOpen)}
                >
                  Права доступа
                </Button>
                {aclOpen && (
                  <div id="connection-acl">
                    <ConnectionAcl
                      id={id}
                      name={result.data.name}
                      prefix={prefix}
                      busy={busy}
                      setBusy={setBusy}
                    />
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function Audit({ audit }: { audit: Partial<GrantAudit> }) {
  if (!audit.checked_at) return <p className="muted">Аудит ещё не выполнен</p>
  return (
    <div className="connection-audit">
      <p className="muted">
        Проверено: {new Date(audit.checked_at).toLocaleString('ru-RU')}
      </p>
      <dl>
        <dt>Пользователь БД</dt>
        <dd>{audit.current_user}</dd>
        <dt>Суперпользователь</dt>
        <dd>{audit.superuser ? 'Да' : 'Нет'}</dd>
        <dt>Создание баз</dt>
        <dd>{audit.createdb ? 'Да' : 'Нет'}</dd>
        <dt>Временные таблицы</dt>
        <dd>{audit.can_temp ? 'Да' : 'Нет'}</dd>
      </dl>
      {audit.write_capability_warning && (
        <p className="connection-warning">
          Есть права на запись. Для отчётов рекомендуется роль только с правами
          чтения.
        </p>
      )}
      {(['schemas', 'tables', 'functions'] as const).map((key, index) => (
        <details key={key}>
          <summary>
            {['Схемы', 'Таблицы', 'Функции'][index]}: {audit[key]?.length ?? 0}
          </summary>
          <ul>
            {audit[key]?.map((item) => (
              <li key={item.name}>
                <strong>{item.name}</strong> —{' '}
                {item.privileges.join(', ') || 'Нет прав'}
              </li>
            ))}
          </ul>
        </details>
      ))}
    </div>
  )
}

function ConnectionAcl({
  id,
  name,
  prefix,
  busy,
  setBusy,
}: {
  id: string
  name: string
  prefix: string[]
  busy: boolean
  setBusy: (value: boolean) => void
}) {
  const cache = useQueryClient()
  const key = [...prefix, 'acl', id]
  const result = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api.connectionAcl(id, signal),
  })
  return (
    <>
      {result.isPending && <p role="status">Загрузка прав…</p>}
      {result.error && (
        <>
          <StatusMessage error={result.error} />
          <Button onClick={() => void result.refetch()}>
            Перечитать права
          </Button>
        </>
      )}
      {result.data && !result.error && (
        <AclForm
          name={name}
          entries={result.data.entries}
          busy={busy}
          setBusy={setBusy}
          save={async (entries) => {
            const saved = await api.putConnectionAcl(id, entries)
            cache.setQueryData(key, saved)
          }}
        />
      )}
    </>
  )
}

function AclForm({
  name,
  entries: initial,
  busy,
  setBusy,
  save,
}: {
  name: string
  entries: ConnectionAclEntry[]
  busy: boolean
  setBusy: (value: boolean) => void
  save: (entries: ConnectionAclEntry[]) => Promise<void>
}) {
  const [entries, setEntries] = useState(initial)
  const [confirmation, setConfirmation] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [notice, setNotice] = useState('')
  function update(index: number, entry: ConnectionAclEntry) {
    setEntries(entries.map((old, i) => (i === index ? entry : old)))
    setNotice('')
  }
  async function send() {
    if (busy) return
    setBusy(true)
    setError(null)
    setNotice('')
    try {
      await save(entries)
      setNotice('Права сохранены.')
    } catch (caught) {
      setError(caught)
    } finally {
      setBusy(false)
      setConfirmation(false)
    }
  }
  return (
    <form
      className="connection-acl users-form-fields"
      onSubmit={(event) => {
        event.preventDefault()
        setNotice('')
        setConfirmation(true)
      }}
    >
      <p className="field-hint">
        Разрешите использование источника роли или отдельному пользователю.
        Сохранение полностью заменяет текущие правила.
      </p>
      {error !== null && <StatusMessage error={error} focus />}
      {notice && (
        <p role="status" className="success-message">
          {notice}
        </p>
      )}
      <fieldset disabled={busy || confirmation} className="users-form-fields">
        {entries.length === 0 && <p className="muted">Правила не заданы.</p>}
        {entries.map((entry, index) => (
          <div className="connection-acl-row" key={index}>
            <div className="field">
              <Label htmlFor={`principal-${index}`}>
                Субъект правила {index + 1}
              </Label>
              <select
                id={`principal-${index}`}
                value={entry.role ?? 'user'}
                onChange={(event) =>
                  update(index, {
                    ...entry,
                    role:
                      event.target.value === 'user'
                        ? null
                        : (event.target.value as ConnectionAclEntry['role']),
                    user_id: event.target.value === 'user' ? '' : null,
                  })
                }
              >
                {Object.entries(userRoles).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
                <option value="user">Отдельный пользователь</option>
              </select>
            </div>
            {entry.role === null && (
              <PrincipalPicker
                index={index}
                value={entry.user_id ?? ''}
                select={(user_id) => update(index, { ...entry, user_id })}
              />
            )}
            <label className="users-active-control">
              <input
                type="checkbox"
                checked={entry.can_use}
                onChange={(event) =>
                  update(index, { ...entry, can_use: event.target.checked })
                }
              />
              Разрешить использование
            </label>
            <Button
              type="button"
              variant="ghost"
              aria-label={`Удалить правило ${index + 1}`}
              onClick={() => {
                setEntries(entries.filter((_, i) => i !== index))
                setNotice('')
              }}
            >
              Удалить
            </Button>
          </div>
        ))}
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            setEntries([
              ...entries,
              { role: 'author', user_id: null, can_use: true },
            ])
            setNotice('')
          }}
        >
          Добавить правило
        </Button>
      </fieldset>
      <Button type="submit" disabled={busy || confirmation}>
        Сохранить права
      </Button>
      <Confirmation
        open={confirmation}
        busy={busy}
        description={`Права подключения «${name}» будут полностью заменены. Правил после сохранения: ${entries.length}.`}
        cancel={() => setConfirmation(false)}
        confirm={() => void send()}
      />
    </form>
  )
}

function PrincipalPicker({
  index,
  value,
  select,
}: {
  index: number
  value: string
  select: (id: string) => void
}) {
  const [search, setSearch] = useState('')
  const result = useQuery({
    queryKey: ['admin', 'connection-principals', search],
    queryFn: ({ signal }) => api.users({ search: search || undefined }, signal),
  })
  return (
    <div className="field">
      <Label htmlFor={`principal-search-${index}`}>
        Поиск пользователя для правила {index + 1}
      </Label>
      <Input
        id={`principal-search-${index}`}
        value={search}
        maxLength={128}
        onChange={(event) => setSearch(event.target.value)}
      />
      <Label htmlFor={`principal-user-${index}`}>
        Пользователь для правила {index + 1}
      </Label>
      <select
        id={`principal-user-${index}`}
        required
        value={value}
        onChange={(event) => select(event.target.value)}
      >
        <option value="">Выберите пользователя</option>
        {value &&
          !result.data?.items.some((user) => user.user_id === value) && (
            <option value={value}>Пользователь #{value}</option>
          )}
        {result.data?.items.map((user) => (
          <option key={user.user_id} value={user.user_id}>
            {user.display_name} ({user.login})
          </option>
        ))}
      </select>
      {result.data?.next_cursor && (
        <p className="field-hint">
          Уточните поиск: показаны первые 20 пользователей.
        </p>
      )}
      {result.error && <StatusMessage error={result.error} />}
    </div>
  )
}
