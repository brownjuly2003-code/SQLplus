import { useEffect, useRef } from 'react'
import { Link, useRouter } from '@tanstack/react-router'
import { ArrowLeft, FileQuestion, ShieldAlert } from 'lucide-react'
import { Button } from '@/components/ui/button'

export function ResultPage({ forbidden = false }: { forbidden?: boolean }) {
  const ref = useRef<HTMLHeadingElement>(null)
  const router = useRouter()
  useEffect(() => {
    ref.current?.focus()
  }, [forbidden])
  const Icon = forbidden ? ShieldAlert : FileQuestion
  return (
    <div className="result-page">
      <div className="result-icon">
        <Icon aria-hidden="true" size={32} />
      </div>
      <span className="eyebrow">{forbidden ? '403' : '404'}</span>
      <h1 ref={ref} tabIndex={-1}>
        {forbidden ? 'Недостаточно прав' : 'Страница не найдена'}
      </h1>
      <p
        className="muted"
        data-message-key={forbidden ? 'route.forbidden' : 'route.not_found'}
      >
        {forbidden
          ? 'Недостаточно прав для этого раздела.'
          : 'Страница не найдена.'}
      </p>
      <div className="result-actions">
        <Button asChild>
          <Link to="/">В каталог</Link>
        </Button>
        <Button variant="outline" onClick={() => router.history.back()}>
          <ArrowLeft aria-hidden="true" />
          Назад
        </Button>
      </div>
    </div>
  )
}
