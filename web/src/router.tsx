import { lazy, Suspense } from 'react'
import { QueryClient, queryOptions } from '@tanstack/react-query'
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  notFound,
  Outlet,
  redirect,
  useRouter,
  useRouterState,
} from '@tanstack/react-router'
import { api, ApiError, clearSession, onUnauthenticated } from '@/api/client'
import {
  captureResetToken,
  catalogSearch,
  getResetToken,
  InvalidSearch,
  loginSearch,
  noSearch,
  safeRedirect,
} from '@/lib/navigation'
import { Brand } from '@/components/brand'
import { Shell } from '@/components/shell'
import { ThemeProvider, ThemeSelect } from '@/components/theme-provider'
import { StatusMessage } from '@/components/status-message'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { HomePage } from '@/pages/home'
import { LoginPage } from '@/pages/login'
import { ResultPage } from '@/pages/result'
import {
  parseSearch,
  reportSearch,
  stringifySearch,
  validateRevisionSearch,
} from '@/lib/report-state'

const ReportPage = lazy(() =>
  import('@/pages/report').then((module) => ({ default: module.ReportPage })),
)

captureResetToken()
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false },
    mutations: { retry: false },
  },
})
const me = queryOptions({
  queryKey: ['auth', 'me'],
  queryFn: ({ signal }) => api.me(signal),
  staleTime: Infinity,
})

function RootFrame() {
  const { user } = rootRoute.useRouteContext()
  const login = useRouterState({
    select: (state) => state.location.pathname === '/login',
  })
  return (
    <ThemeProvider>
      <a className="skip-link" href="#main">
        Перейти к содержимому
      </a>
      {user && !login ? (
        <Shell user={user}>
          <Outlet />
        </Shell>
      ) : (
        <div className="guest-frame">
          <header className="guest-header">
            <Brand />
            <ThemeSelect />
          </header>
          <main id="main" tabIndex={-1} className="guest-main">
            <Outlet />
          </main>
          <footer className="guest-footer">
            SQLplus<span>Работа с данными начинается здесь</span>
          </footer>
        </div>
      )}
    </ThemeProvider>
  )
}

function RouteError({ error }: { error: unknown }) {
  const router = useRouter()
  const invalid =
    error instanceof InvalidSearch ||
    (error instanceof Error &&
      (error.name === 'SearchParamError' ||
        error.cause instanceof InvalidSearch))
  return (
    <div className="result-page">
      <h1>
        {invalid ? 'Параметры ссылки неверны' : 'Не удалось открыть страницу'}
      </h1>
      {invalid ? (
        <>
          <p role="alert" data-message-key="route.invalid_search">
            Параметры ссылки неверны. Откройте экран без них.
          </p>
          <Button asChild>
            <a href={window.location.pathname}>Открыть без параметров</a>
          </Button>
        </>
      ) : (
        <>
          <StatusMessage error={error} />
          <Button variant="outline" onClick={() => void router.invalidate()}>
            Повторить
          </Button>
        </>
      )}
    </div>
  )
}

function Pending() {
  return (
    <div role="status" className="loading-page">
      <span>Загрузка…</span>
      <Skeleton className="h-8 w-64" />
      <Skeleton className="h-40 w-full" />
    </div>
  )
}

const rootRoute = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  beforeLoad: async ({ context }) => {
    try {
      return { user: await context.queryClient.ensureQueryData(me) }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401)
        return { user: null }
      throw error
    }
  },
  component: RootFrame,
  errorComponent: RouteError,
  notFoundComponent: () => <ResultPage />,
})
const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/login',
  validateSearch: loginSearch,
  beforeLoad: ({ context, search }) => {
    if (context.user && !getResetToken())
      throw redirect({ href: safeRedirect(search.redirect), replace: true })
  },
  component: LoginPage,
})
const authenticated = createRoute({
  getParentRoute: () => rootRoute,
  id: 'authenticated',
  beforeLoad: ({ context, location }) => {
    if (!context.user)
      throw redirect({
        to: '/login',
        search: { redirect: safeRedirect(location.href) },
        replace: true,
      })
    return { user: context.user }
  },
})
const homeRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/',
  validateSearch: catalogSearch,
  component: () => (
    <HomePage
      user={homeRoute.useRouteContext().user}
      filters={homeRoute.useSearch()}
    />
  ),
})
const forbiddenRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/403',
  validateSearch: noSearch,
  component: () => <ResultPage forbidden />,
})
const reportRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/r/$slug',
  validateSearch: reportSearch,
  staleTime: Infinity,
  beforeLoad: ({ params }) => {
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(params.slug)) throw notFound()
  },
  loader: async ({ params, context, abortController, location }) => {
    try {
      const view = await context.queryClient.fetchQuery({
        queryKey: ['report', context.user.user_id, params.slug],
        queryFn: ({ signal }) =>
          api.report(
            params.slug,
            AbortSignal.any([signal, abortController.signal]),
          ),
      })
      if (view.revision)
        validateRevisionSearch(reportSearch(location.search), view.revision)
      return view
    } catch (error) {
      if (
        error instanceof ApiError &&
        error.status === 403 &&
        error.envelope.error_class === 'denied'
      )
        throw redirect({ to: '/403', replace: true })
      if (error instanceof ApiError && error.status === 404) throw notFound()
      throw error
    }
  },
  component: ReportScreen,
})

function ReportScreen() {
  const view = reportRoute.useLoaderData()
  const search = reportRoute.useSearch()
  const navigate = reportRoute.useNavigate()
  if (view.revision) validateRevisionSearch(search, view.revision)
  return (
    <Suspense fallback={<Pending />}>
      <ReportPage
        view={view}
        search={search}
        onNavigate={(next, replace) => {
          void navigate({ search: next, replace })
        }}
      />
    </Suspense>
  )
}

const authorRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/authoring/new',
  validateSearch: noSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role === 'viewer')
      throw redirect({ to: '/403', replace: true })
  },
  component: () => (
    <div className="page-heading">
      <h1>Создать отчёт</h1>
      <p className="muted">Редактор отчётов ещё не реализован.</p>
    </div>
  ),
})
const adminRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/admin/users',
  validateSearch: noSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role !== 'admin')
      throw redirect({ to: '/403', replace: true })
  },
  component: () => (
    <div className="page-heading">
      <h1>Пользователи</h1>
      <p className="muted">Администрирование ещё не реализовано.</p>
    </div>
  ),
})

export const router = createRouter({
  parseSearch,
  stringifySearch,
  routeTree: rootRoute.addChildren([
    loginRoute,
    authenticated.addChildren([
      homeRoute,
      forbiddenRoute,
      reportRoute,
      authorRoute,
      adminRoute,
    ]),
  ]),
  context: { queryClient },
  defaultPendingComponent: Pending,
  defaultErrorComponent: RouteError,
  defaultNotFoundComponent: () => <ResultPage />,
  defaultPendingMs: 150,
})
onUnauthenticated(() => {
  clearSession()
  queryClient.clear()
  void router.navigate({
    to: '/login',
    search: { redirect: safeRedirect(router.state.location.href) },
    replace: true,
  })
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}
