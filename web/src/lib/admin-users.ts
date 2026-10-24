import type { UserFilters } from '@/api/client'
import { InvalidSearch } from './navigation'

export const userRoles = {
  admin: 'Администратор',
  author: 'Автор',
  viewer: 'Читатель',
}

export function usersSearch(search: Record<string, unknown>): UserFilters {
  for (const [key, value] of Object.entries(search)) {
    if (key === 'role') {
      if (typeof value !== 'string' || !Object.hasOwn(userRoles, value))
        throw new InvalidSearch()
    } else if (key === 'is_active') {
      if (typeof value !== 'boolean') throw new InvalidSearch()
    } else if (key === 'search' || key === 'cursor') {
      if (
        typeof value !== 'string' ||
        !value ||
        /[\u0000-\u001f\u007f]/.test(value) ||
        (key === 'search' && [...value].length > 256)
      )
        throw new InvalidSearch()
    } else throw new InvalidSearch()
  }
  return search as UserFilters
}
