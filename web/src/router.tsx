import { lazy, Suspense } from 'react'
import { QueryClient, queryOptions } from '@tanstack/react-query'
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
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
  authorSearch,
  historyKey,
  historyPageSize,
  historySearch,
  newAuthorSearch,
} from '@/lib/authoring-state'
import {
  parseSearch,
  reportSearch,
  stringifySearch,
  validateRevisionSearch,
} from '@/lib/report-state'
import {
  drillNavigation,
  dropDrillBlock,
  keepDrillBlock,
} from '@/lib/drill-block'
import { clearRollbackNotice } from '@/lib/rollback-notice'
import { usersSearch } from '@/lib/admin-users'
import { connectionsSearch } from '@/lib/admin-connections'
import { runsSearch } from '@/lib/admin-runs'
import { AskPage } from '@/pages/ask'
import { extensionsSearch } from '@/lib/admin-extensions'

const AdminExtensionsPage = lazyRouteComponent(
  () => import('@/pages/admin-extensions'),
  'AdminExtensionsPage',
)

const AdminConnectionsPage = lazyRouteComponent(
  () => import('@/pages/admin-connections'),
  'AdminConnectionsPage',
)

const AdminRunsPage = lazyRouteComponent(
  () => import('@/pages/admin-runs'),
  'AdminRunsPage',
)

const AdminUsersPage = lazyRouteComponent(
  () => import('@/pages/admin-users'),
  'AdminUsersPage',
)

const ReportPage = lazyRouteComponent(
  () => import('@/pages/report'),
  'ReportPage',
)
const NewReportPage = lazy(() =>
  import('@/pages/authoring').then((module) => ({
    default: module.NewReportPage,
  })),
)
const AuthorEditorPage = lazy(() =>
  import('@/pages/authoring').then((module) => ({
    default: module.AuthorEditorPage,
  })),
)
const HistoryPage = lazy(() =>
  import('@/pages/history').then((module) => ({
    default: module.HistoryPage,
  })),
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
  const { user } = reportRoute.useRouteContext()
  if (view.revision) validateRevisionSearch(search, view.revision)
  return (
    <Suspense fallback={<Pending />}>
      <ReportPage
        view={view}
        search={search}
        userId={user.user_id}
        onNavigate={(next, replace) => {
          void navigate({ search: next, replace })
        }}
        onDrill={(slug, next, block) => {
          keepDrillBlock(slug, next.params ?? {}, block)
          return navigate({ to: '/r/$slug', params: { slug }, search: next })
        }}
      />
    </Suspense>
  )
}

ReportScreen.preload = () => ReportPage.preload?.()

const authorRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/authoring/new',
  validateSearch: newAuthorSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role === 'viewer')
      throw redirect({ to: '/403', replace: true })
  },
  loader: ({ abortController }) =>
    api.connectionChoices(abortController.signal),
  component: NewAuthorScreen,
})
function NewAuthorScreen() {
  const choices = authorRoute.useLoaderData()
  const search = authorRoute.useSearch()
  const navigate = authorRoute.useNavigate()
  return (
    <Suspense fallback={<Pending />}>
      <NewReportPage
        choices={choices}
        connectionId={search.connection_id}
        onCreated={(slug) => {
          void navigate({
            to: '/authoring/$slug',
            params: { slug },
            search: {},
            replace: true,
          })
        }}
      />
    </Suspense>
  )
}
const editorRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/authoring/$slug',
  validateSearch: authorSearch,
  staleTime: 0,
  beforeLoad: ({ context, params }) => {
    if (context.user.role === 'viewer')
      throw redirect({ to: '/403', replace: true })
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(params.slug)) throw notFound()
  },
  loader: async ({ params, abortController }) => {
    try {
      const draft = await api.draft(params.slug, abortController.signal)
      const view = await api.report(params.slug, abortController.signal)
      return { draft, title: view.report.title, report: view.report }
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
  component: AuthorScreen,
})
function AuthorScreen() {
  const { draft, title, report } = editorRoute.useLoaderData()
  const { slug } = editorRoute.useParams()
  const search = editorRoute.useSearch()
  const navigate = editorRoute.useNavigate()
  return (
    <Suspense fallback={<Pending />}>
      <AuthorEditorPage
        key={slug}
        slug={slug}
        title={title}
        initialDraft={draft}
        initialReport={report}
        search={search}
        onNavigate={(next) => {
          void navigate({ search: next, replace: true })
        }}
      />
    </Suspense>
  )
}
const historyRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/authoring/$slug/history',
  validateSearch: historySearch,
  // The loader answers for the rights and the first page once per visit; the
  // selection and the later pages live in the URL and are read by the screen.
  gcTime: 0,
  shouldReload: false,
  beforeLoad: ({ context, params }) => {
    if (context.user.role === 'viewer')
      throw redirect({ to: '/403', replace: true })
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(params.slug)) throw notFound()
  },
  loader: async ({ params, context, abortController }) => {
    const key = historyKey(context.user.user_id, params.slug)
    context.queryClient.removeQueries({ queryKey: key })
    try {
      await context.queryClient.fetchQuery({
        queryKey: [...key, 'page', null],
        queryFn: ({ signal }) =>
          api.history(
            params.slug,
            undefined,
            AbortSignal.any([signal, abortController.signal]),
            historyPageSize,
          ),
        staleTime: Infinity,
      })
      const view = await api.report(params.slug, abortController.signal)
      return { report: view.report }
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
  component: HistoryScreen,
})
function HistoryScreen() {
  const { report } = historyRoute.useLoaderData()
  const { slug } = historyRoute.useParams()
  const { user } = historyRoute.useRouteContext()
  const search = historyRoute.useSearch()
  const navigate = historyRoute.useNavigate()
  return (
    <Suspense fallback={<Pending />}>
      <HistoryPage
        key={slug}
        slug={slug}
        report={report}
        userId={user.user_id}
        search={search}
        onNavigate={(next, replace) => {
          void navigate({ search: next, replace })
        }}
      />
    </Suspense>
  )
}
const adminRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/admin/users',
  validateSearch: usersSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role !== 'admin')
      throw redirect({ to: '/403', replace: true })
  },
  component: AdminUsersScreen,
})

function AdminUsersScreen() {
  const filters = adminRoute.useSearch()
  const navigate = adminRoute.useNavigate()
  return (
    <AdminUsersPage
      user={adminRoute.useRouteContext().user}
      filters={filters}
      onNavigate={(search) => {
        void navigate({ search })
      }}
    />
  )
}

const connectionsRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/admin/connections',
  validateSearch: connectionsSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role !== 'admin')
      throw redirect({ to: '/403', replace: true })
  },
  component: AdminConnectionsScreen,
})

function AdminConnectionsScreen() {
  const search = connectionsRoute.useSearch()
  const navigate = connectionsRoute.useNavigate()
  return (
    <AdminConnectionsPage
      userId={connectionsRoute.useRouteContext().user.user_id}
      filters={search}
      onNavigate={(next) => {
        void navigate({ search: next })
      }}
    />
  )
}

const runsRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/admin/runs',
  validateSearch: runsSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role !== 'admin')
      throw redirect({ to: '/403', replace: true })
  },
  component: AdminRunsScreen,
})

function AdminRunsScreen() {
  const search = runsRoute.useSearch()
  const navigate = runsRoute.useNavigate()
  return (
    <AdminRunsPage
      userId={runsRoute.useRouteContext().user.user_id}
      filters={search}
      onNavigate={(next) => {
        void navigate({ search: next })
      }}
    />
  )
}

const askRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/ask',
  validateSearch: noSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role === 'viewer')
      throw redirect({ to: '/403', replace: true })
  },
  component: () => <AskPage user={askRoute.useRouteContext().user} />,
})

const extensionsRoute = createRoute({
  getParentRoute: () => authenticated,
  path: '/admin/extensions',
  validateSearch: extensionsSearch,
  beforeLoad: ({ context }) => {
    if (context.user.role !== 'admin')
      throw redirect({ to: '/403', replace: true })
  },
  component: ExtensionsScreen,
})

function ExtensionsScreen() {
  const filters = extensionsRoute.useSearch()
  const navigate = extensionsRoute.useNavigate()
  return (
    <AdminExtensionsPage
      userId={extensionsRoute.useRouteContext().user.user_id}
      filters={filters}
      onNavigate={(search) => {
        void navigate({ search })
      }}
    />
  )
}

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
      editorRoute,
      historyRoute,
      adminRoute,
      connectionsRoute,
      runsRoute,
      askRoute,
      extensionsRoute,
    ]),
  ]),
  context: { queryClient },
  defaultPendingComponent: Pending,
  defaultErrorComponent: RouteError,
  defaultNotFoundComponent: () => <ResultPage />,
  defaultPendingMs: 150,
})
router.subscribe('onBeforeNavigate', drillNavigation)
// Every end of a session lands on the login screen: logout, logout-all, a 401
// and a change of one's own role. The next reader of the tab must find nothing
// of the previous one there, so the matches the router keeps for Back, Forward
// and preloading, the queries and the one-shot hand-overs go once it is shown.
router.subscribe('onResolved', ({ toLocation }) => {
  if (toLocation.pathname !== '/login') return
  dropDrillBlock()
  clearRollbackNotice()
  queryClient.clear()
  router.clearCache()
})
onUnauthenticated(() => {
  clearSession()
  queryClient.clear()
  // The requests of one moment end in 401 together: the first sends the tab to
  // the login screen with the address it was on, the rest find it there and
  // keep that address instead of the login screen's own.
  if (router.state.location.pathname === '/login') return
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
