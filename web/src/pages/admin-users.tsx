import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { Plus, SlidersHorizontal, Users } from 'lucide-react'
import {
  api,
  clearSession,
  type AdminUser,
  type CreateUserBody,
  type PatchUserBody,
  type ResetLink,
  type User,
  type UserFilters,
} from '@/api/client'
import { userRoles } from '@/lib/admin-users'
import { AdminNavigation } from '@/components/admin-navigation'
import { FormError } from '@/lib/messages'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { StatusMessage } from '@/components/status-message'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'

function date(value: string | null) {
  return value ? new Date(value).toLocaleString('ru-RU') : '—'
}

function RoleOptions() {
  return Object.entries(userRoles).map(([value, label]) => (
    <option key={value} value={value}>
      {label}
    </option>
  ))
}

function Filters({
  filters,
  apply,
  suffix = '',
}: {
  filters: UserFilters
  apply: (filters: UserFilters) => void
  suffix?: string
}) {
  const [search, setSearch] = useState(filters.search ?? '')
  const [role, setRole] = useState(filters.role ?? '')
  const [active, setActive] = useState(
    filters.is_active === undefined ? '' : String(filters.is_active),
  )
  useEffect(() => {
    setSearch(filters.search ?? '')
    setRole(filters.role ?? '')
    setActive(filters.is_active === undefined ? '' : String(filters.is_active))
  }, [filters.search, filters.role, filters.is_active])
  return (
    <form
      className="users-filters"
      onSubmit={(event) => {
        event.preventDefault()
        apply({
          search: search.trim() || undefined,
          role: (role || undefined) as UserFilters['role'],
          is_active: active === '' ? undefined : active === 'true',
        })
      }}
    >
      <div className="field users-search">
        <Label htmlFor={`users-search${suffix}`}>Поиск пользователей</Label>
        <Input
          id={`users-search${suffix}`}
          placeholder="Логин или имя…"
          maxLength={256}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>
      <div className="field">
        <Label htmlFor={`users-role${suffix}`}>Фильтр по роли</Label>
        <select
          id={`users-role${suffix}`}
          value={role}
          onChange={(e) => setRole(e.target.value as typeof role)}
        >
          <option value="">Все роли</option>
          <RoleOptions />
        </select>
      </div>
      <div className="field">
        <Label htmlFor={`users-active${suffix}`}>Фильтр по активности</Label>
        <select
          id={`users-active${suffix}`}
          value={active}
          onChange={(e) => setActive(e.target.value)}
        >
          <option value="">Все записи</option>
          <option value="true">Активные</option>
          <option value="false">Отключённые</option>
        </select>
      </div>
      <Button type="submit" variant="outline">
        Применить фильтры
      </Button>
      {(filters.role !== undefined ||
        filters.search ||
        filters.is_active !== undefined ||
        filters.cursor) && (
        <Button type="button" variant="ghost" onClick={() => apply({})}>
          Сбросить фильтры
        </Button>
      )}
    </form>
  )
}

type Selection =
  | { kind: 'create' }
  | { kind: 'edit' | 'reset'; user: AdminUser }

export function AdminUsersPage({
  user,
  filters,
  onNavigate,
}: {
  user: User
  filters: UserFilters
  onNavigate: (next: UserFilters) => void
}) {
  const cache = useQueryClient()
  const router = useRouter()
  const [selection, setSelection] = useState<Selection | null>(null)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [notice, setNotice] = useState('')
  const opener = useRef<HTMLElement | null>(null)
  const createButton = useRef<HTMLButtonElement>(null)
  const prefix = ['admin', 'users', user.user_id]
  const result = useQuery({
    queryKey: [...prefix, filters],
    queryFn: ({ signal }) => api.users(filters, signal),
  })
  function select(next: Selection) {
    opener.current = document.activeElement as HTMLElement
    setSelection(next)
  }
  function restoreFocus(event: Event) {
    event.preventDefault()
    const target = opener.current?.isConnected
      ? opener.current
      : createButton.current
    target?.focus()
  }
  async function saved(savedUser: AdminUser) {
    setSelection(null)
    setNotice(`Изменения сохранены: ${savedUser.login}.`)
    if (
      savedUser.user_id === user.user_id &&
      (savedUser.role !== user.role || !savedUser.is_active)
    ) {
      clearSession()
      cache.clear()
      cache.setQueryData(['auth', 'me'], null)
      await router.navigate({ to: '/login', replace: true })
      return
    }
    if (savedUser.user_id === user.user_id) {
      cache.setQueryData(['auth', 'me'], {
        user_id: savedUser.user_id,
        login: savedUser.login,
        display_name: savedUser.display_name,
        role: savedUser.role,
      })
      await router.invalidate()
    }
    await cache.invalidateQueries({ queryKey: prefix })
  }
  const apply = (next: UserFilters) => {
    setFiltersOpen(false)
    setNotice('')
    onNavigate(next)
  }
  return (
    <div className="users-page">
      <AdminNavigation />
      <div className="catalog-heading">
        <div className="page-heading">
          <span className="eyebrow">АДМИНИСТРИРОВАНИЕ</span>
          <h1>Пользователи</h1>
          <p className="muted">
            Учётные записи и доступ к рабочему пространству.
          </p>
        </div>
        <Button ref={createButton} onClick={() => select({ kind: 'create' })}>
          <Plus size={16} aria-hidden="true" />
          Создать пользователя
        </Button>
      </div>
      <div className="users-filters-wide">
        <Filters filters={filters} apply={apply} />
      </div>
      <div className="users-filters-narrow">
        <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
          <SheetTrigger asChild>
            <Button variant="outline">
              <SlidersHorizontal size={16} aria-hidden="true" />
              Фильтры
            </Button>
          </SheetTrigger>
          <SheetContent className="users-filter-sheet">
            <SheetHeader>
              <SheetTitle>Фильтры пользователей</SheetTitle>
              <SheetDescription>
                Найдите учётную запись по имени, роли и активности.
              </SheetDescription>
            </SheetHeader>
            <Filters filters={filters} apply={apply} suffix="-mobile" />
          </SheetContent>
        </Sheet>
      </div>
      {notice && (
        <p role="status" className="success-message">
          {notice}
        </p>
      )}
      {result.isPending && <p role="status">Загрузка пользователей…</p>}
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
              <Users size={17} aria-hidden="true" />
              Учётные записи
            </span>
            <span className="muted">
              На странице: {result.data.items.length}
            </span>
          </div>
          {result.data.items.length === 0 ? (
            <div className="users-empty" role="status">
              <Users size={28} aria-hidden="true" />
              <strong>Пользователи не найдены</strong>
              <p className="muted">
                Измените условия поиска или создайте учётную запись.
              </p>
            </div>
          ) : (
            <div
              className="catalog-table-scroll users-table-scroll"
              tabIndex={0}
              role="region"
              aria-label="Список пользователей с горизонтальной прокруткой"
              aria-busy={result.isFetching}
            >
              <table
                className="catalog-table users-table"
                aria-label="Пользователи"
              >
                <thead>
                  <tr>
                    <th scope="col">Пользователь</th>
                    <th scope="col">Роль</th>
                    <th scope="col">Состояние</th>
                    <th scope="col">Безопасность</th>
                    <th scope="col">Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {result.data.items.map((item) => (
                    <tr key={item.user_id}>
                      <td>
                        <strong>{item.display_name}</strong>
                        <p>{item.login}</p>
                        {item.user_id === user.user_id && (
                          <span className="users-self">Это вы</span>
                        )}
                      </td>
                      <td>{userRoles[item.role]}</td>
                      <td>
                        <span
                          className={`users-state ${item.is_active ? 'is-active' : ''}`}
                        >
                          {item.is_active ? 'Активна' : 'Отключена'}
                        </span>
                      </td>
                      <td>
                        <span>
                          Пароль изменён: {date(item.password_changed_at)}
                        </span>
                        <p>Неудачных входов: {item.failed_attempts}</p>
                        {item.locked_until && (
                          <p>Блокировка до: {date(item.locked_until)}</p>
                        )}
                      </td>
                      <td>
                        <div className="users-row-actions">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => select({ kind: 'edit', user: item })}
                          >
                            Изменить
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() =>
                              select({ kind: 'reset', user: item })
                            }
                            disabled={!item.is_active}
                          >
                            Сбросить пароль
                          </Button>
                        </div>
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
                onClick={() => apply({ ...filters, cursor: undefined })}
              >
                В начало списка
              </Button>
            )}
            {result.data.next_cursor && (
              <Button
                variant="outline"
                disabled={result.isFetching}
                onClick={() =>
                  apply({ ...filters, cursor: result.data!.next_cursor! })
                }
              >
                Следующая страница
              </Button>
            )}
          </div>
        </>
      )}
      {selection && selection.kind !== 'reset' && (
        <UserForm
          key={selection.kind === 'create' ? 'create' : selection.user.user_id}
          existing={selection.kind === 'edit' ? selection.user : undefined}
          self={user.user_id}
          close={() => setSelection(null)}
          saved={saved}
          restoreFocus={restoreFocus}
        />
      )}
      {selection?.kind === 'reset' && (
        <ResetDialog
          user={selection.user}
          close={() => setSelection(null)}
          restoreFocus={restoreFocus}
        />
      )}
    </div>
  )
}

function UserForm({
  existing,
  self,
  close,
  saved,
  restoreFocus,
}: {
  existing?: AdminUser
  self: string
  close: () => void
  saved: (user: AdminUser) => Promise<void>
  restoreFocus: (event: Event) => void
}) {
  const [role, setRole] = useState<User['role']>(existing?.role ?? 'viewer')
  const [active, setActive] = useState(existing?.is_active ?? true)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [confirmation, setConfirmation] = useState<PatchUserBody | null>(null)
  const password = useRef<HTMLInputElement>(null)
  async function send(body: CreateUserBody | PatchUserBody) {
    if (pending) return
    setPending(true)
    setError(null)
    try {
      const user = existing
        ? await api.patchUser(existing.user_id, body as PatchUserBody)
        : await api.createUser(body as CreateUserBody)
      await saved(user)
    } catch (caught) {
      setError(caught)
      setConfirmation(null)
    } finally {
      if (password.current) password.current.value = ''
      setPending(false)
    }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const fields = new FormData(event.currentTarget)
    const display_name = String(fields.get('display_name')).trim()
    if (existing) {
      const body: PatchUserBody = {}
      if (display_name !== existing.display_name)
        body.display_name = display_name
      if (role !== existing.role) body.role = role
      if (active !== existing.is_active) body.is_active = active
      if (!Object.keys(body).length) {
        close()
        return
      }
      if (body.role !== undefined || body.is_active === false)
        setConfirmation(body)
      else void send(body)
    } else {
      const value = password.current?.value ?? ''
      if ([...value].length < 15 || [...value].length > 1024) {
        setError(new FormError('auth.password_policy'))
        return
      }
      void send({
        login: String(fields.get('login')).trim(),
        display_name,
        role,
        temporary_password: value,
      })
    }
  }
  return (
    <>
      <Dialog
        open
        onOpenChange={(open) => {
          if (!open && !pending) close()
        }}
      >
        <DialogContent
          className="users-dialog"
          showCloseButton={!pending}
          onCloseAutoFocus={restoreFocus}
        >
          <DialogHeader>
            <DialogTitle>
              {existing ? 'Изменить пользователя' : 'Создать пользователя'}
            </DialogTitle>
            <DialogDescription>
              {existing
                ? existing.login
                : 'Выберите роль и задайте временный пароль для первого входа.'}
            </DialogDescription>
          </DialogHeader>
          {error !== null && <StatusMessage error={error} focus />}
          <form onSubmit={submit} aria-busy={pending}>
            <fieldset
              disabled={pending || confirmation !== null}
              className="users-form-fields"
            >
              {!existing && (
                <div className="field">
                  <Label htmlFor="user-login">Логин</Label>
                  <Input
                    id="user-login"
                    name="login"
                    required
                    maxLength={128}
                    autoComplete="off"
                  />
                </div>
              )}
              <div className="field">
                <Label htmlFor="user-name">Имя</Label>
                <Input
                  id="user-name"
                  name="display_name"
                  required
                  maxLength={256}
                  defaultValue={existing?.display_name ?? ''}
                />
              </div>
              <div className="field">
                <Label htmlFor="user-role">Роль</Label>
                <select
                  id="user-role"
                  value={role}
                  onChange={(event) =>
                    setRole(event.target.value as User['role'])
                  }
                >
                  <RoleOptions />
                </select>
                <p className="field-hint">
                  Читатель просматривает отчёты, автор создаёт их, администратор
                  управляет системой.
                </p>
              </div>
              {existing ? (
                <label className="users-active-control">
                  <input
                    type="checkbox"
                    checked={active}
                    onChange={(event) => setActive(event.target.checked)}
                  />
                  Учётная запись активна
                </label>
              ) : (
                <div className="field">
                  <Label htmlFor="user-password">Временный пароль</Label>
                  <Input
                    ref={password}
                    id="user-password"
                    type="password"
                    autoComplete="new-password"
                    required
                    aria-describedby="user-password-hint"
                  />
                  <p className="field-hint" id="user-password-hint">
                    От 15 до 1024 символов. После сохранения пароль не
                    отображается.
                  </p>
                </div>
              )}
            </fieldset>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                disabled={pending}
                onClick={close}
              >
                Отмена
              </Button>
              <Button type="submit" disabled={pending}>
                {pending ? 'Сохранение…' : existing ? 'Сохранить' : 'Создать'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
      <AlertDialog
        open={confirmation !== null}
        onOpenChange={(open) => {
          if (!open && !pending) setConfirmation(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogTitle>Изменить доступ?</AlertDialogTitle>
          <AlertDialogDescription>
            Пользователь {existing?.login}:{' '}
            {confirmation?.role
              ? `роль «${userRoles[confirmation.role]}». `
              : ''}
            {confirmation?.is_active === false
              ? 'Учётная запись будет отключена. '
              : ''}
            Все текущие сеансы пользователя будут завершены.
            {existing?.user_id === self ? ' Вам потребуется войти снова.' : ''}
          </AlertDialogDescription>
          <AlertDialogFooter>
            <Button
              variant="outline"
              disabled={pending}
              onClick={() => setConfirmation(null)}
            >
              Отмена
            </Button>
            <Button
              disabled={pending}
              onClick={() => {
                if (confirmation) void send(confirmation)
              }}
            >
              {pending ? 'Сохранение…' : 'Подтвердить'}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

function ResetDialog({
  user,
  close,
  restoreFocus,
}: {
  user: AdminUser
  close: () => void
  restoreFocus: (event: Event) => void
}) {
  const [link, setLink] = useState<ResetLink | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [copyStatus, setCopyStatus] = useState('')
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (link) {
      input.current?.focus()
      input.current?.select()
    }
  }, [link])
  async function issue() {
    if (pending) return
    setPending(true)
    setError(null)
    try {
      setLink(await api.resetLink(user.user_id))
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }
  async function copy() {
    if (!link) return
    try {
      await navigator.clipboard.writeText(link.reset_url)
      setCopyStatus('Ссылка скопирована.')
    } catch {
      input.current?.focus()
      input.current?.select()
      setCopyStatus(
        'Не удалось скопировать автоматически. Скопируйте выделенную ссылку.',
      )
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) close()
      }}
    >
      <DialogContent
        className="users-dialog"
        showCloseButton={!pending}
        onCloseAutoFocus={restoreFocus}
      >
        <DialogHeader>
          <DialogTitle>Сбросить пароль</DialogTitle>
          <DialogDescription>
            Пользователь {user.login}. Ссылка действует 15 минут и разрешает
            сменить пароль один раз.
          </DialogDescription>
        </DialogHeader>
        {error !== null && <StatusMessage error={error} focus />}
        {link ? (
          <>
            <p>
              Передайте ссылку пользователю по защищённому каналу. После
              закрытия она больше не будет показана.
            </p>
            <div className="field">
              <Label htmlFor="reset-link">Одноразовая ссылка</Label>
              <Input
                ref={input}
                id="reset-link"
                readOnly
                value={link.reset_url}
                autoComplete="off"
              />
            </div>
            <p className="muted">Действует до {date(link.expires_at)}</p>
            {copyStatus && <p role="status">{copyStatus}</p>}
            <DialogFooter>
              <Button variant="outline" onClick={() => void copy()}>
                Копировать ссылку
              </Button>
              <Button onClick={close}>Готово</Button>
            </DialogFooter>
          </>
        ) : (
          <DialogFooter>
            <Button variant="outline" disabled={pending} onClick={close}>
              Отмена
            </Button>
            <Button disabled={pending} onClick={() => void issue()}>
              {pending ? 'Создание…' : 'Создать ссылку'}
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  )
}
