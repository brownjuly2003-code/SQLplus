import { useRef, useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api, type PurgeRequest, type PurgeResult } from '@/api/client'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'

export function RetentionDialog({ userId }: { userId: string }) {
  const cache = useQueryClient()
  const [open, setOpen] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [entity, setEntity] = useState<PurgeRequest['entity']>('run')
  const [batch, setBatch] = useState('1000')
  const [result, setResult] = useState<{
    data: PurgeResult
    preview: boolean
  } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState(false)
  const lock = useRef(false)
  const calculateButton = useRef<HTMLButtonElement>(null)

  function reset() {
    setResult(null)
    setError(null)
  }
  async function send(preview: boolean) {
    const size = Number(batch)
    if (lock.current || !Number.isInteger(size) || size < 1 || size > 10000)
      return
    if (!preview && (!result?.preview || !result.data.matched)) return
    lock.current = true
    setPending(true)
    setError(null)
    try {
      const data = await api.purgeRetention({
        entity,
        batch_size: size,
        dry_run: preview,
      })
      setResult({ data, preview })
    } catch (caught) {
      setResult(null)
      setError(caught)
    } finally {
      // A lost response may follow a committed deletion: refresh without retrying it.
      if (!preview)
        void cache.invalidateQueries({ queryKey: ['admin', 'runs', userId] })
      lock.current = false
      setPending(false)
      setConfirm(false)
    }
  }
  function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void send(true)
  }
  const data = result?.data
  const label = entity === 'run' ? 'Завершённые запуски' : 'Истёкшие сессии'
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (lock.current) return
        setOpen(value)
        reset()
      }}
    >
      <DialogTrigger asChild>
        <Button variant="outline">Очистить старые записи</Button>
      </DialogTrigger>
      <DialogContent className="users-dialog" showCloseButton={!pending}>
        <DialogHeader>
          <DialogTitle>Очистка старых записей</DialogTitle>
          <DialogDescription>
            Сначала рассчитайте пакет, затем подтвердите удаление. Фильтры
            журнала не ограничивают очистку. Активные запуски и история отчётов
            сохраняются.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={calculate}>
          <fieldset disabled={pending} className="users-form-fields">
            <div className="grid gap-2">
              <Label htmlFor="retention-entity">Что очистить</Label>
              <select
                id="retention-entity"
                value={entity}
                onChange={(event) => {
                  setEntity(event.target.value as PurgeRequest['entity'])
                  reset()
                }}
              >
                <option value="run">Завершённые запуски</option>
                <option value="session">Истёкшие сессии</option>
              </select>
            </div>
            <div className="grid gap-2">
              <Label htmlFor="retention-batch">Размер пакета</Label>
              <Input
                id="retention-batch"
                type="number"
                min={1}
                max={10000}
                step={1}
                required
                value={batch}
                aria-describedby="retention-limit"
                onChange={(event) => {
                  setBatch(event.target.value)
                  reset()
                }}
              />
              <p id="retention-limit" className="muted text-sm">
                От 1 до 10 000 записей за одно подтверждение.
              </p>
            </div>
            <Button ref={calculateButton} type="submit" variant="outline">
              {pending
                ? 'Обработка…'
                : result && !result.preview && data?.has_more
                  ? 'Рассчитать следующий пакет'
                  : 'Рассчитать'}
            </Button>
          </fieldset>
        </form>
        {error !== null && (
          <div className="grid gap-2">
            <StatusMessage error={error} />
            <p className="text-sm">
              Результат запроса не подтверждён. Перед повторным удалением
              выполните новый расчёт.
            </p>
          </div>
        )}
        {data && (
          <div role="status" className="grid gap-2 text-sm">
            <p>
              {result?.preview
                ? `В пакете: ${data.matched}. Ничего не удалено.`
                : `Удалено: ${data.deleted}.`}
            </p>
            <p>
              {label}. Срок хранения: {data.keep_days} дней
              {entity === 'session' ? ' после истечения сессии' : ''}.
            </p>
            <p>
              Граница очистки (UTC):{' '}
              <time dateTime={data.cutoff}>{data.cutoff}</time>.
            </p>
            <p>
              {data.has_more
                ? 'Есть ещё записи. Каждый следующий пакет требует нового расчёта и подтверждения.'
                : 'Других подходящих записей на момент расчёта нет.'}
            </p>
          </div>
        )}
        <AlertDialog
          open={confirm}
          onOpenChange={(value) => {
            if (!lock.current) setConfirm(value)
          }}
        >
          {result?.preview && data && data.matched > 0 && (
            <AlertDialogTrigger asChild>
              <Button disabled={pending}>Удалить пакет</Button>
            </AlertDialogTrigger>
          )}
          <AlertDialogContent
            className="users-dialog"
            onCloseAutoFocus={(event) => {
              if (!result?.preview) {
                event.preventDefault()
                calculateButton.current?.focus()
              }
            }}
          >
            <AlertDialogTitle>Удалить старые записи?</AlertDialogTitle>
            <AlertDialogDescription>
              {label}: не более {batch} записей. Удаление необратимо. Фильтры
              журнала не ограничивают очистку. Предварительная оценка может
              измениться: сервер повторно применит действующий срок хранения.
            </AlertDialogDescription>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={pending}>Отмена</AlertDialogCancel>
              <Button disabled={pending} onClick={() => void send(false)}>
                {pending ? 'Удаление…' : 'Подтвердить удаление'}
              </Button>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </DialogContent>
    </Dialog>
  )
}
