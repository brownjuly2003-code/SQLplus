import { useQuery } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import { api, type User } from '@/api/client'

export function useEnabledExtensions(user: User) {
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  })
  return useQuery({
    // Recheck on navigation, including Back, without retaining an enabled row
    // from a previous screen. Shell and /ask share one request.
    queryKey: ['extensions', user.user_id, pathname],
    queryFn: ({ signal }) => api.enabledExtensions(signal),
    enabled: user.role !== 'viewer',
    gcTime: 0,
    staleTime: 0,
    retry: false,
  })
}
