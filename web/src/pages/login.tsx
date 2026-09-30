import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { ArrowRight, KeyRound } from 'lucide-react'
import { api, clearSession } from '@/api/client'
import { clearResetToken, getResetToken, safeRedirect } from '@/lib/navigation'
import { FormError } from '@/lib/messages'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Card, CardContent } from '@/components/ui/card'
import { StatusMessage } from '@/components/status-message'

export function LoginPage() {
  const router = useRouter()
  const queryClient = useQueryClient()
  const loginRef = useRef<HTMLInputElement>(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [success, setSuccess] = useState(false)
  const token = getResetToken()
  useEffect(() => {
    if (success) loginRef.current?.focus()
  }, [success])
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setPending(true)
    setError(null)
    try {
      if (token) {
        const password = String(fields.get('new_password'))
        if ([...password].length < 15 || [...password].length > 1024) {
          setError(new FormError('auth.password_policy'))
          return
        }
        if (password !== fields.get('repeat_password')) {
          setError(new FormError('auth.password_mismatch'))
          return
        }
        await api.reset({ token, new_password: password })
        clearResetToken()
        clearSession()
        queryClient.clear()
        queryClient.setQueryData(['auth', 'me'], null)
        setSuccess(true)
        await router.invalidate()
      } else {
        const session = await api.login({
          login: String(fields.get('login')),
          password: String(fields.get('password')),
        })
        queryClient.clear()
        queryClient.setQueryData(['auth', 'me'], session.user)
        const redirect = safeRedirect(
          new URLSearchParams(window.location.search).get('redirect'),
        )
        await router.navigate({ href: redirect, replace: true })
      }
    } catch (caught) {
      setError(caught)
    } finally {
      setPending(false)
    }
  }
  return (
    <div className="login-layout">
      <div className="login-intro" aria-hidden="true">
        <span className="eyebrow">РАБОЧЕЕ ПРОСТРАНСТВО ДАННЫХ</span>
        <p>
          От вопроса
          <br />к ясному ответу<span className="accent-dot">.</span>
        </p>
        <span className="intro-line" />
        <span className="intro-note">
          Ваши отчёты. Нужные данные. Одна точка входа.
        </span>
      </div>
      <Card className="login-card">
        <CardContent>
          <div className="login-icon">
            <KeyRound aria-hidden="true" size={22} />
          </div>
          <h1>{token ? 'Новый пароль' : 'Вход в SQLplus'}</h1>
          <p className="muted">
            {token
              ? 'Задайте новый пароль для вашей учётной записи.'
              : 'Используйте вашу рабочую учётную запись.'}
          </p>
          {success && (
            <p role="status" className="success-message">
              Пароль изменён. Войдите с новым паролем.
            </p>
          )}
          {error !== null && (
            <StatusMessage error={error} login={!token} focus />
          )}
          <form onSubmit={submit} aria-busy={pending}>
            {token ? (
              <>
                <div className="field">
                  <Label htmlFor="new-password">Новый пароль</Label>
                  <Input
                    id="new-password"
                    name="new_password"
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={15}
                    maxLength={2048}
                    autoFocus
                    aria-describedby="password-policy"
                  />
                </div>
                <p id="password-policy" className="field-hint">
                  От 15 до 1024 символов, без обязательных специальных знаков.
                </p>
                <div className="field">
                  <Label htmlFor="repeat-password">Повторите пароль</Label>
                  <Input
                    id="repeat-password"
                    name="repeat_password"
                    type="password"
                    autoComplete="new-password"
                    required
                  />
                </div>
              </>
            ) : (
              <>
                <div className="field">
                  <Label htmlFor="login">Логин</Label>
                  <Input
                    ref={loginRef}
                    id="login"
                    name="login"
                    autoComplete="username"
                    required
                    autoFocus
                    onFocus={() => setError(null)}
                  />
                </div>
                <div className="field">
                  <Label htmlFor="password">Пароль</Label>
                  <Input
                    id="password"
                    name="password"
                    type="password"
                    autoComplete="current-password"
                    required
                  />
                </div>
              </>
            )}
            <Button
              className="login-submit"
              type="submit"
              size="lg"
              disabled={pending}
            >
              {pending
                ? token
                  ? 'Сохранение…'
                  : 'Вход…'
                : token
                  ? 'Сохранить пароль'
                  : 'Войти'}
              <ArrowRight aria-hidden="true" size={17} />
            </Button>
          </form>
          <p className="login-note">
            {token
              ? 'После смены пароля потребуется войти снова.'
              : 'Доступ к отчётам определяется вашей учётной записью.'}
          </p>
        </CardContent>
      </Card>
    </div>
  )
}
