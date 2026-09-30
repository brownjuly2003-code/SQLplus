import { useEffect, useRef, useState, type RefObject } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { ArrowUpRight, Table2 } from 'lucide-react'
import { api, type User } from '@/api/client'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from './ui/dialog'
import {
  Command,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from './ui/command'
import { StatusMessage } from './status-message'

export function CommandPalette({
  open,
  onOpenChange,
  user,
  opener,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  user: User
  opener: RefObject<HTMLElement | null>
}) {
  const router = useRouter()
  const [search, setSearch] = useState('')
  const [debounced, setDebounced] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const navigating = useRef(false)
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(search.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [search])
  const result = useQuery({
    queryKey: ['reports', user.user_id, 'palette', debounced],
    queryFn: ({ signal }) => api.reports(debounced, signal),
    enabled: open,
    staleTime: 0,
    refetchOnMount: 'always',
  })
  const loading =
    search.trim() !== debounced || result.isPending || result.isFetching
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="palette-content"
        showCloseButton={false}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          navigating.current = false
          input.current?.focus()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          if (!navigating.current) opener.current?.focus()
        }}
      >
        <DialogTitle className="sr-only">Найти отчёт</DialogTitle>
        <DialogDescription className="sr-only">
          Поиск доступных отчётов. Стрелки выбирают отчёт, Enter открывает,
          Escape закрывает поиск.
        </DialogDescription>
        <Command shouldFilter={false}>
          <CommandInput
            ref={input}
            aria-label="Поиск отчётов"
            placeholder="Название или описание отчёта…"
            value={search}
            maxLength={256}
            onValueChange={setSearch}
          />
          <CommandList aria-label="Доступные отчёты" aria-busy={loading}>
            {loading ? (
              <p className="palette-status" role="status">
                Загрузка…
              </p>
            ) : result.error ? (
              <StatusMessage error={result.error} />
            ) : !result.data?.items.length ? (
              <p className="palette-status" role="status">
                По вашему запросу ничего не найдено.
              </p>
            ) : (
              <CommandGroup heading="Отчёты">
                {result.data.items.map((report) => (
                  <CommandItem
                    key={report.report_id}
                    value={report.slug}
                    onSelect={() => {
                      navigating.current = true
                      onOpenChange(false)
                      void router.navigate({
                        to: '/r/$slug',
                        params: { slug: report.slug },
                      })
                    }}
                  >
                    <Table2 aria-hidden="true" />
                    <span className="palette-item">
                      <span>{report.title}</span>
                      <span className="muted">
                        {report.folder || 'Без папки'}
                        {report.status !== 'published' &&
                          ` · ${report.status === 'draft' ? 'Черновик' : 'Снят с публикации'}`}
                      </span>
                    </span>
                    <ArrowUpRight aria-hidden="true" className="ml-auto" />
                  </CommandItem>
                ))}
              </CommandGroup>
            )}
          </CommandList>
        </Command>
        <div className="palette-footer">
          <span>
            <kbd>↑ Вверх</kbd>
            <kbd>↓ Вниз</kbd> выбрать
          </span>
          <span>
            <kbd>Enter</kbd> открыть
          </span>
          <span>
            <kbd>Esc</kbd> закрыть
          </span>
        </div>
      </DialogContent>
    </Dialog>
  )
}
