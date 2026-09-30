import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { ChevronDown, LogOut } from 'lucide-react'
import { api, clearSession, type User } from '@/api/client'
import { Button } from './ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from './ui/dropdown-menu'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from './ui/alert-dialog'
import { StatusMessage } from './status-message'

const roleNames = {
  admin: 'Администратор',
  author: 'Автор',
  viewer: 'Читатель',
}

export function UserMenu({ user }: { user: User }) {
  const queryClient = useQueryClient()
  const router = useRouter()
  const [confirm, setConfirm] = useState<'current' | 'all' | null>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  async function logout() {
    setPending(true)
    setError(null)
    try {
      await api.logout(confirm === 'all')
      clearSession()
      queryClient.setQueryData(['auth', 'me'], null)
      await router.navigate({ to: '/login', replace: true })
      queryClient.clear()
      setConfirm(null)
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }
  const initials = user.display_name
    .split(' ')
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => [...word][0])
    .join('')
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            className="user-trigger"
            aria-label={user.display_name}
          >
            <span className="avatar" aria-hidden="true">
              {initials}
            </span>
            <span className="user-name">{user.display_name}</span>
            <ChevronDown aria-hidden="true" size={14} />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="end"
          onCloseAutoFocus={(event) => {
            if (confirm) event.preventDefault()
          }}
        >
          <DropdownMenuLabel>
            {user.display_name}
            <span className="menu-role">{roleNames[user.role]}</span>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            onSelect={() => {
              setError(null)
              setConfirm('current')
            }}
          >
            <LogOut aria-hidden="true" />
            Выйти
          </DropdownMenuItem>
          <DropdownMenuItem
            onSelect={() => {
              setError(null)
              setConfirm('all')
            }}
          >
            Выйти на всех устройствах
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <AlertDialog
        open={confirm !== null}
        onOpenChange={(open) => {
          if (!open && !pending) setConfirm(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirm === 'all' ? 'Завершить все сеансы?' : 'Завершить сеанс?'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirm === 'all'
                ? 'Вам потребуется войти снова на каждом устройстве.'
                : 'Для продолжения работы потребуется войти снова.'}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {error !== null && <StatusMessage error={error} focus />}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={pending}>Отмена</AlertDialogCancel>
            <AlertDialogAction
              disabled={pending}
              onClick={(event) => {
                event.preventDefault()
                void logout()
              }}
            >
              {pending
                ? 'Выход…'
                : confirm === 'all'
                  ? 'Выйти на всех устройствах'
                  : 'Выйти'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
