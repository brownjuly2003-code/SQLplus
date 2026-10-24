import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { Link, useRouterState } from '@tanstack/react-router'
import {
  LayoutGrid,
  Menu,
  MessageCircle,
  PenLine,
  Search,
  Settings2,
} from 'lucide-react'
import type { User } from '@/api/client'
import { useEnabledExtensions } from '@/lib/extensions'
import { Brand } from './brand'
import { ThemeSelect } from './theme-provider'
import { UserMenu } from './user-menu'
import { CommandPalette } from './command-palette'
import { Button } from './ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from './ui/sheet'
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from './ui/breadcrumb'

const SearchContext = createContext(() => {})
export function useReportSearch() {
  return useContext(SearchContext)
}

function Navigation({
  user,
  canAsk,
  onNavigate,
}: {
  user: User
  canAsk: boolean
  onNavigate?: () => void
}) {
  return (
    <nav className="sidebar-nav" aria-label="Основная навигация">
      <span className="nav-caption">ПРОСТРАНСТВО</span>
      <Link
        to="/"
        activeOptions={{ exact: true }}
        activeProps={{ className: 'active', 'aria-current': 'page' }}
        onClick={onNavigate}
      >
        <LayoutGrid aria-hidden="true" size={18} />
        Каталог
      </Link>
      {user.role !== 'viewer' && (
        <Link
          to="/authoring/new"
          activeProps={{ className: 'active', 'aria-current': 'page' }}
          onClick={onNavigate}
        >
          <PenLine aria-hidden="true" size={18} />
          Авторство
        </Link>
      )}
      {canAsk && (
        <Link
          to="/ask"
          activeProps={{ className: 'active', 'aria-current': 'page' }}
          onClick={onNavigate}
        >
          <MessageCircle aria-hidden="true" size={18} />
          Спросить
        </Link>
      )}
      {user.role === 'admin' && (
        <Link
          to="/admin/users"
          activeProps={{ className: 'active', 'aria-current': 'page' }}
          onClick={onNavigate}
        >
          <Settings2 aria-hidden="true" size={18} />
          Администрирование
        </Link>
      )}
    </nav>
  )
}

export function Shell({ user, children }: { user: User; children: ReactNode }) {
  const extensions = useEnabledExtensions(user)
  const canAsk = extensions.isSuccess && extensions.data.items.length > 0
  const [open, setOpen] = useState(false)
  const [sheet, setSheet] = useState(false)
  const opener = useRef<HTMLElement | null>(null)
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  })
  function openSearch() {
    if (!open) opener.current = document.activeElement as HTMLElement
    setOpen(true)
  }
  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        openSearch()
      }
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  })
  return (
    <SearchContext value={openSearch}>
      <div className="app-shell">
        <header className="app-header">
          <div className="header-brand">
            <Brand />
            <span className="workspace-label">Рабочее пространство</span>
          </div>
          <Sheet open={sheet} onOpenChange={setSheet}>
            <SheetTrigger asChild>
              <Button
                className="mobile-nav-trigger"
                variant="ghost"
                size="icon"
                aria-label="Открыть навигацию"
              >
                <Menu aria-hidden="true" />
              </Button>
            </SheetTrigger>
            <SheetContent
              side="left"
              className="navigation-sheet"
              onOpenAutoFocus={(event) => {
                event.preventDefault()
                document
                  .querySelector<HTMLAnchorElement>(
                    '[data-slot="sheet-content"] nav a',
                  )
                  ?.focus()
              }}
            >
              <SheetHeader>
                <SheetTitle>Навигация</SheetTitle>
                <SheetDescription>Разделы SQLplus</SheetDescription>
              </SheetHeader>
              <Navigation
                user={user}
                canAsk={canAsk}
                onNavigate={() => setSheet(false)}
              />
            </SheetContent>
          </Sheet>
          <Button
            variant="outline"
            className="search-trigger"
            onClick={openSearch}
            aria-label="Найти отчёт — Ctrl+K"
          >
            <Search aria-hidden="true" size={16} />
            <span>Найти отчёт</span>
            <kbd>Ctrl K</kbd>
          </Button>
          <div className="header-actions">
            <ThemeSelect />
            <UserMenu user={user} />
          </div>
        </header>
        <aside className="desktop-sidebar">
          <Navigation user={user} canAsk={canAsk} />
          <div className="sidebar-footer">
            <span className="sidebar-rule" />
            SQLplus<span>Отчёты и данные</span>
          </div>
        </aside>
        <main id="main" tabIndex={-1} className="workspace-main">
          <Breadcrumb>
            <BreadcrumbList>
              <BreadcrumbItem>
                {pathname === '/' ? (
                  <BreadcrumbPage>Рабочее пространство</BreadcrumbPage>
                ) : (
                  <BreadcrumbLink asChild>
                    <Link to="/">Каталог</Link>
                  </BreadcrumbLink>
                )}
              </BreadcrumbItem>
              {pathname !== '/' && (
                <>
                  <BreadcrumbSeparator />
                  <BreadcrumbItem>
                    <BreadcrumbPage>
                      {pathname.startsWith('/r/')
                        ? 'Отчёт'
                        : pathname === '/403'
                          ? 'Доступ'
                          : 'Раздел'}
                    </BreadcrumbPage>
                  </BreadcrumbItem>
                </>
              )}
            </BreadcrumbList>
          </Breadcrumb>
          {children}
        </main>
      </div>
      <CommandPalette
        key={user.user_id}
        open={open}
        onOpenChange={setOpen}
        user={user}
        opener={opener}
      />
    </SearchContext>
  )
}
