import type { ExtensionFilters } from '@/api/client'
import { InvalidSearch } from './navigation'

export function extensionsSearch(
  search: Record<string, unknown>,
): ExtensionFilters {
  for (const [key, value] of Object.entries(search)) {
    if (key === 'enabled') {
      if (typeof value !== 'boolean') throw new InvalidSearch()
    } else if (key === 'cursor') {
      if (
        typeof value !== 'string' ||
        !value ||
        /[\u0000-\u001f\u007f]/.test(value)
      )
        throw new InvalidSearch()
    } else throw new InvalidSearch()
  }
  return search as ExtensionFilters
}
