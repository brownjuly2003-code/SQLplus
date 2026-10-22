import { useEffect, useRef, useState } from 'react'
import { Download } from 'lucide-react'
import type { ReportView } from '@/api/client'
import type { ReportSearch } from '@/lib/report-state'
import { exportReport } from '@/lib/report-export'
import { StatusMessage } from './status-message'
import { Button } from './ui/button'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from './ui/alert-dialog'

export function ReportExport({
  view,
  search,
  ready,
}: {
  view: ReportView
  search: ReportSearch
  ready: boolean
}) {
  const [confirm, setConfirm] = useState(false)
  const [bom, setBom] = useState(false)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState<unknown>(null)
  const active = useRef<AbortController | null>(null)
  const saved = useRef<string | null>(null)
  // The parent keys this component by revision, applied params, sort and drill
  // frame. Leaving any of them cancels the request and forgets its bytes.
  useEffect(
    () => () => {
      active.current?.abort()
      active.current = null
      if (saved.current) URL.revokeObjectURL(saved.current)
    },
    [],
  )

  function cancel() {
    active.current?.abort()
    active.current = null
    setBusy(false)
    setNotice('Экспорт отменён. Файл не сохранён.')
  }

  async function start() {
    if (!view.revision || !ready || active.current) return
    const controller = new AbortController()
    active.current = controller
    setError(null)
    setBusy(true)
    setNotice('Подготовка CSV…')
    if (saved.current) {
      URL.revokeObjectURL(saved.current)
      saved.current = null
    }
    try {
      const file = await exportReport(
        view.report.slug,
        view.revision.revision_id,
        { parameters: search.params ?? {}, sort: search.sort ?? [], bom },
        view.revision.export_budget.byte_cap,
        controller.signal,
        () => {
          if (!controller.signal.aborted) setNotice('Проверка результата…')
        },
      )
      if (controller.signal.aborted) return
      const url = URL.createObjectURL(file.blob)
      saved.current = url
      const link = document.createElement('a')
      link.href = url
      link.download = `${view.report.slug}-r${view.revision.revision_no}.csv`
      document.body.append(link)
      link.click()
      link.remove()
      setNotice(
        file.completeness === 'truncated'
          ? `CSV готов: ${file.rows} строк. Данные усечены по лимиту экспорта.`
          : file.completeness === 'complete_empty'
            ? 'Нет данных по заданным параметрам. CSV с заголовками готов.'
            : `CSV готов: ${file.rows} строк.`,
      )
    } catch (failure) {
      if (controller.signal.aborted) return
      setError(failure)
      setNotice('Файл не сохранён.')
    } finally {
      if (active.current === controller) {
        active.current = null
        setBusy(false)
      }
    }
  }

  return (
    <div className="report-export flex flex-wrap items-center gap-3">
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogTrigger asChild>
          <Button type="button" variant="outline" disabled={!ready || busy}>
            <Download size={15} aria-hidden="true" />
            Экспорт CSV
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Экспортировать CSV?</AlertDialogTitle>
            <AlertDialogDescription>
              Выгрузить отчёт «{view.report.title}» с применёнными параметрами и
              сортировкой? Экспорт охватывает все строки в пределах лимита.
              Изменения формы учитываются после нажатия «Выполнить».
            </AlertDialogDescription>
          </AlertDialogHeader>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={bom}
              onChange={(event) => setBom(event.target.checked)}
            />
            Добавить BOM для Excel
          </label>
          <AlertDialogFooter>
            <AlertDialogCancel type="button">Отмена</AlertDialogCancel>
            <AlertDialogAction type="button" onClick={() => void start()}>
              Экспортировать
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {busy && (
        <Button type="button" variant="outline" onClick={cancel}>
          Отменить экспорт
        </Button>
      )}
      <p role="status" aria-label="Экспорт CSV" aria-live="polite">
        {notice}
      </p>
      {error !== null && <StatusMessage error={error} />}
    </div>
  )
}
