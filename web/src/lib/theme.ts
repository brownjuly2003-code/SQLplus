export type Theme = 'light' | 'dark' | 'system'

export function readTheme(): Theme {
  try {
    const stored = localStorage.getItem('sqlplus-theme')
    if (stored === 'light' || stored === 'dark' || stored === 'system')
      return stored
  } catch {
    /* A theme remains usable when browser storage is unavailable. */
  }
  return 'system'
}

export function applyTheme(theme: Theme) {
  const dark =
    theme === 'dark' ||
    (theme === 'system' && matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.className = dark ? 'dark' : 'light'
}
