import { useEffect, useRef } from 'react'
import { AlertCircle } from 'lucide-react'
import { Alert, AlertDescription } from './ui/alert'
import { messageFor } from '@/lib/messages'

export function StatusMessage({
  error,
  login = false,
  focus = false,
}: {
  error: unknown
  login?: boolean
  focus?: boolean
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (focus) ref.current?.focus()
  }, [error, focus])
  const message = messageFor(error, login)
  return (
    <Alert
      ref={ref}
      tabIndex={-1}
      variant="destructive"
      data-message-key={message.key}
    >
      <AlertCircle aria-hidden="true" />
      <AlertDescription>{message.text}</AlertDescription>
    </Alert>
  )
}
