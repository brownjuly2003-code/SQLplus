import { useRef, useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  api,
  type AdminExtension,
  type ExtensionFilters,
  type PatchExtensionBody,
} from '@/api/client'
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
  DialogFooter,
} from '@/components/ui/dialog'
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
} from '@/components/ui/alert-dialog'
import { FormError } from '@/lib/messages'

function sameOrigin(left: string, right: string) {
  try {
    return new URL(left).origin === new URL(right).origin
  } catch {
    return false
  }
}

export function AdminExtensionsPage({
  userId,
  filters,
  onNavigate,
}: {
  userId: string
  filters: ExtensionFilters
  onNavigate: (next: ExtensionFilters) => void
}) {
  const cache = useQueryClient()
  const [selected, setSelected] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const opener = useRef<HTMLElement | null>(null)
  const createButton = useRef<HTMLButtonElement>(null)
  const result = useQuery({
    queryKey: ['admin', 'extensions', userId, filters],
    queryFn: ({ signal }) => api.adminExtensions(filters, signal),
  })
  function select(id: string) {
    opener.current = document.activeElement as HTMLElement
    setNotice('')
    setSelected(id)
  }
  function invalidate() {
    void cache.invalidateQueries({ queryKey: ['admin', 'extensions', userId] })
    void cache.invalidateQueries({ queryKey: ['extensions', userId] })
  }
  return (
    <div className="users-page">
      <AdminNavigation />
      <div className="catalog-heading">
        <div className="page-heading">
          <span className="eyebrow">АДМИНИСТРИРОВАНИЕ</span>
          <h1>Расширения</h1>
          <p className="muted">Сервисы вопросов и доступ к ним.</p>
        </div>
        <Button ref={createButton} onClick={() => select('new')}>
          Добавить расширение
        </Button>
      </div>
      <div className="users-filters">
        <div className="field">
          <Label htmlFor="extensions-enabled">Фильтр по состоянию</Label>
          <select
            id="extensions-enabled"
            value={filters.enabled === undefined ? '' : String(filters.enabled)}
            onChange={(event) =>
              onNavigate({
                enabled:
                  event.target.value === ''
                    ? undefined
                    : event.target.value === 'true',
              })
            }
          >
            <option value="">Все расширения</option>
            <option value="true">Включённые</option>
            <option value="false">Выключенные</option>
          </select>
        </div>
      </div>
      {notice && (
        <p role="status" className="success-message">
          {notice}
        </p>
      )}
      {result.isPending && <p role="status">Загрузка расширений…</p>}
      {result.isError && (
        <div className="users-feedback">
          <StatusMessage error={result.error} />
          <Button variant="outline" onClick={() => void result.refetch()}>
            Повторить загрузку
          </Button>
        </div>
      )}
      {result.data && !result.isError && (
        <>
          {!result.data.items.length ? (
            <div
              className="users-empty"
              role="status"
              data-message-key="admin.empty"
            >
              <strong>Расширения не найдены</strong>
              <p className="muted">Измените фильтр или добавьте сервис.</p>
            </div>
          ) : (
            <div
              className="catalog-table-scroll users-table-scroll"
              role="region"
              aria-label="Список расширений"
              tabIndex={0}
            >
              <table className="catalog-table" aria-label="Расширения">
                <thead>
                  <tr>
                    <th>Название</th>
                    <th>Тип</th>
                    <th>Состояние</th>
                    <th>Токен</th>
                    <th>Действия</th>
                  </tr>
                </thead>
                <tbody>
                  {result.data.items.map((item) => (
                    <tr key={item.extension_id}>
                      <td>
                        <strong>{item.name}</strong>
                      </td>
                      <td>NL</td>
                      <td>
                        <span
                          className={`users-state ${item.enabled ? 'is-active' : ''}`}
                        >
                          {item.enabled ? 'Включено' : 'Выключено'}
                        </span>
                      </td>
                      <td>
                        {item.auth_configured ? 'Настроен' : 'Не настроен'}
                      </td>
                      <td>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => select(item.extension_id)}
                        >
                          Открыть
                        </Button>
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
                onClick={() => onNavigate({ enabled: filters.enabled })}
              >
                Первая страница
              </Button>
            )}
            {result.data.next_cursor && (
              <Button
                variant="outline"
                onClick={() =>
                  onNavigate({ ...filters, cursor: result.data.next_cursor! })
                }
              >
                Следующая страница
              </Button>
            )}
          </div>
        </>
      )}
      {selected !== null && (
        <ExtensionDialog
          key={selected}
          id={selected}
          close={() => setSelected(null)}
          invalidate={invalidate}
          saved={(deleted) => {
            if (deleted) opener.current = null
            setSelected(null)
            setNotice(deleted ? 'Расширение удалено.' : 'Расширение сохранено.')
            invalidate()
          }}
          restoreFocus={(event) => {
            event.preventDefault()
            ;(opener.current?.isConnected
              ? opener.current
              : createButton.current
            )?.focus()
          }}
        />
      )}
    </div>
  )
}

function ExtensionDialog({
  id,
  close,
  saved,
  invalidate,
  restoreFocus,
}: {
  id: string
  close: () => void
  saved: (deleted: boolean) => void
  invalidate: () => void
  restoreFocus: (event: Event) => void
}) {
  const [pending, setPending] = useState(false)
  const detail = useQuery({
    queryKey: ['extension-detail', id],
    queryFn: ({ signal }) => api.adminExtension(id, signal),
    enabled: id !== 'new',
    gcTime: 0,
  })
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
        onEscapeKeyDown={(event) => {
          if (pending) event.preventDefault()
        }}
        onPointerDownOutside={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>
            {id === 'new' ? 'Добавить расширение' : 'Карточка расширения'}
          </DialogTitle>
          <DialogDescription>
            Тип NL. Токен доступен только для записи. Включение сервиса не
            проверяет его доступность.
          </DialogDescription>
        </DialogHeader>
        {id !== 'new' && detail.isPending && (
          <p role="status">Загрузка карточки…</p>
        )}
        {id !== 'new' && detail.isError && (
          <>
            <StatusMessage error={detail.error} />
            <Button onClick={() => void detail.refetch()}>
              Повторить загрузку
            </Button>
          </>
        )}
        {(id === 'new' || (detail.data && !detail.isError)) && (
          <ExtensionForm
            existing={detail.data}
            pending={pending}
            setPending={setPending}
            close={close}
            saved={saved}
            invalidate={invalidate}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

function ExtensionForm({
  existing,
  pending,
  setPending,
  close,
  saved,
  invalidate,
}: {
  existing?: AdminExtension
  pending: boolean
  setPending: (value: boolean) => void
  close: () => void
  saved: (deleted: boolean) => void
  invalidate: () => void
}) {
  const [auth, setAuth] = useState('keep')
  const [error, setError] = useState<unknown>(null)
  const [confirmation, setConfirmation] = useState<'clear' | 'delete' | null>(
    null,
  )
  const busy = useRef(false)
  const token = useRef<HTMLInputElement>(null)
  const bodyToConfirm = useRef<PatchExtensionBody | null>(null)
  const saveButton = useRef<HTMLButtonElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const confirmOpener = useRef<HTMLButtonElement | null>(null)
  async function send(body: PatchExtensionBody | null) {
    if (busy.current) return
    busy.current = true
    setPending(true)
    setError(null)
    try {
      if (body === null && existing)
        await api.deleteExtension(existing.extension_id)
      else if (body && existing)
        await api.patchExtension(existing.extension_id, body)
      else if (body)
        await api.createExtension({
          ...body,
          kind: 'nl',
          name: body.name!,
          base_url: body.base_url!,
        })
      saved(body === null)
    } catch (failure) {
      setError(failure)
      setConfirmation(null)
      invalidate()
    } finally {
      if (token.current) token.current.value = ''
      bodyToConfirm.current = null
      busy.current = false
      setPending(false)
    }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy.current) return
    const fields = new FormData(event.currentTarget)
    const body: PatchExtensionBody = {}
    const name = String(fields.get('name')).trim()
    const base_url = String(fields.get('base_url')).trim()
    const enabled = fields.has('enabled')
    if (!existing || name !== existing.name) body.name = name
    if (!existing || base_url !== existing.base_url) body.base_url = base_url
    if (!existing || enabled !== existing.enabled) body.enabled = enabled
    if (
      existing?.auth_configured &&
      auth === 'keep' &&
      body.base_url !== undefined &&
      !sameOrigin(body.base_url, existing.base_url)
    ) {
      // The stored token never follows the row to a new origin. The API
      // refuses such a PATCH too; this only spares the round trip.
      setAuth('replace')
      setError(new FormError('extension.auth_required'))
      return
    }
    if (auth === 'replace')
      body.auth = { type: 'bearer', token: token.current?.value ?? '' }
    if (auth === 'clear') {
      body.auth = null
      bodyToConfirm.current = body
      confirmOpener.current = saveButton.current
      setConfirmation('clear')
    } else if (Object.keys(body).length) void send(body)
    else close()
  }
  return (
    <>
      <form onSubmit={submit}>
        <fieldset disabled={pending} className="users-form-fields">
          <div className="field">
            <Label htmlFor="extension-name">Название</Label>
            <Input
              id="extension-name"
              name="name"
              defaultValue={existing?.name ?? ''}
              required
              maxLength={256}
            />
          </div>
          <div className="field">
            <Label htmlFor="extension-url">Адрес сервиса</Label>
            <Input
              id="extension-url"
              name="base_url"
              type="url"
              defaultValue={existing?.base_url ?? ''}
              required
              placeholder="https://service.example"
            />
          </div>
          <label className="users-active-control">
            <input
              type="checkbox"
              name="enabled"
              defaultChecked={existing?.enabled ?? false}
            />{' '}
            Включено
          </label>
          <p className="muted">
            Токен: {existing?.auth_configured ? 'настроен' : 'не настроен'}.
            Сохранённое значение не отображается.
          </p>
          <div className="field">
            <Label htmlFor="extension-auth">Действие с токеном</Label>
            <select
              id="extension-auth"
              value={auth}
              onChange={(event) => setAuth(event.target.value)}
            >
              <option value="keep">
                {existing ? 'Сохранить текущий' : 'Без токена'}
              </option>
              <option value="replace">Заменить</option>
              {existing && <option value="clear">Удалить</option>}
            </select>
          </div>
          {auth === 'replace' && (
            <div className="field">
              <Label htmlFor="extension-token">Bearer-токен</Label>
              <Input
                id="extension-token"
                type="password"
                autoComplete="new-password"
                ref={token}
                required
              />
            </div>
          )}
        </fieldset>
        {error != null && <StatusMessage error={error} focus />}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={pending}
            onClick={close}
          >
            Отмена
          </Button>
          <Button ref={saveButton} type="submit" disabled={pending}>
            {pending ? 'Сохранение…' : existing ? 'Сохранить' : 'Создать'}
          </Button>
        </DialogFooter>
      </form>
      {existing && (
        <>
          <Button
            ref={deleteButton}
            variant="outline"
            disabled={pending || existing.enabled}
            onClick={() => {
              confirmOpener.current = deleteButton.current
              setConfirmation('delete')
            }}
          >
            Удалить расширение
          </Button>
          {existing.enabled && (
            <p className="muted">
              Перед удалением выключите расширение и сохраните изменения.
            </p>
          )}
        </>
      )}
      <AlertDialog
        open={confirmation !== null}
        onOpenChange={(open) => {
          if (!open && !busy.current) {
            setConfirmation(null)
            bodyToConfirm.current = null
          }
        }}
      >
        <AlertDialogContent
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            confirmOpener.current?.focus()
          }}
        >
          <AlertDialogTitle>
            {confirmation === 'clear'
              ? 'Удалить токен?'
              : 'Удалить расширение?'}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {confirmation === 'clear'
              ? 'Токен будет удалён при сохранении изменений. Для восстановления потребуется ввести его заново.'
              : `Расширение «${existing?.name ?? ''}» будет удалено из реестра.`}
          </AlertDialogDescription>
          <AlertDialogFooter>
            <Button
              variant="outline"
              disabled={pending}
              onClick={() => {
                setConfirmation(null)
                bodyToConfirm.current = null
              }}
            >
              Отмена
            </Button>
            <Button
              disabled={pending}
              onClick={() =>
                void send(
                  confirmation === 'clear' ? bodyToConfirm.current : null,
                )
              }
            >
              {confirmation === 'clear' ? 'Удалить токен' : 'Удалить'}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
