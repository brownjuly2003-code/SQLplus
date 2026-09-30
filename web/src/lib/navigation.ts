export class InvalidSearch extends Error {
  constructor() {
    super('route.invalid_search')
  }
}

export function safeRedirect(value: unknown): string {
  if (
    typeof value !== 'string' ||
    !value.startsWith('/') ||
    value.startsWith('//') ||
    /[\\\u0000-\u0020\u007f]/.test(value)
  )
    return '/'
  try {
    const decoded = decodeURIComponent(value)
    if (decoded.startsWith('//') || /[\\\u0000-\u001f\u007f]/.test(decoded))
      return '/'
    const destination = new URL(value, 'https://sqlplus.invalid')
    if (
      destination.origin !== 'https://sqlplus.invalid' ||
      destination.pathname === '/login'
    )
      return '/'
    return destination.pathname + destination.search
  } catch {
    return '/'
  }
}

export function loginSearch(search: Record<string, unknown>) {
  if (Object.keys(search).some((key) => key !== 'redirect'))
    throw new InvalidSearch()
  return search.redirect === undefined
    ? {}
    : { redirect: safeRedirect(search.redirect) }
}

export function catalogSearch(search: Record<string, unknown>) {
  const allowed = ['folder', 'status', 'search', 'cursor']
  if (Object.keys(search).some((key) => !allowed.includes(key)))
    throw new InvalidSearch()
  for (const [key, value] of Object.entries(search)) {
    if (
      typeof value !== 'string' ||
      (key === 'status' &&
        !['published', 'draft', 'retired'].includes(value)) ||
      (key === 'search' && [...value].length > 256)
    )
      throw new InvalidSearch()
  }
  return search as {
    folder?: string
    status?: 'published' | 'draft' | 'retired'
    search?: string
    cursor?: string
  }
}

export function noSearch(search: Record<string, unknown>) {
  if (Object.keys(search).length) throw new InvalidSearch()
  return {}
}

let resetToken: string | null = null

export function captureResetToken() {
  const fragment = new URLSearchParams(window.location.hash.slice(1))
  if (fragment.has('reset_token')) {
    resetToken = fragment.get('reset_token')
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + window.location.search,
    )
  }
}

export function getResetToken() {
  return resetToken
}
export function clearResetToken() {
  resetToken = null
}
