import { useEffect, useRef, useState } from 'react'
import {
  api,
  type EditorDraft,
  type HistoryPage,
  type PublicationAction,
  type ReportCard,
} from '@/api/client'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { StatusMessage } from '@/components/status-message'

export function AuthorPublication({
  report,
  onReport,
  onRefresh,
  slug,
  draft,
  dirty,
  busy,
  onDraft,
  onFailure,
  onAnnounce,
  onBusy,
  onBeforeSeal,
  onSealBlocked,
}: {
  report: ReportCard
  onReport: (report: ReportCard | ((current: ReportCard) => ReportCard)) => void
  onRefresh: () => Promise<ReportCard>
  slug: string
  draft: EditorDraft
  dirty: boolean
  busy: boolean
  onDraft: (draft: EditorDraft) => void
  onFailure: (error: unknown, action: PublicationAction) => void
  onAnnounce: (text: string) => void
  onBusy: (busy: boolean) => void
  onBeforeSeal: () => Promise<boolean>
  onSealBlocked: () => void
}) {
  const [revisions, setRevisions] = useState<HistoryPage['items']>([])
  const [publishedNumber, setPublishedNumber] = useState<number | null>(null)
  const [selected, setSelected] = useState('')
  const [action, setAction] = useState<PublicationAction | null>(null)
  const [note, setNote] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const submitting = useRef(false)
  const confirmed = useRef(false)
  const failure = useRef<{ error: unknown; action: PublicationAction } | null>(
    null,
  )
  const opening = useRef(false)
  const blockedSeal = useRef(false)
  const refreshedDraft = useRef<EditorDraft | null>(null)
  const dirtyRef = useRef(dirty)
  dirtyRef.current = dirty

  async function refresh() {
    const report = await onRefresh()
    const items: HistoryPage['items'] = []
    let cursor: string | null = null
    do {
      const page = await api.history(slug, cursor ?? undefined)
      items.push(...page.items)
      cursor = page.next_cursor
    } while (cursor)
    setPublishedNumber(
      items.find((i) => i.revision.revision_id === report.published_revision_id)
        ?.revision.revision_no ?? null,
    )
    setRevisions(items)
    return { report, items }
  }
  useEffect(() => {
    void refresh().catch(setError)
  }, [slug])
  useEffect(() => {
    onBusy(action !== null || pending)
  }, [action, pending, onBusy])

  async function open(next: PublicationAction) {
    if (busy || submitting.current || opening.current) return
    setError(null)
    opening.current = true
    try {
      if (next === 'seal' && !(await onBeforeSeal())) return
      if (next === 'seal' && dirtyRef.current) {
        onAnnounce('Сначала сохраните изменения перед Seal.')
        document.querySelector<HTMLButtonElement>('[data-author-save]')?.focus()
        return
      }
      const { report, items } = await refresh()
      if (next === 'retire' && !report.published_revision_id) {
        onAnnounce('Опубликованной ревизии нет: отчёт уже снят с публикации.')
        trigger.current?.focus()
        return
      }
      let selected = items[0]?.revision.revision_id ?? ''
      if (next === 'publish') {
        for (const item of items) {
          const detail = await api.revision(slug, item.revision.revision_id)
          if (detail.source_draft_version === draft.version) {
            selected = detail.revision_id
            break
          }
        }
      }
      setSelected(selected)
      setNote('')
      confirmed.current = false
      failure.current = null
      refreshedDraft.current = null
      setAction(next)
    } catch (error) {
      setError(error)
    } finally {
      opening.current = false
    }
  }
  async function submit() {
    if (!action || submitting.current || confirmed.current) return
    if (action === 'seal' && dirtyRef.current) {
      setAction(null)
      onAnnounce('Сначала сохраните изменения перед Seal.')
      return
    }
    submitting.current = true
    setPending(true)
    if (action === 'seal' && !(await onBeforeSeal())) {
      blockedSeal.current = true
      submitting.current = false
      setPending(false)
      setAction(null)
      return
    }
    const revisionId =
      action === 'retire' ? report?.published_revision_id : selected
    if (action !== 'seal' && !revisionId) {
      submitting.current = false
      setPending(false)
      setAction(null)
      onAnnounce(
        action === 'retire'
          ? 'Опубликованной ревизии нет: отчёт уже снят с публикации.'
          : 'Ревизии для публикации нет. Сначала запечатайте черновик.',
      )
      return
    }
    confirmed.current = true
    setError(null)
    const key = crypto.randomUUID()
    const body =
      action === 'seal'
        ? { version: draft.version, note: note || null }
        : { revision_id: revisionId!, note: note || null }
    try {
      const result = await api.publication(slug, action, body, key)
      const number =
        'revision_no' in result
          ? result.revision_no
          : revisions.find((i) => i.revision.revision_id === result.revision_id)
              ?.revision.revision_no
      const outcome = `Ревизия ${number ?? result.revision_id} (id ${result.revision_id}) · ${action === 'seal' ? 'запечатана' : action === 'publish' ? 'published' : 'retired'}`
      if (action !== 'seal') {
        onReport((current) =>
          current
            ? {
                ...current,
                status: action === 'publish' ? 'published' : 'retired',
                published_revision_id:
                  action === 'publish' ? result.revision_id : null,
              }
            : current,
        )
        setPublishedNumber(action === 'publish' ? (number ?? null) : null)
      }
      onAnnounce(`Версия ${draft.version} · ${outcome}`)
      try {
        const next = await api.draft(slug)
        refreshedDraft.current = next
        await refresh()
        onAnnounce(`Версия ${next.version} · ${outcome}`)
      } catch (error) {
        setError(error)
      }
    } catch (error) {
      failure.current = { error, action }
    } finally {
      submitting.current = false
      setPending(false)
      setAction(null)
    }
  }
  const labels = { seal: 'Seal', publish: 'Publish', retire: 'Retire' }
  return (
    <>
      <div className="author-publication">
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button ref={trigger} variant="outline" disabled={busy || pending}>
              Seal ▾
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {(['seal', 'publish', 'retire'] as const).map((item) => {
              const allowed =
                item === 'seal'
                  ? report?.capabilities.can_edit
                  : report?.capabilities.can_publish
              const missing =
                item === 'retire' && !report?.published_revision_id
              return (
                <DropdownMenuItem
                  key={item}
                  disabled={!allowed || missing}
                  aria-describedby={!allowed ? 'publication-rights' : undefined}
                  title={
                    !allowed
                      ? `Требуется ${item === 'seal' ? 'can_edit' : 'can_publish'}`
                      : missing
                        ? 'Нет опубликованной ревизии'
                        : undefined
                  }
                  onSelect={() => {
                    void open(item)
                  }}
                >
                  {labels[item]}
                </DropdownMenuItem>
              )
            })}
            {!report?.capabilities.can_publish && (
              <p id="publication-rights" className="px-2 py-1 text-sm">
                Для Publish и Retire требуется can_publish.
              </p>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
        <p className="muted text-sm">
          Статус: {report?.status ?? 'загрузка'} · Опубликованная ревизия:{' '}
          {publishedNumber ?? '—'} · Версия черновика: {draft.version}
        </p>
        {report?.status === 'published' && (
          <a
            className="text-sm underline"
            href={`/r/${encodeURIComponent(slug)}`}
          >
            Открыть отчёт
          </a>
        )}
        {error !== null && <StatusMessage error={error} />}
      </div>
      <Dialog
        open={action !== null}
        onOpenChange={(open) => {
          if (!open && !submitting.current) setAction(null)
        }}
      >
        <DialogContent
          onEscapeKeyDown={(e) => {
            if (submitting.current) e.preventDefault()
          }}
          onPointerDownOutside={(e) => {
            if (submitting.current) e.preventDefault()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            trigger.current?.focus()
            if (blockedSeal.current) {
              blockedSeal.current = false
              onSealBlocked()
            }
            if (refreshedDraft.current) {
              const next = refreshedDraft.current
              refreshedDraft.current = null
              onDraft(next)
            }
            if (failure.current !== null) {
              const { error, action } = failure.current
              failure.current = null
              onFailure(error, action)
            }
          }}
        >
          <DialogTitle>
            Подтвердить {action ? labels[action] : 'действие'}
          </DialogTitle>
          <DialogDescription>
            {action === 'seal'
              ? `Запечатать версию черновика ${draft.version}? Сервер проверит предпросмотр, сортировку и связи.`
              : action === 'publish'
                ? 'Опубликовать выбранную ревизию? Она станет доступна читателям с can_view.'
                : `Снять опубликованную ревизию ${publishedNumber ?? report?.published_revision_id}? Отчёт исчезнет из каталога читателей.`}
          </DialogDescription>
          {action === 'publish' && (
            <div className="grid gap-2">
              <Label htmlFor="publication-revision">
                Ревизия для публикации
              </Label>
              <select
                id="publication-revision"
                className="author-select"
                value={selected}
                disabled={pending}
                onChange={(e) => setSelected(e.target.value)}
              >
                {revisions.map(({ revision }) => (
                  <option
                    key={revision.revision_id}
                    value={revision.revision_id}
                  >
                    Ревизия {revision.revision_no} (id {revision.revision_id})
                  </option>
                ))}
              </select>
              {!revisions.length && <p>Сначала запечатайте черновик.</p>}
            </div>
          )}
          <div className="grid gap-2">
            <Label htmlFor="publication-note">Примечание (необязательно)</Label>
            <Input
              id="publication-note"
              value={note}
              disabled={pending}
              onChange={(e) => setNote(e.target.value)}
            />
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={pending}
              onClick={() => setAction(null)}
            >
              Отмена
            </Button>
            <Button
              disabled={pending || (action === 'publish' && !selected)}
              onClick={() => void submit()}
            >
              {pending ? 'Выполнение…' : 'Подтвердить'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}
