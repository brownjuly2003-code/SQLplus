import {
  createContext,
  useContext,
  useEffect,
  useId,
  useState,
  type ReactNode,
} from 'react'
import { Monitor, Moon, Sun } from 'lucide-react'
import { applyTheme, readTheme, type Theme } from '@/lib/theme'

const ThemeContext = createContext<{
  theme: Theme
  setTheme: (theme: Theme) => void
}>({ theme: 'system', setTheme: () => {} })

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState(readTheme)
  useEffect(() => {
    applyTheme(theme)
    const media = matchMedia('(prefers-color-scheme: dark)')
    const update = () => applyTheme(theme)
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [theme])
  function changeTheme(value: Theme) {
    try {
      localStorage.setItem('sqlplus-theme', value)
    } catch {
      /* Use the current tab without persistence. */
    }
    setTheme(value)
  }
  return (
    <ThemeContext value={{ theme, setTheme: changeTheme }}>
      {children}
    </ThemeContext>
  )
}

export function ThemeSelect() {
  const id = useId()
  const { theme, setTheme } = useContext(ThemeContext)
  const Icon = theme === 'dark' ? Moon : theme === 'light' ? Sun : Monitor
  return (
    <div className="theme-select">
      <Icon aria-hidden="true" size={16} />
      <label htmlFor={id} className="sr-only">
        Тема
      </label>
      <select
        id={id}
        value={theme}
        onChange={(event) => setTheme(event.target.value as Theme)}
      >
        <option value="light">Светлая</option>
        <option value="dark">Тёмная</option>
        <option value="system">Системная</option>
      </select>
    </div>
  )
}
