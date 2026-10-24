import { Link } from '@tanstack/react-router'
import type { User } from '@/api/client'
import { useEnabledExtensions } from '@/lib/extensions'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { ResultPage } from './result'

export function AskPage({ user }: { user: User }) {
  const extensions = useEnabledExtensions(user)
  if (extensions.isPending) return <p role="status">Загрузка…</p>
  if (extensions.isError)
    return (
      <div className="result-page">
        <h1>Не удалось проверить доступность вопросов</h1>
        <StatusMessage error={extensions.error} />
        <Button variant="outline" onClick={() => void extensions.refetch()}>
          Повторить
        </Button>
      </div>
    )
  if (!extensions.data.items.length) return <ResultPage />
  return (
    <div className="result-page">
      <h1>Спросить</h1>
      <p role="status" data-message-key="extension.adapter_unavailable">
        Сервис вопросов пока недоступен. Отчёты и редактор продолжают работать.
      </p>
      <Button asChild>
        <Link to="/">В каталог</Link>
      </Button>
    </div>
  )
}
