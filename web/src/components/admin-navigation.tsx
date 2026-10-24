import { Link } from '@tanstack/react-router'

export function AdminNavigation() {
  return (
    <nav className="admin-navigation" aria-label="Разделы администрирования">
      <Link to="/admin/users" activeProps={{ 'aria-current': 'page' }}>
        Пользователи
      </Link>
      <Link to="/admin/connections" activeProps={{ 'aria-current': 'page' }}>
        Подключения
      </Link>
      <Link to="/admin/runs" activeProps={{ 'aria-current': 'page' }}>
        Журнал запусков
      </Link>
      <Link to="/admin/extensions" activeProps={{ 'aria-current': 'page' }}>
        Расширения
      </Link>
    </nav>
  )
}
